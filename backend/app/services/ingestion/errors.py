"""Processing errors.

``code`` is stable and machine-readable. The user message always comes from the catalogue
below or from a message written for users, never from a library exception.
"""

MESSAGES: dict[str, str] = {
    "CORRUPT_FILE": "The file is damaged or could not be read.",
    "ENCRYPTED_DOCUMENT": "The document is password-protected. Remove the password and "
    "upload it again.",
    "UNSUPPORTED_FORMAT": "This file type is not supported.",
    "EXTRACTION_FAILED": "The content of the document could not be read.",
    "NO_EXTRACTABLE_TEXT": "No text was found in the document.",
    "OCR_UNAVAILABLE": "This is a scanned document, and text recognition (OCR) is not "
    "available on this server.",
    "STORED_FILE_MISSING": "The stored file could not be found. Delete the document and "
    "upload it again.",
    "CHECKSUM_MISMATCH": "The stored file does not match the upload. Delete the document and "
    "upload it again.",
    "STORAGE_UNAVAILABLE": "File storage is temporarily unavailable.",
    "DATABASE_UNAVAILABLE": "The service database is temporarily unavailable.",
    "QUEUE_UNAVAILABLE": "The document was stored but could not be queued. Retry in a moment.",
    "EMBEDDING_UNAVAILABLE": "The embedding service is temporarily unavailable.",
    "EMBEDDING_FAILED": "The search index entries could not be computed.",
    "EMBEDDING_DIMENSION_MISMATCH": "The embedding model does not match the search index. An "
    "administrator needs to check the configuration.",
    "VECTOR_STORE_UNAVAILABLE": "The search index is temporarily unavailable.",
    "VECTOR_STORE_ERROR": "The search index refused the document.",
    "PROCESSING_TIMEOUT": "Processing took too long and was stopped.",
    "WORKER_LOST": "Processing was interrupted repeatedly and was stopped.",
    "PIPELINE_INCOMPLETE": "Processing is not fully configured on this server.",
    "INTERNAL_ERROR": "Processing failed because of an internal error.",
}


class ProcessingError(Exception):
    """``user_retryable``: whether a person may retry once automatic retries are over."""

    transient = False
    user_retryable = False

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.user_message = message or MESSAGES.get(code, MESSAGES["INTERNAL_ERROR"])
        super().__init__(code)


class PermanentError(ProcessingError):
    """Retrying the same file cannot succeed (corrupt, unsupported, over a limit)."""


class ConfigurationError(ProcessingError):
    """The server needs fixing (e.g. OCR missing). No automatic retry; a person may retry."""

    user_retryable = True


class TransientError(ProcessingError):
    """Likely to succeed later (timeouts, unavailable dependency)."""

    transient = True
    user_retryable = True
