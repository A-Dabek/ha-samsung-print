"""Bounded preparation proxy to the configured add-on."""

import asyncio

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
                    async with session.post(
                        f"http://{runtime.host}:{PREPARE_PORT}{PREPARE_PATH}",
                        data=bytes(document),
                        headers={"Content-Type": DOCX_TYPE},
                        timeout=aiohttp.ClientTimeout(total=TIMEOUT),
                        allow_redirects=False,
                    ) as response:
                        if response.status != 200 or response.headers.get("Content-Type") != PDF_TYPE or response.headers.get("Content-Encoding"):
                            return error("Document preparation unavailable", 502)
                        pdf = bytearray()
                        async for chunk in response.content.iter_chunked(65536):
                            pdf.extend(chunk)
                            if len(pdf) > MAX_DOCUMENT_BYTES:
                                return error("Document preparation unavailable", 502)
                    if state.get("runtime") is not runtime:
                        return error("Printer is not configured", 503)
                    if not pdf.startswith(b"%PDF-"):
                        return error("Document preparation unavailable", 502)
                    return web.Response(body=bytes(pdf), content_type=PDF_TYPE, headers={"Cache-Control": "no-store"})
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError):
                return error("Document preparation unavailable", 502)
