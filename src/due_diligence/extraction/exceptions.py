"""Explicit exception hierarchy for document extraction."""


class ExtractionError(Exception):
    """Base error raised by the document extraction engine."""


class InputNotFoundError(ExtractionError):
    """Raised when the target input file does not exist or is not a file."""


class UnsupportedFormatError(ExtractionError):
    """Raised when a file extension or MIME type is not supported."""


class ResourceLimitExceededError(ExtractionError):
    """Raised when a configured page, cell, field, or asset safety limit is exceeded."""


class ConfigurationOrGateError(ExtractionError):
    """Raised when required configuration or licensing gate artifacts are missing."""


class CorruptDocumentError(ExtractionError):
    """Raised when a document cannot be parsed due to structural corruption."""


class EncryptedDocumentError(ExtractionError):
    """Raised when an encrypted document cannot be read without credentials."""
