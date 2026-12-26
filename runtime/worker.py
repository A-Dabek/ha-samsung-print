"""Fail-closed interface for document preparation."""


class PreparationError(Exception):
    """A document could not be prepared safely."""


def convert_docx(document: bytes) -> bytes:
    """Reject preparation until the required confinement is available."""
    raise PreparationError("Document preparation is unavailable")
