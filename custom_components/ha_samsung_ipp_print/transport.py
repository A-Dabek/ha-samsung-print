"""Bounded IPP transport for the add-on queue.

Adapted from ha-ipp-print v0.12.6, commit 84df9f1089826fa916a41d6f6e8361496acb41d6,
Copyright (c) William Leonhardt, MIT license; see LICENSE.ipp-print.
"""

from __future__ import annotations

import aiohttp
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import normalize_host
from .ipp_wire import build_job_request, build_print_job, build_printer_probe, decode_response

MAX_RESPONSE_BYTES = 1024 * 1024
CHUNK_BYTES = 64 * 1024
POLL_TIMEOUT = 10
PRINT_TIMEOUT = 120


class IppError(Exception):
    """A printer communication or protocol failure."""


class SubmissionError(IppError):
    """A submission failure, possibly after the queue created a job."""

    def __init__(self, message: str, *, job_may_exist: bool) -> None:
        super().__init__(message)
        self.job_may_exist = job_may_exist


class HistoryLost(IppError):
    """The queue no longer has the bound job."""


def _single(attributes: dict, name: str, *, required: bool = True):
    values = attributes.get(name)
    if values is None and not required:
        return None
    if values is None or len(values) != 1:
        raise IppError(f"Missing or conflicting {name}")
    return values[0]


def _state(value: object) -> str:
    states = {
        3: "queued",
        4: "queued",
        5: "printing",
        6: "stopped",
        7: "canceled",
        8: "aborted",
        9: "completed",
    }
    if type(value) is not int or value not in states:
        raise IppError("Invalid job state")
    return states[value]


class QueueClient:
    def __init__(self, hass, host: str) -> None:
        host = normalize_host(host)
        self._session = async_get_clientsession(hass)
        self._url = f"http://{host}:631/printers/Samsung"
        self._uri = f"ipp://{host}:631/printers/Samsung"

    async def _post(self, body: bytes, timeout: int):
        try:
            async with self._session.post(
                self._url,
                data=body,
                headers={"Content-Type": "application/ipp"},
                timeout=aiohttp.ClientTimeout(total=timeout),
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise IppError(f"IPP endpoint returned HTTP {response.status}")
                content = bytearray()
                async for chunk in response.content.iter_chunked(CHUNK_BYTES):
                    if len(content) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise IppError("IPP response exceeds limit")
                    content.extend(chunk)
            result = decode_response(bytes(content))
            if result.request_id != 1:
                raise IppError("IPP response request ID mismatch")
            return result
        except (aiohttp.ClientError, TimeoutError, ValueError, OSError) as exc:
            raise IppError("IPP communication failed") from exc

    async def probe(self) -> None:
        response = await self._post(build_printer_probe(self._uri), POLL_TIMEOUT)
        if response.status not in (0, 1, 2):
            raise IppError("IPP queue probe rejected")
        formats = response.attributes((1, 4)).get("document-format-supported", [])
        if not formats or any(type(value) is not str for value in formats) or "application/pdf" not in formats:
            raise IppError("IPP queue does not advertise PDF")

    async def submit(self, document: bytes, marker: str) -> tuple[int, str]:
        try:
            response = await self._post(
                build_print_job(self._uri, marker) + document, PRINT_TIMEOUT
            )
        except IppError as exc:
            raise SubmissionError("Print result is unknown", job_may_exist=True) from exc
        if response.status not in (0, 1, 2):
            ambiguous = response.status >= 0x0500 or response.status < 0x0400
            raise SubmissionError("Print request rejected", job_may_exist=ambiguous)
        attributes = response.attributes()
        try:
            job_id = _single(attributes, "job-id")
            if type(job_id) is not int or not 1 <= job_id <= 2**31 - 1:
                raise IppError("Invalid job ID")
            value = _single(attributes, "job-state", required=False)
            state = "unknown" if value is None else _state(value)
        except IppError as exc:
            raise SubmissionError("Print result is unknown", job_may_exist=True) from exc
        return job_id, state

    async def status(self, job_id: int, marker: str) -> str:
        response = await self._post(
            build_job_request(9, self._uri, job_id), POLL_TIMEOUT
        )
        if response.status == 0x0406:
            raise HistoryLost("IPP job no longer exists")
        if response.status not in (0, 1, 2):
            raise IppError("IPP job status unavailable")
        attributes = response.attributes()
        returned_id = _single(attributes, "job-id")
        if type(returned_id) is not int or returned_id != job_id:
            raise IppError("IPP job ID mismatch")
        returned_marker = _single(attributes, "job-name")
        if type(returned_marker) is not str:
            raise IppError("IPP job marker unavailable")
        if returned_marker != marker:
            raise HistoryLost("IPP job has been replaced")
        return _state(_single(attributes, "job-state"))

    async def cancel(self, job_id: int) -> None:
        response = await self._post(
            build_job_request(8, self._uri, job_id), POLL_TIMEOUT
        )
        if response.status not in (0, 1, 2):
            raise IppError("IPP cancel request rejected")
        returned_id = _single(response.attributes(), "job-id", required=False)
        if returned_id is not None and (type(returned_id) is not int or returned_id != job_id):
            raise IppError("IPP cancel job ID mismatch")


async def verify_queue(hass, host: str) -> None:
    try:
        await QueueClient(hass, host).probe()
    except IppError as exc:
        raise OSError("IPP queue unavailable") from exc
