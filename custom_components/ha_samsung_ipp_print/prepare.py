"""Bounded preparation proxy to the configured add-on."""

import asyncio
from contextlib import suppress
import json
import logging

import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView, require_admin
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN
from .prepare_protocol import (
    DOCX_TYPE, JSON_TYPE, validate_options, MAX_DOCUMENT_BYTES, MAX_OPTIONS_BYTES, MAX_PREVIEW_BYTES, OPTIONS_PATH,
    PAGE_COUNT_HEADER, PAGE_HEADER, PDF_TYPE, PNG_SIGNATURE, PNG_TYPE, PREPARE_PATH, PREPARE_PORT,
    PREVIEW_PATH, TIMEOUT, parse_page, LAYOUT_HEADER, MAX_LAYOUT_BYTES, parse_layout,
)

OPTIONS_TIMEOUT = 15
LAYOUT_TYPE = "application/octet-stream"


def error(message, status):
    return web.json_response(
        {"message": message, "job_may_exist": False},
        status=status,
        headers={"Cache-Control": "no-store"},
    )


async def until_disconnected(request, operation):
    task = asyncio.create_task(operation)
    try:
        while True:
            connection = request.transport
            if connection is None or connection.is_closing():
                raise ConnectionError
            done, _ = await asyncio.wait((task,), timeout=0.25)
            if done:
                return task.result()
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


async def fetch_prepared(session, host, document, page, layout=None):
    preview = page is not None
    path = PREVIEW_PATH if preview else PREPARE_PATH
    content_type = PNG_TYPE if preview else PDF_TYPE
    headers = {"Content-Type": PDF_TYPE if preview or layout else DOCX_TYPE}
    if layout:
        headers[LAYOUT_HEADER] = layout
    if preview:
        headers[PAGE_HEADER] = str(page)
    async with session.post(
        f"http://{host}:{PREPARE_PORT}{path}",
        data=document,
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=TIMEOUT),
        allow_redirects=False,
    ) as response:
        if (response.status != 200 or response.headers.get("Content-Type") != content_type
                or response.headers.get("Content-Encoding")):
            raise ValueError
        result_headers = {"Cache-Control": "no-store"}
        if preview:
            count = parse_page(response.headers.get(PAGE_COUNT_HEADER))
            if count < page:
                raise ValueError
            result_headers[PAGE_COUNT_HEADER] = str(count)
        document_out = bytearray()
        maximum = MAX_PREVIEW_BYTES if preview else MAX_DOCUMENT_BYTES
        async for chunk in response.content.iter_chunked(65536):
            document_out.extend(chunk)
            if len(document_out) > maximum:
                raise ValueError
        if not document_out.startswith(PNG_SIGNATURE if preview else b"%PDF-"):
            raise ValueError
        return web.Response(body=bytes(document_out), content_type=content_type, headers=result_headers)


class PrepareView(HomeAssistantView):
    url = f"/api/{DOMAIN}/prepare"
    name = f"api:{DOMAIN}:prepare"
    preview = False

    @require_admin
    async def post(self, request):
        state = request.app["hass"].data[DOMAIN]
        runtime = state.get("runtime")
        if runtime is None:
            return error("Printer is not configured", 503)
        lock = state["preparation_lock"]
        if lock.locked():
            return error("Preparation is busy", 409)
        async with lock:
            request_type = request.headers.get("Content-Type")
            allowed = (PDF_TYPE,) if self.preview else (DOCX_TYPE, LAYOUT_TYPE)
            if (request_type not in allowed or request.headers.getall(LAYOUT_HEADER, [])
                    or request.headers.get("Content-Encoding")
                    or request.headers.get("Transfer-Encoding")):
                return error("Invalid document request", 400)
            page = None
            pages = request.headers.getall(PAGE_HEADER, [])
            if pages or self.preview:
                try:
                    if not self.preview or len(pages) != 1:
                        raise ValueError
                    page = parse_page(pages[0])
                except ValueError:
                    return error("Invalid preview page", 400)
            lengths = request.headers.getall("Content-Length", [])
            if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal() or len(lengths[0]) > 10:
                return error("Invalid document request", 400)
            length = int(lengths[0])
            has_layout = request_type == LAYOUT_TYPE
            maximum = MAX_DOCUMENT_BYTES + (MAX_LAYOUT_BYTES + 1 if has_layout else 0)
            if length < 1 or length > maximum:
                return error("Invalid document size", 413)
            try:
                async with asyncio.timeout(TIMEOUT):
                    document = bytearray()
                    async for chunk in request.content.iter_chunked(65536):
                        document.extend(chunk)
                        if len(document) > length:
                            return error("Invalid document size", 400)
                    if len(document) != length:
                        return error("Invalid document size", 400)
                    layout = None
                    if has_layout:
                        # The browser sends one ASCII JSON line followed by the
                        # exact PDF. Only the private add-on hop uses a header.
                        try:
                            end = document.index(b"\n", 0, MAX_LAYOUT_BYTES + 1)
                            layout = document[:end].decode("ascii")
                            if not layout.isprintable():
                                raise ValueError
                            parse_layout(layout)
                        except ValueError:
                            return error("Invalid layout", 400)
                        del document[:end + 1]
                        if not 0 < len(document) <= MAX_DOCUMENT_BYTES:
                            return error("Invalid document size", 413)
                    if state.get("runtime") is not runtime:
                        return error("Printer is not configured", 503)
                    session = async_get_clientsession(request.app["hass"])
                    result = await until_disconnected(request, fetch_prepared(session, runtime.host, bytes(document), page, layout))
                    if state.get("runtime") is not runtime:
                        return error("Printer is not configured", 503)
                    return result
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as exc:
                reason = ("timeout" if isinstance(exc, TimeoutError) else
                          "response" if isinstance(exc, ValueError) else "connection")
                logging.getLogger(__name__).warning("%s: %s", "preview" if self.preview else "prepare", reason)
                return error("Document preparation unavailable", 502)


class PreviewView(PrepareView):
    url = f"/api/{DOMAIN}/preview"
    name = f"api:{DOMAIN}:preview"
    preview = True


async def fetch_options(session, host):
    async with session.get(
        f"http://{host}:{PREPARE_PORT}{OPTIONS_PATH}",
        timeout=aiohttp.ClientTimeout(total=OPTIONS_TIMEOUT),
        allow_redirects=False,
    ) as response:
        if (response.status != 200 or response.headers.get("Content-Type") != JSON_TYPE
                or response.headers.get("Content-Encoding")):
            raise ValueError
        data = bytearray()
        async for chunk in response.content.iter_chunked(1024):
            data.extend(chunk)
            if len(data) > MAX_OPTIONS_BYTES:
                raise ValueError
        try:
            result = json.loads(data)
        except RecursionError as exc:
            raise ValueError from exc
        return validate_options(result)


class OptionsView(HomeAssistantView):
    """Return only shared default settings, never raw queue/device information."""

    url = f"/api/{DOMAIN}/options"
    name = f"api:{DOMAIN}:options"

    @require_admin
    async def get(self, request):
        hass = request.app["hass"]
        state = hass.data[DOMAIN]
        runtime = state.get("runtime")
        if runtime is None:
            return error("Printer is not configured", 503)
        try:
            result = await until_disconnected(
                request, fetch_options(async_get_clientsession(hass), runtime.host)
            )
        except (aiohttp.ClientError, OSError, TimeoutError, ValueError):
            return error("Paper settings unavailable", 502)
        if state.get("runtime") is not runtime:
            return error("Printer is not configured", 503)
        return web.json_response(result, headers={"Cache-Control": "no-store"})
