"""Expression provenance. Unknown calls do not inherit their receiver's origin."""

import ast

from _service_values import Value, merge


class Expressions:
    def defaults_of(self, args: ast.arguments, env: dict[str, Value]) -> dict[str, Value]:
        params = [*args.posonlyargs, *args.args]
        defaults = {
            param.arg: self.expression(default, env)
            for param, default in zip(
                params[len(params) - len(args.defaults) :], args.defaults, strict=True
            )
        }
        defaults.update(
            {
                param.arg: self.expression(default, env)
                for param, default in zip(args.kwonlyargs, args.kw_defaults, strict=True)
                if default is not None
            }
        )
        return defaults

    def typed(self, types: set[str]) -> Value:
        return Value(
            types=frozenset(types),
            services=frozenset(types & self.model.services),
            known=bool(types),
        )

    def expression(self, node: ast.expr | None, env: dict[str, Value]) -> Value:
        self.check_budget(node)
        if node is None:
            return Value(known=True)
        scope = self.model.index.scopes.get(node, self.scope)
        if isinstance(node, ast.Name):
            if node.id in env:
                return env[node.id]
            bindings = self.model.bindings(node, scope)
            if bindings:
                return merge(
                    *(
                        self.expression(value, self.modules.get(owner.module, {}))
                        for value, owner in bindings
                    )
                )
            name = self.model.resolve(node, scope)
            return Value(symbols=frozenset({name}) if name else frozenset())
        if isinstance(node, ast.Constant):
            return Value(known=True)
        if isinstance(node, ast.Attribute):
            value = self.expression(node.value, env)
            exported = self.module_attribute(value, node.attr)
            if exported is not None:
                return exported
            if node.attr in value.items:
                return value.items[node.attr]
            fields = [
                self.fields[name][node.attr]
                for name in value.types
                if node.attr in self.fields.get(name, {})
            ]
            if fields:
                return merge(*fields)
            types = set().union(*(self.model.field_types(name, node.attr) for name in value.types))
            if types:
                return self.typed(types)
            methods = {self.model.method(name, node.attr) for name in value.types | value.symbols}
            symbols = {name for name in methods if name}
            for name in value.symbols:
                if name not in self.model.index.classes:
                    symbols.add(f"{name}.{node.attr}")
            if symbols:
                return Value(symbols=frozenset(symbols))
            name = self.model.resolve(node, scope)
            return Value(symbols=frozenset({name}) if name else frozenset())
        if isinstance(node, ast.Subscript):
            base = self.expression(node.value, env)
            self.expression(node.slice, env)
            key = self.key(node.slice)
            if key in base.items:
                return base.items[key]
            if base.items:
                return merge(*base.items.values())
            return base
        if isinstance(node, ast.Starred | ast.Await | ast.Yield | ast.YieldFrom):
            return self.expression(node.value, env)
        if isinstance(node, ast.List | ast.Tuple | ast.Set):
            return Value(
                items={i: self.expression(item, env) for i, item in enumerate(node.elts)},
                known=True,
            )
        if isinstance(node, ast.Dict):
            result = Value(known=True)
            for key_node, item in zip(node.keys, node.values, strict=True):
                value = self.expression(item, env)
                if key_node is None:
                    result.items.update(value.items)
                    result.services |= value.services
                else:
                    result.services |= self.expression(key_node, env).carried()
                    result.items[self.key(key_node)] = value
            return result
        if isinstance(node, ast.IfExp):
            self.expression(node.test, env)
            return merge(self.expression(node.body, env), self.expression(node.orelse, env))
        if isinstance(node, ast.BoolOp):
            return merge(*(self.expression(value, env) for value in node.values))
        if isinstance(node, ast.NamedExpr):
            value = self.expression(node.value, env)
            self.assign(node.target, value, env)
            return value
        if isinstance(node, ast.Call):
            return self.call(node, env)
        if isinstance(node, ast.Lambda):
            name = f"{scope.prefix}.<lambda>@{node.lineno}:{node.col_offset}"
            defaults = self.defaults_of(node.args, env)
            self.lambdas[name] = (node, env, defaults)
            self.lambda_call(name, [], {})
            return Value(symbols=frozenset({name}))
        if isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp):
            local = dict(env)
            for generator in node.generators:
                source = self.expression(generator.iter, local)
                self.assign(
                    generator.target,
                    merge(*source.items.values()) if source.items else source,
                    local,
                )
                for condition in generator.ifs:
                    self.expression(condition, local)
            value = self.expression(
                node.value if isinstance(node, ast.DictComp) else node.elt, local
            )
            keys = (
                self.expression(node.key, local).carried()
                if isinstance(node, ast.DictComp)
                else frozenset()
            )
            return Value(items={None: value}, services=keys, known=True)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self.expression(child, env)
        return Value()

    @staticmethod
    def key(node: ast.expr) -> object:
        return node.value if isinstance(node, ast.Constant) else None

    def module_attribute(self, owner: Value, attribute: str) -> Value | None:
        results: list[Value] = []
        for module in owner.symbols:
            if module not in self.model.index.modules:
                continue
            scope = self.model.index.modules[module]
            if attribute in self.modules.get(module, {}):
                results.append(self.modules[module][attribute])
                continue
            name = ast.Name(id=attribute)
            bindings = self.model.bindings(name, scope)
            if bindings:
                results.extend(
                    self.expression(value, self.modules.get(binding.module, {}))
                    for value, binding in bindings
                )
            else:
                canonical = self.model.resolve(name, scope) or f"{module}.{attribute}"
                results.append(Value(symbols=frozenset({canonical})))
        return merge(*results) if results else None

    def lambda_call(
        self, name: str, arguments: list[Value], keywords: dict[str | None, Value]
    ) -> Value:
        if name in self.active:
            return Value()
        self.active.add(name)
        node, captured, defaults = self.lambdas[name]
        local = dict(captured)
        params = [*node.args.posonlyargs, *node.args.args]
        for index, param in enumerate(params):
            local[param.arg] = keywords.get(
                param.arg,
                arguments[index] if index < len(arguments) else defaults.get(param.arg, Value()),
            )
        for param in node.args.kwonlyargs:
            local[param.arg] = keywords.get(param.arg, defaults.get(param.arg, Value()))
        if node.args.vararg:
            local[node.args.vararg.arg] = Value(items=dict(enumerate(arguments[len(params) :])))
        if node.args.kwarg:
            local[node.args.kwarg.arg] = Value(
                items={k: v for k, v in keywords.items() if k not in {p.arg for p in params}}
            )
        result = self.expression(node.body, local)
        self.active.remove(name)
        return result

    def call(self, node: ast.Call, env: dict[str, Value]) -> Value:
        callable_value = self.expression(node.func, env)
        arguments = [self.expression(arg, env) for arg in node.args]
        keywords = {kw.arg: self.expression(kw.value, env) for kw in node.keywords}
        carried = frozenset().union(*(v.carried() for v in [*arguments, *keywords.values()]))
        if carried:
            self.report(node, "SC002", carried)
        results: list[Value] = []
        receiver = (
            self.expression(node.func.value, env) if isinstance(node.func, ast.Attribute) else None
        )
        if isinstance(node.func, ast.Attribute) and receiver is not None:
            if node.func.attr in {"append", "add", "extend", "update", "insert"}:
                receiver.items[None] = merge(
                    receiver.items.get(None, Value()), *arguments, *keywords.values()
                )
            if node.func.attr in {"get", "pop"} and receiver.items:
                key = self.key(node.args[0]) if node.args else None
                return receiver.items.get(key, merge(*receiver.items.values()))
        for target in callable_value.symbols:
            if target in self.model.index.classes:
                if target in self.model.services:
                    self.report(node, "SC001", {target})
                instance = self.typed({target})
                if initializer := self.model.method(target, "__init__"):
                    self.function(initializer, arguments, keywords, instance)
                results.append(instance)
            elif target in self.model.functions:
                results.append(self.function(target, arguments, keywords, receiver))
            elif target in self.lambdas:
                results.append(self.lambda_call(target, arguments, keywords))
            elif target in self.model.services:
                # An explicit foreign constructor creates a local object, even
                # when composition separately provides this same foreign type.
                results.append(
                    self.typed({target})
                    if self.model.inside(self.paths[node])
                    else Value(types=frozenset({target}), known=True)
                )
            elif target in {"builtins.list", "builtins.tuple", "builtins.set", "builtins.dict"}:
                results.append(merge(*arguments, *keywords.values()))
        return merge(*results)
