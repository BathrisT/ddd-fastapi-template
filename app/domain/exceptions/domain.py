"""Доменные отказы по существу; технические ошибки наследуют общую базу отдельно."""

from app.domain.exceptions.base import BaseDomainException


class DomainError(BaseDomainException):
    """Base business exception."""


class NotFoundError(DomainError):
    """Entity not found."""


class ValidationError(DomainError):
    """Domain validation error."""


class ConflictError(DomainError):
    """Entity already exists or state conflict."""


class ForbiddenError(DomainError):
    """Action not permitted."""


class AuthError(DomainError):
    """Authentication or verification failed."""
