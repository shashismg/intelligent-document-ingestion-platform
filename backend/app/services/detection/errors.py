class FileRejectedError(Exception):
    """A permanent, user-explainable rejection. ``message`` is safe to show to users."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
