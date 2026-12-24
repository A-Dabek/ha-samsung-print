"""Minimal IPP request builders.

Adapted from ha-ipp-print v0.12.6, commit 84df9f1089826fa916a41d6f6e8361496acb41d6,
Copyright (c) William Leonhardt, MIT license; see LICENSE.ipp-print.
"""

from __future__ import annotations


def _attr(tag: int, name: bytes, value: bytes) -> bytes:
    return (
        tag.to_bytes(1, "big")
        + len(name).to_bytes(2, "big")
        + name
        + len(value).to_bytes(2, "big")
        + value
    )


def _request(operation: int, printer_uri: str, extra: bytes = b"") -> bytes:
    return (
        b"\x02\x00"
        + operation.to_bytes(2, "big")
        + (1).to_bytes(4, "big")
        + b"\x01"
        + _attr(0x47, b"attributes-charset", b"utf-8")
        + _attr(0x48, b"attributes-natural-language", b"en")
        + _attr(0x45, b"printer-uri", printer_uri.encode())
        + _attr(0x42, b"requesting-user-name", b"anonymous")
        + extra
        + b"\x03"
    )


def build_print_job(printer_uri: str) -> bytes:
    """Build the attributes preceding the PDF bytes."""
    return _request(
        0x0002,
        printer_uri,
        _attr(0x42, b"job-name", b"Document.pdf")
        + _attr(0x49, b"document-format", b"application/pdf"),
    )


def build_printer_probe(printer_uri: str) -> bytes:
    return _request(
        0x000B,
        printer_uri,
        _attr(0x44, b"requested-attributes", b"printer-state"),
    )


def build_job_request(operation: int, printer_uri: str, job_id: int) -> bytes:
    if operation not in (0x0008, 0x0009):
        raise ValueError("unsupported job operation")
    if type(job_id) is not int or not 1 <= job_id <= 2**31 - 1:
        raise ValueError("invalid job ID")
    return _request(
        operation,
        printer_uri,
        _attr(0x21, b"job-id", job_id.to_bytes(4, "big", signed=True)),
    )
