"""Exception types that tell the job queue how to react to a failure."""


class ClipAgentError(Exception):
    """Base class. A plain ClipAgentError is retried with backoff."""


class PermanentError(ClipAgentError):
    """Retrying cannot help (bad input, unsupported media, invalid metadata)."""


class RightsError(PermanentError):
    """The source is not covered by an active authorization."""


class BotCheck(PermanentError):
    """YouTube wants proof that a person is watching. That is respected: nothing is tried again by itself."""


class DuplicateError(PermanentError):
    """The same source or clip already exists."""

    def __init__(self, message: str, existing_id: int | None = None):
        super().__init__(message)
        self.existing_id = existing_id


class RetryLater(ClipAgentError):
    """Try again after `delay` seconds without using up an attempt.

    Used while offline and while a posting limit is in force.
    """

    def __init__(self, message: str, delay: float = 300):
        super().__init__(message)
        self.delay = delay
