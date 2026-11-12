from app.domain.exceptions import BaseDomainException


class TaskNotRegisteredError(BaseDomainException):
    """В брокере отсутствует запрошенная задача."""
