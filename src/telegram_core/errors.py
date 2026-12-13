"""Domain errors that are safe to present without leaking Telegram data."""


class TelegramCoreError(RuntimeError):
    """Base class for expected core failures."""


class ConfigurationError(TelegramCoreError):
    """Required local configuration is missing or invalid."""


class NotAuthorizedError(TelegramCoreError):
    """The account has not completed Telegram authorization."""


class TelegramOperationError(TelegramCoreError):
    """TDLib rejected or timed out an operation."""


class IdempotencyConflictError(TelegramCoreError):
    """An idempotency key was reused for a different payload."""


class AmbiguousWriteError(TelegramCoreError):
    """A previous write may have reached Telegram and must not be retried."""
