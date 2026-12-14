"""Expected errors safe to describe to application users."""


class ApplicationError(Exception):
    """A recoverable, user-facing problem."""


class ValidationError(ApplicationError):
    """Input does not satisfy a documented rule."""


class DuplicateImportError(ApplicationError):
    """The same source and cleaning policy were already imported."""


class ConflictError(ApplicationError):
    """A record changed since the user opened it."""


class ResourceLimitError(ApplicationError):
    """An operation exceeds its configured resource budget."""


class ImportUnavailableError(ApplicationError):
    """A CSV worker was unavailable or stopped before producing a result."""
