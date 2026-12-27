"""Minimal IPP request builders.

Adapted from ha-ipp-print v0.12.6, commit 84df9f1089826fa916a41d6f6e8361496acb41d6,
Copyright (c) William Leonhardt, MIT license; see LICENSE.ipp-print.
"""

from __future__ import annotations

from dataclasses import dataclass


def _attr(tag: int, name: bytes, value: bytes) -> bytes:
    return (
        tag.to_bytes(1, "big")
        + len(name).to_bytes(2, "big")
        + name
        + len(value).to_bytes(2, "big")
        + value
    )


def _request(operation: int, printer_uri: str, extra: bytes = b"", target: bytes = b"") -> bytes:
    return (
        b"\x02\x00"
        + operation.to_bytes(2, "big")
        + (1).to_bytes(4, "big")
        + b"\x01"
        + _attr(0x47, b"attributes-charset", b"utf-8")
        + _attr(0x48, b"attributes-natural-language", b"en")
        + _attr(0x45, b"printer-uri", printer_uri.encode())
        + target
        + _attr(0x42, b"requesting-user-name", b"anonymous")
        + extra
        + b"\x03"
    )


def build_print_job(printer_uri: str, marker: str, *, document_format: bytes = b"application/pdf") -> bytes:
    """Build the attributes preceding the document bytes."""
    return _request(
        0x0002,
        printer_uri,
        _attr(0x42, b"job-name", marker.encode("ascii"))
        + _attr(0x49, b"document-format", document_format),
    )


def build_printer_probe(printer_uri: str) -> bytes:
    return _request(
        0x000B,
        printer_uri,
        _attr(0x44, b"requested-attributes", b"document-format-supported"),
    )


MEDIA_ATTRIBUTES = ("media-default", "media-supported", "sides-default", "sides-supported",
                    "media-type-supported", "media-source-supported")


def build_media_probe(printer_uri: str) -> bytes:
    extra = b"".join(
        _attr(0x44, b"requested-attributes" if index == 0 else b"", name.encode())
        for index, name in enumerate(MEDIA_ATTRIBUTES)
    )
    return _request(0x000B, printer_uri, extra)


def build_job_request(operation: int, printer_uri: str, job_id: int) -> bytes:
    if operation not in (0x0008, 0x0009):
        raise ValueError("unsupported job operation")
    if type(job_id) is not int or not 1 <= job_id <= 2**31 - 1:
        raise ValueError("invalid job ID")
    target = _attr(0x21, b"job-id", job_id.to_bytes(4, "big", signed=True))
    extra = b""
    if operation == 9:
        extra += _attr(0x44, b"requested-attributes", b"job-id")
        extra += _attr(0x44, b"", b"job-name")
        extra += _attr(0x44, b"", b"job-state")
    return _request(operation, printer_uri, extra, target)


@dataclass(frozen=True)
class Resolution:
    x: int
    y: int
    units: int


@dataclass(frozen=True)
class LocalizedText:
    language: str
    text: str


@dataclass(frozen=True)
class UnknownValue:
    tag: int
    raw: bytes


@dataclass
class AttributeGroup:
    tag: int
    attributes: dict[str, list]
    value_tags: dict[str, list[int]]


