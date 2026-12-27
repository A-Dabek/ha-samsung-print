"""Limits and media types shared by the Core proxy and add-on."""

import json
import re

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_TYPE = "application/pdf"
MAX_DOCUMENT_BYTES = 7 * 1024 * 1024
PREPARE_PORT = 8631
PREPARE_PATH = "/v1/prepare"
PREVIEW_PATH = "/v1/preview"
OPTIONS_PATH = "/v1/options"
JSON_TYPE = "application/json"
MAX_OPTIONS_BYTES = 4096
PNG_TYPE = "image/png"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PREVIEW_BYTES = 6 * 1024 * 1024
MAX_PAGES = 100
PAGE_HEADER = "X-HA-Samsung-Page"
PAGE_COUNT_HEADER = "X-HA-Samsung-Page-Count"
TIMEOUT = 60
KNOWN_MEDIA = frozenset({"iso_a4_210x297mm"})
MEDIA_CHOICES = {
    "media": KNOWN_MEDIA | {"iso_a5_148x210mm", "iso_a6_105x148mm", "iso_b5_176x250mm",
                            "jis_b5_182x257mm", "na_letter_8.5x11in", "na_legal_8.5x14in",
                            "iso_dl_110x220mm", "na_number-10_4.125x9.5in"},
    "media-type": {"stationery", "stationery-lightweight", "stationery-heavyweight", "recycled",
                   "stationery-recycled", "labels", "envelope", "cardstock", "bond", "transparency",
                   "stationery-letterhead", "stationery-preprinted", "auto"},
    "media-source": {"auto", "main", "manual", "tray-1", "tray-2", "by-pass-tray"},
}


def validate_options(result):
    if not isinstance(result, dict):
        raise ValueError
    fields = {"media_default", "sides_default"}
    if (not fields <= result.keys() or result.keys() - fields - MEDIA_CHOICES.keys()
            or result["media_default"] not in (*KNOWN_MEDIA, None)
            or result["sides_default"] not in ("one-sided", None)):
        raise ValueError
    for key, allowed in MEDIA_CHOICES.items():
        values = result.get(key, [])
        if (not isinstance(values, list) or len(values) > len(allowed)
                or any(not isinstance(v, str) or v not in allowed for v in values)
                or values != sorted(set(values))):
            raise ValueError
    return result


LAYOUT_HEADER = "X-HA-Samsung-Layout"
MAX_LAYOUT_BYTES = 512


def parse_layout(raw, count=None):
    unknown_count = count is None
    if unknown_count:
        count = MAX_PAGES
    if not isinstance(raw, str) or len(raw) > MAX_LAYOUT_BYTES or not raw.isascii():
        raise ValueError
    settings = json.loads(raw)
    if not isinstance(settings, list) or len(settings) != 5:
        raise ValueError
    ranges, copies, orientation, scale, margin = settings
    if (not isinstance(ranges, str) or type(copies) is not int or not 1 <= copies <= 10
            or orientation not in ("auto", "portrait", "landscape")
            or type(scale) is not int or not 10 <= scale <= 100
            or type(margin) is not int or not 0 <= margin <= 40
            or not 1 <= count <= MAX_PAGES):
        raise ValueError
    pages = []
    for interval in (ranges or f"1-{count}").split(","):
        if not re.fullmatch(r"[1-9][0-9]{0,2}(-[1-9][0-9]{0,2})?", interval):
            raise ValueError
        bounds = interval.split("-")
        first, last = int(bounds[0]), int(bounds[-1])
        if first > last or last > count or (pages and first <= pages[-1]):
            raise ValueError
        pages.extend(range(first, last + 1))
    if len(pages) * copies > MAX_PAGES and (ranges or not unknown_count):
        raise ValueError
    return pages, copies, orientation, scale, margin


def parse_page(value):
    if not value or len(value) > 3 or not value.isascii() or not value.isdecimal() or value[0] == "0":
        raise ValueError("Invalid page")
    page = int(value)
    if page > MAX_PAGES:
        raise ValueError("Invalid page")
    return page
