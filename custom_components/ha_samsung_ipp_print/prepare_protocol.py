"""Limits and media types shared by the Core proxy and add-on."""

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


def parse_page(value):
    if not value or len(value) > 3 or not value.isascii() or not value.isdecimal() or value[0] == "0":
        raise ValueError("Invalid page")
    page = int(value)
    if page > MAX_PAGES:
        raise ValueError("Invalid page")
    return page