@dataclass
class IppResponse:
    version: bytes
    status: int
    request_id: int
    groups: list[AttributeGroup]

    def attributes(self, tags: tuple[int, ...] | None = None) -> dict[str, list]:
        result: dict[str, list] = {}
        for group in self.groups:
            if tags is None or group.tag in tags:
                for name, values in group.attributes.items():
                    result.setdefault(name, []).extend(values)
        return result


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.offset = 8
        self.count = 0

    def take(self, size: int) -> bytes:
        if self.offset + size > len(self.data):
            raise ValueError("truncated IPP attribute")
        result = self.data[self.offset : self.offset + size]
        self.offset += size
        return result

    def field(self) -> bytes:
        return self.take(int.from_bytes(self.take(2), "big"))

    def record(self) -> tuple[int, str, bytes]:
        self.count += 1
        if self.count > 8192:
            raise ValueError("too many IPP values")
        tag = self.take(1)[0]
        if tag < 0x10:
            return tag, "", b""
        name = self.field().decode("utf-8", "replace")
        if len(name) > 255:
            raise ValueError("IPP attribute name too long")
        return tag, name, self.field()

    def value(self, tag: int, raw: bytes, depth: int = 0):
        if tag in (0x21, 0x23):
            if len(raw) != 4:
                raise ValueError("IPP integer/enum must contain four bytes")
            return int.from_bytes(raw, "big", signed=True)
        if tag == 0x22:
            if raw not in (b"\x00", b"\x01"):
                raise ValueError("invalid IPP boolean")
            return raw == b"\x01"
        if tag == 0x33:
            if len(raw) != 8:
                raise ValueError("IPP integer range must contain eight bytes")
            return (
                int.from_bytes(raw[:4], "big", signed=True),
                int.from_bytes(raw[4:], "big", signed=True),
            )
        if tag == 0x32:
            if len(raw) != 9 or raw[8] not in (3, 4):
                raise ValueError("invalid IPP resolution")
            x = int.from_bytes(raw[:4], "big", signed=True)
            y = int.from_bytes(raw[4:8], "big", signed=True)
            if x <= 0 or y <= 0:
                raise ValueError("invalid IPP resolution")
            return Resolution(x, y, raw[8])
        if tag in (0x35, 0x36):
            if len(raw) < 4:
                raise ValueError("truncated IPP localized text")
            length = int.from_bytes(raw[:2], "big")
            offset = 2 + length
            if offset + 2 > len(raw):
                raise ValueError("truncated IPP language")
            text_length = int.from_bytes(raw[offset : offset + 2], "big")
            if offset + 2 + text_length != len(raw):
                raise ValueError("invalid IPP localized text length")
            return LocalizedText(
                raw[2:offset].decode("utf-8", "replace"),
                raw[offset + 2 :].decode("utf-8", "replace"),
            )
        if tag == 0x34:
            if raw or depth >= 8:
                raise ValueError("invalid or too deeply nested IPP collection")
            members: dict[str, list] = {}
            current = None
            while True:
                member_tag, name, data = self.record()
                if name:
                    raise ValueError("IPP collection member must have an empty name")
                if member_tag == 0x37:
                    if data or current is not None and not members[current]:
                        raise ValueError("invalid IPP collection end")
                    return members
                if member_tag == 0x4A:
                    if current is not None and not members[current]:
                        raise ValueError("IPP collection member has no value")
                    current = data.decode("utf-8", "replace")
                    if not current or len(current) > 255 or current in members:
                        raise ValueError("invalid IPP collection member name")
                    members[current] = []
                elif member_tag < 0x10 or current is None:
                    raise ValueError("invalid IPP collection")
                else:
                    members[current].append(self.value(member_tag, data, depth + 1))
        if tag in (0x37, 0x4A):
            raise ValueError("IPP collection delimiter outside a collection")
        if tag in (0x41, 0x42, 0x44, 0x45, 0x46, 0x47, 0x48, 0x49):
            return raw.decode("utf-8", "replace")
        return UnknownValue(tag, raw)


def decode_response(data: bytes) -> IppResponse:
    if len(data) < 8:
        raise ValueError("IPP response too short")
    if len(data) > 1024 * 1024:
        raise ValueError("IPP response exceeds the 1 MiB limit")
    if data[:2] not in (b"\x01\x00", b"\x01\x01", b"\x02\x00", b"\x02\x01", b"\x02\x02"):
        raise ValueError("invalid IPP response version")
    reader = _Reader(data)
    groups = []
    current = None
    group = None
    while reader.offset < len(data):
        tag, name, raw = reader.record()
        if tag == 3:
            if reader.offset != len(data):
                raise ValueError("unexpected data after IPP attributes")
            return IppResponse(
                data[:2], int.from_bytes(data[2:4], "big"),
                int.from_bytes(data[4:8], "big"), groups,
            )
        if tag < 0x10:
            if not tag or len(groups) >= 128:
                raise ValueError("invalid or too many IPP groups")
            group = AttributeGroup(tag, {}, {})
            groups.append(group)
            current = None
            continue
        if group is None:
            raise ValueError("IPP value outside an attribute group")
        current = name or current
        value = reader.value(tag, raw)
        if current is None:
            raise ValueError("IPP value without an attribute name")
        group.attributes.setdefault(current, []).append(value)
        group.value_tags.setdefault(current, []).append(tag)
    raise ValueError("IPP response missing end-of-attributes")
