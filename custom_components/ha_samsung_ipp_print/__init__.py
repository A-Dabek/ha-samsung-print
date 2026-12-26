"""HA views for the Samsung add-on's single IPP queue."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
import logging
from pathlib import Path
import secrets

from aiohttp import web
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import HomeAssistantView, StaticPathConfig, require_admin
from homeassistant.loader import async_get_integration

from .const import CONF_HOST, DOMAIN, MAX_PDF_BYTES, normalize_host
from .prepare import OptionsView, PrepareView, PreviewView
from .transport import HistoryLost, IppError, QueueClient, SubmissionError

ROOT = f"/api/{DOMAIN}"
UPLOAD_TIMEOUT = 60
MAX_JOBS = 128
TOKEN_HEADER = "X-HA-Samsung-Job-Token"
TERMINAL_STATES = frozenset(("canceled", "aborted", "completed"))
_LOGGER = logging.getLogger(__name__)
_STATE_LABELS = frozenset(("accepted", "queued", "printing", "stopped", "canceled", "aborted", "completed", "unknown"))


def _state_label(state):
    return state if state in _STATE_LABELS else "unrecognized"


@dataclass
class Job:
    token: str
    state: str
    cancel_attempted: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Runtime:
    def __init__(self, client: QueueClient, lock: asyncio.Lock | None = None) -> None:
        self.client = client
        self.lock = lock if lock is not None else asyncio.Lock()
        self.jobs: OrderedDict[int, Job] = OrderedDict()

    def remember(self, job_id: int, job: Job) -> None:
        self.jobs[job_id] = job
        self.jobs.move_to_end(job_id)
        if len(self.jobs) > MAX_JOBS:
            self.jobs.popitem(last=False)


def _error(message: str, status: int, job_may_exist: bool = False):
    return web.json_response(
        {"message": message, "job_may_exist": job_may_exist}, status=status,
        headers={"Cache-Control": "no-store"},
    )


def _runtime(request):
    return request.app["hass"].data[DOMAIN].get("runtime")


def _job_id(raw: str) -> int | None:
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
        return None
    job_id = int(raw)
    return job_id if 1 <= job_id <= 2**31 - 1 else None


def _bound(request, job_id):
    runtime = _runtime(request)
    parsed_id = _job_id(job_id)
    if runtime is None or parsed_id is None:
        return None
    job = runtime.jobs.get(parsed_id)
    token = request.headers.get(TOKEN_HEADER, "")
    if (
        job is None
        or len(token) != 32
        or not token.isascii()
        or not secrets.compare_digest(job.token, token)
    ):
        return None
    return runtime, parsed_id, job


def _still_bound(request, runtime, job_id, job):
    return _runtime(request) is runtime and runtime.jobs.get(job_id) is job


def _success(job_id, job):
    return web.json_response(
        {"job_id": job_id, "state": job.state, "job_token": job.token},
        headers={"Cache-Control": "no-store"},
    )


def _marker(token):
    return f"ha-samsung-{token}"


async def _observe(request, runtime, job_id, job):
    if not _still_bound(request, runtime, job_id, job):
        return _error("Unknown job", 404)
    if job.state in TERMINAL_STATES or job.state == "unknown":
        return None
    try:
        state = await runtime.client.status(job_id, _marker(job.token))
    except HistoryLost:
        state = "unknown"
    except IppError:
        _LOGGER.debug("Job status temporarily unavailable")
        if not _still_bound(request, runtime, job_id, job):
            return _error("Unknown job", 404)
        return _error("Job status temporarily unavailable", 502)
    if not _still_bound(request, runtime, job_id, job):
        return _error("Unknown job", 404)
    if job.state != state:
        _LOGGER.debug("Job state changed: %s -> %s", _state_label(job.state), _state_label(state))
    job.state = state
    return None


class PrintView(HomeAssistantView):
    url = f"{ROOT}/print"
    name = f"api:{DOMAIN}:print"

    @require_admin
    async def post(self, request):
        runtime = _runtime(request)
        if runtime is None:
            return _error("Printer is not configured", 503)
        if runtime.lock.locked():
            return _error("Another submission is in progress", 409)
        async with runtime.lock:
            try:
                async with asyncio.timeout(UPLOAD_TIMEOUT):
                    reader = await request.multipart()
                    part = await reader.next()
                    if part is None or getattr(part, "name", None) != "file" or getattr(part, "filename", None) is None:
                        return _error("Expected a PDF file", 400)
                    document = bytearray()
                    while True:
                        chunk = await part.read_chunk(size=64 * 1024)
                        if not chunk:
                            break
                        document.extend(chunk)
                        if len(document) > MAX_PDF_BYTES:
                            return _error("PDF exceeds size limit", 413)
                    if await reader.next() is not None:
                        return _error("Only one file is allowed", 400)
            except (ValueError, AssertionError, OSError, TimeoutError):
                return _error("Invalid or incomplete upload", 400)
            if b"%PDF-" not in document[:1024]:
                return _error("Expected a PDF file", 400)
            if _runtime(request) is not runtime:
                return _error("Printer is not configured", 503)
            token = secrets.token_hex(16)
            _LOGGER.debug("Print submission dispatched")
            try:
                job_id, state = await runtime.client.submit(bytes(document), _marker(token))
            except SubmissionError as exc:
                if _runtime(request) is not runtime:
                    _LOGGER.debug("Print submission uncertain: runtime changed")
                    return _error("Print result is unknown", 502, True)
                if exc.job_may_exist:
                    _LOGGER.debug("Print submission uncertain")
                else:
                    _LOGGER.debug("Print submission definitely rejected")
                return _error(
                    str(exc), 502 if exc.job_may_exist else 400, exc.job_may_exist
                )
            if _runtime(request) is not runtime:
                _LOGGER.debug("Print submission uncertain: runtime changed")
                return _error("Print result is unknown", 502, True)
            _LOGGER.debug("Print submission accepted: state=%s", _state_label(state))
            job = Job(token, state)
            runtime.remember(job_id, job)
            return _success(job_id, job)


class JobView(HomeAssistantView):
    url = f"{ROOT}/job/{{job_id}}"
    name = f"api:{DOMAIN}:job"

    @require_admin
    async def get(self, request, job_id):
        binding = _bound(request, job_id)
        if binding is None:
            return _error("Unknown job", 404)
        runtime, parsed_id, job = binding
        async with job.lock:
            error = await _observe(request, runtime, parsed_id, job)
            if error is not None:
                return error
            return _success(parsed_id, job)


class CancelView(HomeAssistantView):
    url = f"{ROOT}/job/{{job_id}}/cancel"
    name = f"api:{DOMAIN}:cancel"

    @require_admin
    async def post(self, request, job_id):
        binding = _bound(request, job_id)
        if binding is None:
            return _error("Unknown job", 404)
        runtime, parsed_id, job = binding
        async with job.lock:
            error = await _observe(request, runtime, parsed_id, job)
            if error is not None:
                return error
            if job.state in TERMINAL_STATES or job.state == "unknown":
                return _success(parsed_id, job)
            if job.cancel_attempted:
                return _error("Cancellation not confirmed", 502)
            job.cancel_attempted = True
            _LOGGER.debug("Cancellation requested")
            try:
                await runtime.client.cancel(parsed_id)
            except IppError:
                _LOGGER.debug("Cancellation uncertain: request failed")
                if not _still_bound(request, runtime, parsed_id, job):
                    return _error("Unknown job", 404)
                return _error("Cancellation not confirmed", 502)
            if not _still_bound(request, runtime, parsed_id, job):
                _LOGGER.debug("Cancellation uncertain: binding changed")
                return _error("Unknown job", 404)
            error = await _observe(request, runtime, parsed_id, job)
            if error is not None:
                _LOGGER.debug("Cancellation uncertain: readback failed")
                return error
            if job.state not in TERMINAL_STATES and job.state != "unknown":
                _LOGGER.debug("Cancellation uncertain: readback active")
                return _error("Cancellation not confirmed", 502)
            if job.state == "unknown":
                _LOGGER.debug("Cancellation uncertain: history lost")
            else:
                _LOGGER.debug("Cancellation readback confirmed: state=%s", _state_label(job.state))
            return _success(parsed_id, job)


async def async_setup(hass, config):
    hass.data.setdefault(DOMAIN, {}).setdefault("submission_lock", asyncio.Lock())
    hass.data[DOMAIN].setdefault("preparation_lock", asyncio.Lock())
    # Keep the card and its relative image module in the same versioned directory.
    integration = await async_get_integration(hass, DOMAIN)
    base = f"/{DOMAIN}/{integration.version}"
    await hass.http.async_register_static_paths([
        StaticPathConfig(f"{base}/{name}", str(Path(__file__).parent / "static" / name), False)
        for name in ("card.js", "image-pdf.js")
    ])
    add_extra_js_url(hass, f"{base}/card.js")
    hass.http.register_view(PrintView)
    hass.http.register_view(PrepareView)
    hass.http.register_view(PreviewView)
    hass.http.register_view(OptionsView)
    hass.http.register_view(JobView)
    hass.http.register_view(CancelView)
    return True


async def async_setup_entry(hass, entry):
    if "runtime" in hass.data[DOMAIN]:
        return False
    host = normalize_host(entry.data[CONF_HOST])
    hass.data[DOMAIN]["runtime"] = Runtime(
        QueueClient(hass, host),
        hass.data[DOMAIN]["submission_lock"],
    )
    hass.data[DOMAIN]["runtime"].host = host
    return True


async def async_unload_entry(hass, entry):
    hass.data[DOMAIN].pop("runtime", None)
    return True
