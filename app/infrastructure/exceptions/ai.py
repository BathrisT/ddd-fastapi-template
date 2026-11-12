from app.domain.exceptions import BaseDomainException


class EmptyModelResponseError(BaseDomainException):
    """Модель вернула ответ без текста."""
