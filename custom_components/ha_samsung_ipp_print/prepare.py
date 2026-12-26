"""Bounded preparation proxy to the configured add-on."""

import asyncio
from contextlib import suppress

import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView, require_admin
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN
from .prepare_protocol import DOCX_TYPE, MAX_DOCUMENT_BYTES, PDF_TYPE, PREPARE_PATH, PREPARE_PORT, TIMEOUT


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


async def fetch_pdf(session, host, document):
    async with session.post(
        f"http://{host}:{PREPARE_PORT}{PREPARE_PATH}",
        data=document,
        headers={"Content-Type": DOCX_TYPE},
        timeout=aiohttp.ClientTimeout(total=TIMEOUT),
        allow_redirects=False,
    ) as response:
        if (response.status != 200 or response.headers.get("Content-Type") != PDF_TYPE
                or response.headers.get("Content-Encoding")):
            raise ValueError
        pdf = bytearray()
        async for chunk in response.content.iter_chunked(65536):
            pdf.extend(chunk)
            if len(pdf) > MAX_DOCUMENT_BYTES:
                raise ValueError
        if not pdf.startswith(b"%PDF-"):
            raise ValueError
        return bytes(pdf)


class PrepareView(HomeAssistantView):
    url = f"/api/{DOMAIN}/prepare"
    name = f"api:{DOMAIN}:prepare"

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
            if request.headers.get("Content-Type") != DOCX_TYPE or request.headers.get("Content-Encoding") or request.headers.get("Transfer-Encoding"):
                return error("Invalid document request", 400)
            lengths = request.headers.getall("Content-Length", [])
            if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal() or len(lengths[0]) > 10:
                return error("Invalid document request", 400)
            length = int(lengths[0])
            if length < 1 or length > MAX_DOCUMENT_BYTES:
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
                    if state.get("runtime") is not runtime:
                        return error("Printer is not configured", 503)
                    session = async_get_clientsession(request.app["hass"])
                    pdf = await until_disconnected(request, fetch_pdf(session, runtime.host, bytes(document)))
                    if state.get("runtime") is not runtime:
                        return error("Printer is not configured", 503)
                    return web.Response(body=pdf, content_type=PDF_TYPE, headers={"Cache-Control": "no-store"})
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError):
                return error("Document preparation unavailable", 502)
