"""Bounded flow analysis of aliases, fields, helper returns and branch joins."""

import ast
from copy import deepcopy

from _service_expressions import Expressions
from _service_state import AnalysisLimit, join_environments, signature
from _service_types import FUNCTIONS, ServiceTypes
from _service_values import Value, merge


class Flow(Expressions):
    def __init__(self, model: ServiceTypes) -> None:
        self.model = model
        self.fields: dict[str, dict[str, Value]] = {}
        self.modules: dict[str, dict[str, Value]] = {}
        self.closures: dict[str, dict[str, Value]] = {}
        self.defaults: dict[str, dict[str, Value]] = {}
        self.lambdas: dict[str, tuple[ast.Lambda, dict[str, Value], dict[str, Value]]] = {}
        self.active: set[str] = set()
        self.findings: set[tuple[str, int, str, str]] = set()
        self.paths = {
            node: path for path, tree in model.index.trees.items() for node in ast.walk(tree)
        }
        self.scope = next(iter(model.index.modules.values()))
        self.steps = 0
        self.location = "исходники приложения"

    def check_budget(self, node: ast.AST | None) -> None:
        self.steps += 1
        if node in self.paths:
            self.location = f"{self.paths[node].relative_to(self.model.root).as_posix()}:{getattr(node, 'lineno', 1)}"
        if self.steps > 200000:
            raise AnalysisLimit("превышен бюджет 200000 выражений")

    def report(self, node: ast.AST, rule: str, names: set[str] | frozenset[str]) -> None:
        path = self.paths[node]
        if not self.model.inside(path):
            for name in names:
                self.findings.add(
                    (
                        path.relative_to(self.model.root).as_posix(),
                        node.lineno,
                        rule,
                        name.split("@")[0],
                    )
                )

    def assign(self, target: ast.expr, value: Value, env: dict[str, Value]) -> None:
        if isinstance(target, ast.Name):
            env[target.id] = value
        elif isinstance(target, ast.Attribute):
            owner = self.expression(target.value, env)
            owner.items[target.attr] = value
            for name in owner.types:
                fields = self.fields.setdefault(name, {})
                fields[target.attr] = (
                    merge(fields[target.attr], value) if target.attr in fields else value
                )
        elif isinstance(target, ast.Subscript):
            owner = self.expression(target.value, env)
            owner.services |= self.expression(target.slice, env).carried()
            owner.items[self.key(target.slice)] = value
        elif isinstance(target, ast.Tuple | ast.List):
            for index, item in enumerate(target.elts):
                self.assign(item, value.items.get(index, merge(*value.items.values())), env)
        elif isinstance(target, ast.Starred):
            self.assign(target.value, value, env)

    def block(self, statements: list[ast.stmt], env: dict[str, Value]) -> list[Value]:
        returns: list[Value] = []
        for node in statements:
            if isinstance(node, ast.Assign | ast.AnnAssign):
                value = self.expression(node.value, env)
                if isinstance(node, ast.AnnAssign) and node.value is None:
                    value = self.typed(
                        self.model.annotation(node.annotation, self.model.index.scopes[node])
                    )
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    self.assign(target, value, env)
            elif isinstance(node, ast.AugAssign):
                self.assign(
                    node.target,
                    merge(self.expression(node.target, env), self.expression(node.value, env)),
                    env,
                )
            elif isinstance(node, ast.Return):
                returns.append(self.expression(node.value, env))
            elif isinstance(node, ast.Expr):
                if isinstance(node.value, ast.Yield | ast.YieldFrom):
                    returns.append(self.expression(node.value.value, env))
                else:
                    self.expression(node.value, env)
            elif isinstance(node, ast.If):
                self.expression(node.test, env)
                returns.extend(self.branches([node.body, node.orelse], env))
            elif isinstance(node, ast.While):
                returns.extend(self.loop(node, env))
            elif isinstance(node, ast.For | ast.AsyncFor):
                value = self.expression(node.iter, env)
                self.assign(
                    node.target, merge(*value.items.values()) if value.items else value, env
                )
                returns.extend(self.loop(node, env))
            elif isinstance(node, ast.With | ast.AsyncWith):
                for item in node.items:
                    value = self.expression(item.context_expr, env)
                    if item.optional_vars:
                        self.assign(item.optional_vars, value, env)
                returns.extend(self.block(node.body, env))
            elif isinstance(node, ast.Try | ast.TryStar):
                returns.extend(self.branches([node.body, *(h.body for h in node.handlers)], env))
                returns.extend(self.block(node.orelse, env))
                returns.extend(self.block(node.finalbody, env))
            elif isinstance(node, ast.Match):
                subject = self.expression(node.subject, env)
                branches = [deepcopy(env)]
                for case in node.cases:
                    branch, captured = deepcopy((env, subject))
                    self.pattern(case.pattern, captured, branch)
                    self.expression(case.guard, branch)
                    returns.extend(self.block(case.body, branch))
                    branches.append(branch)
                env.update(join_environments(*branches))
            elif isinstance(node, FUNCTIONS):
                scope = self.model.index.scopes[node]
                name = f"{scope.prefix}.{node.name}"
                env[node.name] = Value(symbols=frozenset({name}))
                if not scope.is_class and scope.prefix != scope.module:
                    self.closures[name] = env
                self.defaults[name] = self.defaults_of(node.args, env)
                for decorator in node.decorator_list:
                    self.expression(decorator, env)
            elif isinstance(node, ast.ClassDef):
                scope = self.model.index.scopes[node]
                name = self.model.resolve(ast.Name(id=node.name), scope)
                env[node.name] = Value(symbols=frozenset({name}))
                self.block(node.body, dict(env))
            elif isinstance(
                node, ast.Import | ast.ImportFrom | ast.Pass | ast.Global | ast.Nonlocal
            ):
                continue
            else:
                for child in ast.iter_child_nodes(node):
                    if isinstance(child, ast.expr):
                        self.expression(child, env)
        return returns

    def pattern(self, node: ast.pattern, value: Value, env: dict[str, Value]) -> None:
        self.check_budget(node)
        if isinstance(node, ast.MatchAs | ast.MatchStar):
            if isinstance(node, ast.MatchAs) and node.pattern is not None:
                self.pattern(node.pattern, value, env)
            if node.name is not None:
                env[node.name] = value
        elif isinstance(node, ast.MatchOr):
            branches = []
            for option in node.patterns:
                branch = dict(env)
                self.pattern(option, value, branch)
                branches.append(branch)
            env.update(join_environments(*branches))
        elif isinstance(node, ast.MatchSequence):
            positions = [key for key in value.items if isinstance(key, int)]
            length = max(positions, default=-1) + 1
            star = next(
                (i for i, item in enumerate(node.patterns) if isinstance(item, ast.MatchStar)), None
            )
            fallback = merge(*value.items.values()) if value.items else value
            for index, item in enumerate(node.patterns):
                if isinstance(item, ast.MatchStar):
                    suffix = len(node.patterns) - index - 1
                    captured = (
                        Value(
                            items={
                                (key - index if isinstance(key, int) else key): entry
                                for key, entry in value.items.items()
                                if not isinstance(key, int) or index <= key < length - suffix
                            },
                            services=value.services,
                            known=value.known,
                        )
                        if positions
                        else value
                    )
                else:
                    position = (
                        length - len(node.patterns) + index
                        if star is not None and index > star
                        else index
                    )
                    captured = value.items.get(position, fallback)
                self.pattern(item, captured, env)
        elif isinstance(node, ast.MatchMapping):
            keys: set[object] = set()
            fallback = merge(*value.items.values()) if value.items else value
            for key, item in zip(node.keys, node.patterns, strict=True):
                self.expression(key, env)
                identity = self.key(key)
                keys.add(identity)
                self.pattern(item, value.items.get(identity, fallback), env)
            if node.rest is not None:
                env[node.rest] = Value(
                    items={
                        key: entry
                        for key, entry in value.items.items()
                        if key not in keys or key is None
                    },
                    services=value.services,
                    known=value.known,
                )
        elif isinstance(node, ast.MatchClass):
            target = self.expression(node.cls, env)
            value = merge(value, Value(types=target.symbols, known=True))
            for attribute, item in zip(node.kwd_attrs, node.kwd_patterns, strict=True):
                self.pattern(item, self.pattern_field(value, attribute), env)
            for index, item in enumerate(node.patterns):
                members = []
                for name in value.types:
                    definition = self.model.index.classes.get(name)
                    if definition is not None:
                        for statement in definition[1].body:
                            if isinstance(statement, ast.Assign) and any(
                                isinstance(target, ast.Name) and target.id == "__match_args__"
                                for target in statement.targets
                            ):
                                try:
                                    attributes = ast.literal_eval(statement.value)
                                except (ValueError, TypeError):
                                    continue
                                if (
                                    isinstance(attributes, tuple)
                                    and index < len(attributes)
                                    and isinstance(attributes[index], str)
                                ):
                                    members.append(self.pattern_field(value, attributes[index]))
                if not members:
                    members = [value, *value.items.values()]
                    pending = list(value.types)
                    seen: set[str] = set()
                    while pending:
                        name = pending.pop()
                        if name in seen:
                            continue
                        seen.add(name)
                        members.extend(self.fields.get(name, {}).values())
                        definition = self.model.index.classes.get(name)
                        if definition is not None:
                            self.check_budget(definition[1])
                            for statement in definition[1].body:
                                if isinstance(statement, ast.AnnAssign) and isinstance(
                                    statement.target, ast.Name
                                ):
                                    members.append(self.pattern_field(value, statement.target.id))
                        pending.extend(self.model.index.bases(name) - seen)
                self.pattern(item, merge(*members) if members else value, env)
        elif isinstance(node, ast.MatchValue):
            self.expression(node.value, env)

    def pattern_field(self, value: Value, attribute: str) -> Value:
        if attribute in value.items:
            return value.items[attribute]
        fields = [
            self.fields[name][attribute]
            for name in value.types
            if attribute in self.fields.get(name, {})
        ]
        if fields:
            return merge(*fields)
        types = set().union(*(self.model.field_types(name, attribute) for name in value.types))
        return self.typed(types) if types else merge(value, *value.items.values())

    def branches(self, blocks: list[list[ast.stmt]], env: dict[str, Value]) -> list[Value]:
        results: list[dict[str, Value]] = []
        returns: list[Value] = []
        for block in blocks:
            branch = deepcopy(env)
            returns.extend(self.block(block, branch))
            results.append(branch)
        env.update(join_environments(*results))
        return returns

    def loop(self, node: ast.For | ast.AsyncFor | ast.While, env: dict[str, Value]) -> list[Value]:
        returns: list[Value] = []
        while True:
            before = signature({"env": env, **self.fields})
            if isinstance(node, ast.While):
                self.expression(node.test, env)
            returns.extend(self.branches([node.body, []], env))
            if signature({"env": env, **self.fields}) == before:
                break
        returns.extend(self.block(node.orelse, env))
        return returns

    def function(
        self,
        name: str,
        arguments: list[Value] | None = None,
        keywords: dict[str | None, Value] | None = None,
        receiver: Value | None = None,
    ) -> Value:
        _, node = self.model.functions[name]
        scope = self.model.index.scopes[node]
        fallback = self.typed(self.model.annotation(node.returns, scope))
        if name in self.active:
            return fallback
        self.active.add(name)
        env = deepcopy(self.modules.get(scope.module, {}))
        env.update(self.closures.get(name, {}))
        params = [*node.args.posonlyargs, *node.args.args]
        supplied = list(arguments or [])
        # Отдельный проход неизвестных вызовов опирается на аннотации;
        # defaults подставляются только при анализе реального вызова без аргумента.
        defaults = (
            self.defaults.get(name, {}) if arguments is not None or keywords is not None else {}
        )
        owner = next(
            (
                identity
                for identity in self.model.index.classes
                if identity.split("@")[0] == scope.prefix
            ),
            "",
        )
        if params and owner and params[0].arg in {"self", "cls"}:
            supplied.insert(0, receiver or Value(types=frozenset({owner}), known=True))
        for index, param in enumerate(params):
            value = (keywords or {}).get(param.arg)
            if value is None:
                value = (
                    supplied[index]
                    if index < len(supplied)
                    else defaults.get(
                        param.arg, self.typed(self.model.annotation(param.annotation, scope))
                    )
                )
            env[param.arg] = value
        for param in node.args.kwonlyargs:
            env[param.arg] = (keywords or {}).get(
                param.arg,
                defaults.get(param.arg, self.typed(self.model.annotation(param.annotation, scope))),
            )
        if node.args.vararg:
            env[node.args.vararg.arg] = Value(items=dict(enumerate(supplied[len(params) :])))
        if node.args.kwarg:
            env[node.args.kwarg.arg] = Value(
                items={
                    k: v for k, v in (keywords or {}).items() if k not in {p.arg for p in params}
                }
            )
        previous_scope = self.scope
        self.scope = scope
        returns = self.block(node.body, env)
        self.scope = previous_scope
        self.active.remove(name)
        result = merge(*returns)
        return result if returns and result.known else merge(result, fallback)

    def run(self) -> list[tuple[str, int, str, str]]:
        while True:
            before = self.state_signature()
            for tree in self.model.index.trees.values():
                self.scope = self.model.index.scopes[tree]
                env: dict[str, Value] = {}
                self.block(tree.body, env)
                self.modules[self.scope.module] = join_environments(
                    self.modules.get(self.scope.module, {}), env
                )
            for name in self.model.functions:
                self.function(name)
            if self.state_signature() == before:
                break
        return sorted(self.findings)

    def state_signature(self) -> tuple:
        return signature(
            {
                **self.fields,
                **self.modules,
                **{f"defaults:{name}": values for name, values in self.defaults.items()},
            }
        )
