import importlib.util
import asyncio
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components/ha_samsung_ipp_print/ipp_wire.py"
)
spec = importlib.util.spec_from_file_location("ipp_wire", PATH)
ipp_wire = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"ipp_wire": ipp_wire}):
    spec.loader.exec_module(ipp_wire)


class IppWireTests(unittest.TestCase):
    def test_print_header_is_single_pdf_print_job(self):
        header = ipp_wire.build_print_job("ipp://addon.local.hass.io:631/printers/Samsung", "ha-samsung-token")
        self.assertEqual(header[:8], b"\x02\x00\x00\x02\x00\x00\x00\x01")
        self.assertIn(b"application/pdf", header)
        self.assertTrue(header.endswith(b"\x03"))

    def test_job_operations_and_range(self):
        for operation in (8, 9):
            request = ipp_wire.build_job_request(operation, "ipp://queue", 42)
            self.assertEqual(int.from_bytes(request[2:4], "big"), operation)
            self.assertIn(b"job-id\x00\x04\x00\x00\x00*", request)
            decoded = ipp_wire.decode_response(request)
            names = list(decoded.groups[0].attributes)
            self.assertEqual(names.index("job-id"), names.index("printer-uri") + 1)
        for job_id in (0, -1, 2**31, True):
            with self.assertRaises(ValueError):
                ipp_wire.build_job_request(8, "ipp://queue", job_id)

    def test_probe_is_read_only(self):
        probe = ipp_wire.build_printer_probe("ipp://queue")
        self.assertEqual(int.from_bytes(probe[2:4], "big"), 11)
        self.assertIn(b"document-format-supported", probe)

    def test_decode_job_attributes_and_reject_truncation(self):
        response = (
            b"\x02\x00\x00\x00\x00\x00\x00\x01\x02"
            + ipp_wire._attr(0x21, b"job-id", (42).to_bytes(4, "big"))
            + ipp_wire._attr(0x23, b"job-state", (5).to_bytes(4, "big"))
            + b"\x03"
        )
        self.assertEqual(ipp_wire.decode_response(response).attributes()["job-id"], [42])
        with self.assertRaises(ValueError):
            ipp_wire.decode_response(response[:-1])


def load_backend():
    package_name = "test_ha_ipp_package"
    root = PATH.parent
    package = types.ModuleType(package_name)
    package.__path__ = [str(root)]
    const = types.ModuleType(f"{package_name}.const")
    const.DOMAIN = "ha_samsung_ipp_print"
    const.CONF_HOST = "host"
    const.MAX_PDF_BYTES = 7 * 1024 * 1024
    const.normalize_host = lambda host: host

    aiohttp = types.ModuleType("aiohttp")
    aiohttp.ClientError = type("ClientError", (Exception,), {})
    aiohttp.ClientTimeout = lambda **kwargs: kwargs
    web = types.ModuleType("aiohttp.web")
    class JsonResponse(tuple):
        def __new__(cls, data, status=200, headers=None):
            response = super().__new__(cls, (status, data))
            response.headers = headers
            return response

    web.json_response = JsonResponse
    web.Response = types.SimpleNamespace
    aiohttp.web = web

    modules = {
        package_name: package,
        f"{package_name}.const": const,
        f"{package_name}.ipp_wire": ipp_wire,
        "aiohttp": aiohttp,
        "aiohttp.web": web,
    }
    for name in (
        "homeassistant",
        "homeassistant.loader",
        "homeassistant.helpers",
        "homeassistant.helpers.aiohttp_client",
        "homeassistant.components",
        "homeassistant.components.frontend",
        "homeassistant.components.http",
    ):
        modules[name] = types.ModuleType(name)
    modules["homeassistant.helpers.aiohttp_client"].async_get_clientsession = (
        lambda hass: hass.session
    )
    modules["homeassistant.components.frontend"].add_extra_js_url = (
        lambda hass, url: hass.urls.append(url)
    )
    async def get_integration(hass, domain):
        return hass.integrations[domain]

    modules["homeassistant.loader"].async_get_integration = get_integration
    http = modules["homeassistant.components.http"]
    http.HomeAssistantView = type("HomeAssistantView", (), {})
    http.StaticPathConfig = lambda *args: args

    def require_admin(method):
        async def wrapped(self, request, *args):
            if not request.admin:
                return (403, {})
            return await method(self, request, *args)
        return wrapped

    http.require_admin = require_admin
    with patch.dict(sys.modules, modules):
        for name in ("transport", "__init__"):
            fullname = package_name if name == "__init__" else f"{package_name}.{name}"
            path = root / f"{name}.py"
            module_spec = importlib.util.spec_from_file_location(fullname, path)
            module = importlib.util.module_from_spec(module_spec)
            sys.modules[fullname] = module
            module_spec.loader.exec_module(module)
            if name == "transport":
                transport = module
            else:
                backend = module
    return backend, transport


backend, transport = load_backend()
CONTRACT = json.loads((Path(__file__).parent / "ipp/job-contract.json").read_text())


class FakePart:
    name = "file"
    filename = "document.pdf"

    def __init__(self, data):
        self.data = data

    async def read_chunk(self, size):
        chunk, self.data = self.data[:size], self.data[size:]
        return chunk


class FakeReader:
    def __init__(self, data):
        self.part = FakePart(data)

    async def next(self):
        part, self.part = self.part, None
        return part


class FakeRequest:
    def __init__(self, runtime, data=b"%PDF-1.4", admin=True):
        self.app = {"hass": types.SimpleNamespace(data={backend.DOMAIN: {"runtime": runtime}})}
        self.data = data
        self.admin = admin
        self.headers = {}

    async def multipart(self):
        return FakeReader(self.data)


class PrepareProxyTests(unittest.IsolatedAsyncioTestCase):
    async def test_preview_admin_exact_bytes_and_response_limits(self):
        runtime = types.SimpleNamespace(host="printer.local")
        document = b"%PDF-1.7\nexact\x00document"
        image = b"\x89PNG\r\n\x1a\nimage"
        request = FakeRequest(runtime, data=document, admin=False)
        request.transport = types.SimpleNamespace(is_closing=lambda: False)
        hass = request.app["hass"]
        hass.data[backend.DOMAIN]["preparation_lock"] = asyncio.Lock()

        class Headers(dict):
            def getall(self, name, default):
                return [self[name]] if name in self else default

        request.headers = Headers({"Content-Type": "application/pdf",
                                   "Content-Length": str(len(document)),
                                   "X-HA-Samsung-Page": "2"})

        async def chunks(data):
            yield data

        request.content = types.SimpleNamespace(iter_chunked=lambda _: chunks(document))
        calls = []
        reply = {"body": image, "count": "3"}

        class Reply:
            async def __aenter__(self):
                return types.SimpleNamespace(
                    status=200, headers={"Content-Type": "image/png",
                                         "X-HA-Samsung-Page-Count": reply["count"]},
                    content=types.SimpleNamespace(iter_chunked=lambda _: chunks(reply["body"])),
                )

            async def __aexit__(self, *_):
                pass

        def post(url, **kwargs):
            calls.append((url, kwargs))
            return Reply()

        hass.session = types.SimpleNamespace(post=post)
        self.assertEqual((await backend.PreviewView().post(request))[0], 403)
        self.assertEqual(calls, [])
        request.admin = True
        response = await backend.PreviewView().post(request)
        self.assertEqual(response.body, image)
        self.assertEqual(response.headers["X-HA-Samsung-Page-Count"], "3")
        self.assertEqual(calls[0][1]["data"], document)
        self.assertEqual(calls[0][1]["headers"]["X-HA-Samsung-Page"], "2")
        for body, count in ((image, "1"), (image, "101"),
                            (image + b"x" * (7 * 1024 * 1024), "3")):
            reply.update(body=body, count=count)
            self.assertEqual((await backend.PreviewView().post(request))[0], 502)

    async def test_only_admin_can_prepare_and_output_is_exact(self):
        prepare = backend.PrepareView
        runtime = types.SimpleNamespace(host="printer.local")
        document, pdf = b"private input", b"%PDF-1.7\nexact result"
        request = FakeRequest(runtime, data=document, admin=False)
        request.transport = types.SimpleNamespace(is_closing=lambda: False)
        hass = request.app["hass"]
        hass.data[backend.DOMAIN]["preparation_lock"] = asyncio.Lock()
        class Headers(dict):
            def getall(self, name, default):
                return [self[name]] if name in self else default

        docx = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        request.headers = Headers({"Content-Type": docx, "Content-Length": str(len(document))})
        calls = []

        async def chunks(data):
            yield data[:4]
            yield data[4:]

        class Reply:
            async def __aenter__(self):
                return types.SimpleNamespace(
                    status=200, headers={"Content-Type": "application/pdf"},
                    content=types.SimpleNamespace(iter_chunked=lambda _: chunks(pdf)),
                )

            async def __aexit__(self, *_):
                pass

        def post(url, **kwargs):
            calls.append((url, kwargs))
            return Reply()

        hass.session = types.SimpleNamespace(post=post)
        request.content = types.SimpleNamespace(iter_chunked=lambda _: chunks(document))
        denied = await prepare().post(request)
        self.assertEqual(denied[0], 403)
        self.assertEqual(calls, [])
        request.admin = True
        response = await prepare().post(request)
        self.assertEqual(response.body, pdf)
        self.assertEqual(response.headers, {"Cache-Control": "no-store"})
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "http://printer.local:8631/v1/prepare")
        self.assertEqual(calls[0][1]["data"], document)
        self.assertFalse(calls[0][1]["allow_redirects"])
        header = "X-HA-Samsung-Layout"
        request.headers["Content-Type"] = "application/octet-stream"
        original = b"%PDF-1.7\n\xff\x00\nbinary"
        for prefix in (b'["",11,"auto",100,0]\n', b'["",2,"auto",100,0]\r\n',
                       b" " * 513 + b"\n", b"\xff\n", b""):
            document = prefix + original
            request.headers["Content-Length"] = str(len(document))
            self.assertEqual((await prepare().post(request))[0], 400)
        self.assertEqual(len(calls), 1)
        layout = '["",2,"auto",100,0]'
        document = layout.encode() + b"\n" + original
        request.headers["Content-Length"] = str(len(document))
        self.assertEqual((await prepare().post(request)).body, pdf)
        self.assertEqual(calls[1][1]["headers"][header], layout)
        self.assertEqual(calls[1][1]["headers"]["Content-Type"], "application/pdf")
        self.assertEqual(calls[1][1]["data"], original)


class OptionsProxyTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_admin_gets_allowlisted_defaults(self):
        runtime = types.SimpleNamespace(host="printer.local")
        request = FakeRequest(runtime, admin=False)
        request.transport = types.SimpleNamespace(is_closing=lambda: False)
        calls = []
        defaults = {"media_default": "iso_a4_210x297mm", "sides_default": "one-sided"}
        upstream_status = [200]

        async def chunks():
            yield json.dumps(defaults).encode()

        class Reply:
            async def __aenter__(self):
                return types.SimpleNamespace(
                    status=upstream_status[0], headers={"Content-Type": "application/json"},
                    content=types.SimpleNamespace(iter_chunked=lambda _: chunks()),
                )

            async def __aexit__(self, *_):
                pass

        def get(url, **kwargs):
            calls.append((url, kwargs))
            return Reply()

        request.app["hass"].session = types.SimpleNamespace(get=get)
        view = backend.OptionsView()
        self.assertEqual((await view.get(request))[0], 403)
        self.assertEqual(calls, [])
        request.admin = True
        response = await view.get(request)
        self.assertEqual(response, (200, defaults))
        self.assertEqual(response.headers, {"Cache-Control": "no-store"})
        self.assertEqual(calls[0][0], "http://printer.local:8631/v1/options")
        self.assertFalse(calls[0][1]["allow_redirects"])
        defaults["media_default"] = "na_letter_8.5x11in"
        rejected = await view.get(request)
        self.assertEqual(rejected[0], 502)
        defaults["media_default"] = None
        defaults["sides_default"] = None
        self.assertEqual(await view.get(request), (200, defaults))
        upstream_status[0] = 503
        self.assertEqual((await view.get(request))[0], 502)
        upstream_status[0] = 200
        defaults["media_default"] = "iso_a4_210x297mm"
        defaults["device_uri"] = "ipp://redacted.example/printer"
        rejected = await view.get(request)
        self.assertEqual(rejected[0], 502)
        self.assertNotIn("device_uri", rejected[1])


class FakeClient:
    def __init__(self):
        self.submissions = []
        self.state = "queued"
        self.cancel_calls = []
        self.status_error = None

    async def submit(self, document, marker):
        self.submissions.append((document, marker))
        return 42, self.state

    async def status(self, job_id, marker):
        if self.status_error:
            raise self.status_error
        return self.state

    async def cancel(self, job_id):
        self.cancel_calls.append(job_id)
        self.state = "canceled"


class BackendViewsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = FakeClient()
        self.runtime = backend.Runtime(self.client)

    async def test_json_responses_are_not_cacheable(self):
        request = FakeRequest(self.runtime)
        accepted = await backend.PrintView().post(request)
        request.headers[backend.TOKEN_HEADER] = accepted[1]["job_token"]
        responses = [
            accepted,
            await backend.JobView().get(request, "42"),
            await backend.JobView().get(request, "43"),
            await backend.CancelView().post(request, "42"),
            await backend.PrintView().post(FakeRequest(self.runtime, b"invalid")),
        ]
        for response in responses:
            self.assertEqual(response.headers["Cache-Control"], "no-store")

    async def test_extra_and_nested_multipart_are_rejected(self):
        for parts in ([FakePart(b"%PDF-1.4"), FakePart(b"extra")], [object()]):
            request = FakeRequest(self.runtime)

            class Reader:
                async def next(self):
                    return parts.pop(0) if parts else None

            async def multipart():
                return Reader()

            request.multipart = multipart
            response = await backend.PrintView().post(request)
            self.assertEqual(response[0], 400)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(self.client.submissions, [])

    async def test_diagnostic_events_are_redacted_and_not_poll_noise(self):
        request = FakeRequest(self.runtime, b"%PDF-secret-payload")
        with self.assertLogs("test_ha_ipp_package", level="DEBUG") as logs:
            with patch.object(backend.secrets, "token_hex", return_value="s" * 32):
                _, accepted = await backend.PrintView().post(request)
            request.headers[backend.TOKEN_HEADER] = accepted["job_token"]
            await backend.JobView().get(request, "42")
            await backend.JobView().get(request, "42")
            self.client.state = "printing"
            await backend.JobView().get(request, "42")
            self.client.status_error = transport.IppError("secret-exception")
            await backend.JobView().get(request, "42")
            self.client.status_error = None
            await backend.CancelView().post(request, "42")
        output = "\n".join(logs.output)
        for event in ("submission dispatched", "submission accepted", "queued -> printing",
                      "status temporarily unavailable", "Cancellation requested",
                      "readback confirmed: state=canceled"):
            self.assertIn(event, output)
        self.assertEqual(output.count("Job state changed"), 2)
        for secret in ("secret-payload", "secret-exception", "s" * 32, "42", "document.pdf"):
            self.assertNotIn(secret, output)
        self.assertEqual(len(self.client.submissions), 1)
        self.assertEqual(self.client.cancel_calls, [42])

    async def test_submission_and_cancel_uncertainty_logs(self):
        for may_exist, expected in ((True, "submission uncertain"), (False, "definitely rejected")):
            async def fail(document, marker):
                raise transport.SubmissionError("secret-error", job_may_exist=may_exist)

            self.client.submit = fail
            with self.assertLogs("test_ha_ipp_package", level="DEBUG") as logs:
                await backend.PrintView().post(FakeRequest(self.runtime))
            self.assertIn(expected, "\n".join(logs.output))
            self.assertNotIn("secret-error", "\n".join(logs.output))

        self.runtime.remember(42, backend.Job("a" * 32, "queued"))
        request = FakeRequest(self.runtime)
        request.headers[backend.TOKEN_HEADER] = "a" * 32

        async def unconfirmed(job_id):
            self.client.cancel_calls.append(job_id)

        self.client.cancel = unconfirmed
        with self.assertLogs("test_ha_ipp_package", level="DEBUG") as logs:
            await backend.CancelView().post(request, "42")
        self.assertIn("Cancellation uncertain: readback active", "\n".join(logs.output))
        self.assertEqual(self.client.cancel_calls, [42])

    async def test_shared_http_contract(self):
        for job_id in (CONTRACT["minimum_id"], CONTRACT["maximum_id"]):
            for state in CONTRACT["active_states"]:
                with self.subTest(job_id=job_id, state=state):
                    async def submit(document, marker):
                        return job_id, state

                    self.client.submit = submit
                    with patch.object(backend.secrets, "token_hex", return_value=CONTRACT["token"]):
                        status, body = await backend.PrintView().post(FakeRequest(self.runtime))
                    self.assertEqual(status, CONTRACT["submit_status"])
                    self.assertEqual(body, {"job_id": job_id, "state": state, "job_token": CONTRACT["token"]})
        for state in CONTRACT["terminal_states"]:
            self.client.state = state
            request = FakeRequest(self.runtime)
            request.headers[backend.TOKEN_HEADER] = CONTRACT["token"]
            status, body = await backend.JobView().get(request, str(CONTRACT["maximum_id"]))
            self.assertEqual((status, body["state"]), (200, state))
            self.runtime.jobs[CONTRACT["maximum_id"]].state = "queued"

    async def test_upload_boundaries_and_malformed_multipart_release_slot(self):
        limit = 7 * 1024 * 1024
        exact = b"%PDF-" + b"x" * (limit - 5)
        self.assertEqual((await backend.PrintView().post(FakeRequest(self.runtime, exact)))[0], 200)
        self.assertEqual((await backend.PrintView().post(FakeRequest(self.runtime, exact + b"x")))[0], 413)

        for failure in (ValueError("malformed"), TimeoutError()):
            request = FakeRequest(self.runtime)

            async def malformed():
                raise failure

            request.multipart = malformed
            self.assertEqual((await backend.PrintView().post(request))[0], 400)
            self.assertFalse(self.runtime.lock.locked())
        self.assertEqual(len(self.client.submissions), 1)

    async def test_admin_submit_status_cancel(self):
        request = FakeRequest(self.runtime)
        status, accepted = await backend.PrintView().post(request)
        self.assertEqual(status, 200)
        token = accepted["job_token"]
        self.assertEqual(len(token), 32)
        self.assertEqual(accepted["state"], "queued")
        self.assertEqual(self.client.submissions, [(b"%PDF-1.4", f"ha-samsung-{token}")])
        request.headers[backend.TOKEN_HEADER] = token
        self.assertEqual(await backend.JobView().get(request, "42"), (200, accepted))
        self.assertEqual(await backend.CancelView().post(request, "42"), (200, {**accepted, "state": "canceled"}))
        self.assertEqual((await backend.JobView().get(request, "43"))[0], 404)

    async def test_auth_size_validation_and_busy(self):
        self.assertEqual((await backend.PrintView().post(FakeRequest(self.runtime, admin=False)))[0], 403)
        self.assertEqual((await backend.PrintView().post(FakeRequest(self.runtime, b"not a pdf")))[0], 400)
        self.assertEqual((await backend.PrintView().post(FakeRequest(self.runtime, b"x" * (7 * 1024 * 1024 + 1))))[0], 413)
        async with self.runtime.lock:
            self.assertEqual((await backend.PrintView().post(FakeRequest(self.runtime)))[0], 409)
        self.assertEqual(self.client.submissions, [])

    async def test_uncertain_submission_is_not_replayed(self):
        async def fail(document, marker):
            self.client.submissions.append(document)
            raise transport.SubmissionError("unknown", job_may_exist=True)
        self.client.submit = fail
        status, body = await backend.PrintView().post(FakeRequest(self.runtime))
        self.assertEqual(status, 502)
        self.assertTrue(body["job_may_exist"])
        self.assertEqual(len(self.client.submissions), 1)

    async def test_bounded_jobs(self):
        for job_id in range(1, backend.MAX_JOBS + 2):
            self.runtime.remember(job_id, backend.Job("a" * 32, "queued"))
        self.assertEqual(len(self.runtime.jobs), backend.MAX_JOBS)
        self.assertNotIn(1, self.runtime.jobs)

    async def test_registration_uses_frontend_export(self):
        class Http:
            def __init__(self):
                self.views = []
                self.paths = []

            async def async_register_static_paths(self, paths):
                self.paths.extend(paths)

            def register_view(self, view):
                self.views.append(view)

        for version in ("1.2.3", "1.2.4"):
            hass = types.SimpleNamespace(data={}, urls=[], http=Http(), integrations={
                backend.DOMAIN: types.SimpleNamespace(version=version),
            })
            self.assertTrue(await backend.async_setup(hass, {}))
            base = f"/{backend.DOMAIN}/{version}"
            self.assertEqual(hass.urls, [f"{base}/card.js"])
            self.assertEqual([path[0] for path in hass.http.paths],
                             [hass.urls[0], f"{base}/image-pdf.js"])
            self.assertEqual(len(hass.http.views), 6)

    async def test_reused_id_rejects_stale_token_and_unload(self):
        request = FakeRequest(self.runtime)
        _, first = await backend.PrintView().post(request)
        _, second = await backend.PrintView().post(request)
        self.assertNotEqual(first["job_token"], second["job_token"])
        request.headers[backend.TOKEN_HEADER] = first["job_token"]
        self.assertEqual((await backend.CancelView().post(request, "42"))[0], 404)
        self.assertEqual(self.client.cancel_calls, [])
        request.headers[backend.TOKEN_HEADER] = second["job_token"]
        request.app["hass"].data[backend.DOMAIN].pop("runtime")
        self.assertEqual((await backend.JobView().get(request, "42"))[0], 404)
        self.assertEqual((await backend.CancelView().post(request, "42"))[0], 404)
        self.assertEqual(self.client.cancel_calls, [])

    async def test_read_failure_and_history_loss_are_distinct(self):
        request = FakeRequest(self.runtime)
        _, accepted = await backend.PrintView().post(request)
        request.headers[backend.TOKEN_HEADER] = accepted["job_token"]
        self.client.status_error = transport.IppError("temporary")
        self.assertEqual((await backend.JobView().get(request, "42"))[0], 502)
        self.assertEqual(self.runtime.jobs[42].state, "queued")
        self.assertEqual((await backend.CancelView().post(request, "42"))[0], 502)
        self.assertEqual(self.client.cancel_calls, [])
        self.client.status_error = transport.HistoryLost("gone")
        self.assertEqual((await backend.JobView().get(request, "42"))[1]["state"], "unknown")
        self.assertEqual((await backend.CancelView().post(request, "42"))[1]["state"], "unknown")
        self.assertEqual(self.client.cancel_calls, [])

    async def test_late_status_cannot_restore_replaced_binding(self):
        request = FakeRequest(self.runtime)
        _, accepted = await backend.PrintView().post(request)
        request.headers[backend.TOKEN_HEADER] = accepted["job_token"]
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_status(job_id, marker):
            started.set()
            await release.wait()
            return "printing"

        self.client.status = slow_status
        pending = asyncio.create_task(backend.JobView().get(request, "42"))
        await started.wait()
        self.runtime.remember(42, backend.Job("b" * 32, "queued"))
        release.set()
        self.assertEqual((await pending)[0], 404)
        self.assertEqual(self.runtime.jobs[42].state, "queued")

    async def test_terminal_job_is_not_canceled(self):
        request = FakeRequest(self.runtime)
        _, accepted = await backend.PrintView().post(request)
        request.headers[backend.TOKEN_HEADER] = accepted["job_token"]
        self.client.state = "completed"
        self.assertEqual((await backend.CancelView().post(request, "42"))[1]["state"], "completed")
        self.assertEqual(self.client.cancel_calls, [])

    async def test_cancel_requires_confirmed_readback(self):
        request = FakeRequest(self.runtime)
        _, accepted = await backend.PrintView().post(request)
        request.headers[backend.TOKEN_HEADER] = accepted["job_token"]

        async def unconfirmed(job_id):
            self.client.cancel_calls.append(job_id)

        self.client.cancel = unconfirmed
        self.assertEqual((await backend.CancelView().post(request, "42"))[0], 502)
        self.assertEqual(self.runtime.jobs[42].state, "queued")
        self.assertEqual(self.client.cancel_calls, [42])

    async def test_unload_during_submit_is_ambiguous(self):
        request = FakeRequest(self.runtime)
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_submit(document, marker):
            started.set()
            await release.wait()
            return 42, "queued"

        self.client.submit = slow_submit
        pending = asyncio.create_task(backend.PrintView().post(request))
        await started.wait()
        self.assertEqual((await backend.PrintView().post(request))[0], 409)
        request.app["hass"].data[backend.DOMAIN].pop("runtime")
        release.set()
        status, body = await pending
        self.assertEqual(status, 502)
        self.assertTrue(body["job_may_exist"])
        self.assertFalse(self.runtime.lock.locked())

    async def test_unload_during_upload_prevents_dispatch(self):
        request = FakeRequest(self.runtime)
        started = asyncio.Event()
        release = asyncio.Event()

        async def delayed_multipart():
            started.set()
            await release.wait()
            return FakeReader(request.data)

        request.multipart = delayed_multipart
        pending = asyncio.create_task(backend.PrintView().post(request))
        await started.wait()
        request.app["hass"].data[backend.DOMAIN].pop("runtime")
        release.set()
        self.assertEqual((await pending)[0], 503)
        self.assertEqual(self.client.submissions, [])

    async def test_terminal_observation_survives_history_loss(self):
        request = FakeRequest(self.runtime)
        _, accepted = await backend.PrintView().post(request)
        request.headers[backend.TOKEN_HEADER] = accepted["job_token"]
        self.client.state = "completed"
        self.assertEqual((await backend.JobView().get(request, "42"))[1]["state"], "completed")
        self.client.status_error = transport.HistoryLost("gone")
        self.assertEqual((await backend.JobView().get(request, "42"))[1]["state"], "completed")

    async def test_cancel_readback_can_report_completion(self):
        request = FakeRequest(self.runtime)
        _, accepted = await backend.PrintView().post(request)
        request.headers[backend.TOKEN_HEADER] = accepted["job_token"]

        async def completed(job_id):
            self.client.cancel_calls.append(job_id)
            self.client.state = "completed"

        self.client.cancel = completed
        self.assertEqual((await backend.CancelView().post(request, "42"))[1]["state"], "completed")
        self.assertEqual(self.client.cancel_calls, [42])


class FakeResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status = status
        self.content = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def iter_chunked(self, size):
        for offset in range(0, len(self.data), size):
            yield self.data[offset : offset + size]


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def post(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return self.response


def ipp_reply(status=0, job_id=42, state=3, marker="ha-samsung-token"):
    return (
        b"\x02\x00"
        + status.to_bytes(2, "big")
        + b"\x00\x00\x00\x01\x02"
        + ipp_wire._attr(0x21, b"job-id", job_id.to_bytes(4, "big"))
        + ipp_wire._attr(0x23, b"job-state", state.to_bytes(4, "big"))
        + ipp_wire._attr(0x42, b"job-name", marker.encode())
        + b"\x03"
    )


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_job_evidence_must_share_one_group(self):
        header = b"\x02\x00\x00\x00\x00\x00\x00\x01"
        job_id = ipp_wire._attr(0x21, b"job-id", (42).to_bytes(4, "big"))
        name = ipp_wire._attr(0x42, b"job-name", b"ha-samsung-token")
        state = ipp_wire._attr(0x23, b"job-state", (9).to_bytes(4, "big"))
        for groups in (
            b"\x02" + job_id + b"\x02" + name + state,
            b"\x02" + job_id + name + b"\x02" + state,
            b"\x02" + job_id + name + state + b"\x01" + state,
        ):
            session = FakeSession(FakeResponse(header + groups + b"\x03"))
            client = transport.QueueClient(types.SimpleNamespace(session=session), "addon.local.hass.io")
            with self.assertRaises(transport.IppError):
                await client.status(42, "ha-samsung-token")
            with self.assertRaises(transport.SubmissionError) as raised:
                await client.submit(b"%PDF-1.4", "ha-samsung-token")
            self.assertTrue(raised.exception.job_may_exist)

    async def test_localized_job_name_requires_exact_text(self):
        def reply(text):
            raw = b"\x00\x02en" + len(text).to_bytes(2, "big") + text
            return (b"\x02\x00\x00\x00\x00\x00\x00\x01\x02"
                    + ipp_wire._attr(0x21, b"job-id", (42).to_bytes(4, "big"))
                    + ipp_wire._attr(0x23, b"job-state", (9).to_bytes(4, "big"))
                    + ipp_wire._attr(0x36, b"job-name", raw) + b"\x03")

        session = FakeSession(FakeResponse(reply(b"ha-samsung-token")))
        client = transport.QueueClient(types.SimpleNamespace(session=session), "addon.local.hass.io")
        self.assertEqual(await client.status(42, "ha-samsung-token"), "completed")
        self.assertEqual(await client.submit(b"%PDF-1.4", "ha-samsung-token"), (42, "accepted"))
        session.response = FakeResponse(reply(b"different"))
        with self.assertRaises(transport.HistoryLost):
            await client.status(42, "ha-samsung-token")
        with self.assertRaises(transport.SubmissionError):
            await client.submit(b"%PDF-1.4", "ha-samsung-token")

    async def test_history_loss_and_transport_failure_log_categories(self):
        session = FakeSession(FakeResponse(ipp_reply(status=0x406)))
        client = transport.QueueClient(types.SimpleNamespace(session=session), "secret-host")
        with self.assertLogs("test_ha_ipp_package", level="DEBUG") as logs:
            with self.assertRaises(transport.HistoryLost):
                await client.status(42, "secret-marker")
            session.response = FakeResponse(ipp_reply(marker="other-secret-marker"))
            with self.assertRaises(transport.HistoryLost):
                await client.status(42, "secret-marker")
            session.response = FakeResponse(b"secret-response", 503)
            with self.assertRaises(transport.SubmissionError):
                await client.submit(b"%PDF-secret-document", "secret-marker")
        output = "\n".join(logs.output)
        for event in ("history lost: not found", "history lost: marker mismatch",
                      "transport failure: http status"):
            self.assertIn(event, output)
        self.assertNotIn("secret", output)
        self.assertEqual(len(session.requests), 3)

    async def test_single_submission_no_redirect(self):
        session = FakeSession(FakeResponse(ipp_reply()))
        client = transport.QueueClient(types.SimpleNamespace(session=session), "addon.local.hass.io")
        self.assertEqual(await client.submit(b"%PDF-1.4", "ha-samsung-token"), (42, "queued"))
        self.assertEqual(len(session.requests), 1)
        url, request = session.requests[0]
        self.assertEqual(url, "http://addon.local.hass.io:631/printers/Samsung")
        self.assertFalse(request["allow_redirects"])
        self.assertEqual(request["data"][2:4], b"\x00\x02")
        self.assertTrue(request["data"].endswith(b"%PDF-1.4"))

    async def test_ambiguous_and_rejected_submissions(self):
        for response, ambiguous in (
            (FakeResponse(b"", 302), True),
            (FakeResponse(b"not ipp"), True),
            (FakeResponse(ipp_reply(status=0x400)), False),
            (FakeResponse(ipp_reply(status=0x500)), True),
            (FakeResponse(b"x" * (transport.MAX_RESPONSE_BYTES + 1)), True),
        ):
            with self.subTest(ambiguous=ambiguous, size=len(response.data)):
                session = FakeSession(response)
                client = transport.QueueClient(types.SimpleNamespace(session=session), "addon.local.hass.io")
                with self.assertRaises(transport.SubmissionError) as raised:
                    await client.submit(b"%PDF-1.4", "ha-samsung-token")
                self.assertEqual(raised.exception.job_may_exist, ambiguous)
                self.assertEqual(len(session.requests), 1)

    async def test_probe_status_cancel_and_status_mapping(self):
        probe = b"\x02\x00\x00\x00\x00\x00\x00\x01\x04" + ipp_wire._attr(
            0x49, b"document-format-supported", b"application/pdf"
        ) + b"\x03"
        session = FakeSession(FakeResponse(probe))
        hass = types.SimpleNamespace(session=session)
        await transport.verify_queue(hass, "addon.local.hass.io")
        session.response = FakeResponse(ipp_reply(state=5))
        client = transport.QueueClient(hass, "addon.local.hass.io")
        self.assertEqual(await client.status(42, "ha-samsung-token"), "printing")
        await client.cancel(42)
        self.assertEqual([int.from_bytes(call[1]["data"][2:4], "big") for call in session.requests], [11, 9, 8])

    async def test_missing_pdf_and_invalid_probe(self):
        for data in (
            ipp_reply(),
            b"\x02\x00\x00\x00\x00\x00\x00\x01\x04"
            + ipp_wire._attr(0x49, b"document-format-supported", b"image/jpeg")
            + b"\x03",
        ):
            hass = types.SimpleNamespace(session=FakeSession(FakeResponse(data)))
            with self.assertRaises(OSError):
                await transport.verify_queue(hass, "addon.local.hass.io")

    async def test_ambiguous_missing_duplicate_and_wrong_id(self):
        prefix = b"\x02\x00\x00\x00\x00\x00\x00\x01\x02"
        id_attr = ipp_wire._attr(0x21, b"job-id", (42).to_bytes(4, "big"))
        for data in (
            prefix + b"\x03",
            prefix + id_attr + id_attr + b"\x03",
            prefix + ipp_wire._attr(0x42, b"job-id", b"42") + b"\x03",
            ipp_reply()[:-1],
            ipp_reply() + b"x",
            b"\x02\x00\x00\x00\x00\x00\x00\x02\x03",
        ):
            session = FakeSession(FakeResponse(data))
            client = transport.QueueClient(types.SimpleNamespace(session=session), "addon.local.hass.io")
            with self.assertRaises(transport.SubmissionError) as raised:
                await client.submit(b"%PDF-1.4", "ha-samsung-token")
            self.assertTrue(raised.exception.job_may_exist)
            self.assertEqual(len(session.requests), 1)

    async def test_status_requires_matching_id_and_marker(self):
        prefix = b"\x02\x00\x00\x00\x00\x00\x00\x01\x02"
        id_attr = ipp_wire._attr(0x21, b"job-id", (42).to_bytes(4, "big"))
        state_attr = ipp_wire._attr(0x23, b"job-state", (5).to_bytes(4, "big"))
        for data in (
            ipp_reply(job_id=43),
            prefix + id_attr + state_attr + b"\x03",
            prefix + id_attr + id_attr + state_attr + b"\x03",
        ):
            client = transport.QueueClient(
                types.SimpleNamespace(session=FakeSession(FakeResponse(data))), "addon.local.hass.io"
            )
            with self.assertRaises(transport.IppError):
                await client.status(42, "ha-samsung-token")
        client = transport.QueueClient(
            types.SimpleNamespace(session=FakeSession(FakeResponse(ipp_reply(marker="different")))),
            "addon.local.hass.io",
        )
        with self.assertRaises(transport.HistoryLost):
            await client.status(42, "ha-samsung-token")

    async def test_stopped_and_lost_history(self):
        session = FakeSession(FakeResponse(ipp_reply(state=6)))
        client = transport.QueueClient(types.SimpleNamespace(session=session), "addon.local.hass.io")
        self.assertEqual(await client.status(42, "ha-samsung-token"), "stopped")
        session.response = FakeResponse(ipp_reply(status=0x406))
        with self.assertRaises(transport.HistoryLost):
            await client.status(42, "ha-samsung-token")

    async def test_cancel_rejects_contradictory_id(self):
        session = FakeSession(FakeResponse(ipp_reply(job_id=43)))
        client = transport.QueueClient(types.SimpleNamespace(session=session), "addon.local.hass.io")
        with self.assertRaises(transport.IppError):
            await client.cancel(42)
        self.assertEqual(len(session.requests), 1)

    async def test_missing_submit_state_retains_job_id(self):
        data = (
            b"\x02\x00\x00\x00\x00\x00\x00\x01\x02"
            + ipp_wire._attr(0x21, b"job-id", (42).to_bytes(4, "big"))
            + b"\x03"
        )
        client = transport.QueueClient(
            types.SimpleNamespace(session=FakeSession(FakeResponse(data))), "addon.local.hass.io"
        )
        self.assertEqual(await client.submit(b"%PDF-1.4", "ha-samsung-token"), (42, "accepted"))

    async def test_submit_rejects_misplaced_and_wrongly_typed_job_evidence(self):
        header = b"\x02\x00\x00\x00\x00\x00\x00\x01"
        job_id = ipp_wire._attr(0x21, b"job-id", (42).to_bytes(4, "big"))
        for data in (
            header + b"\x01" + job_id + b"\x03",
            header + b"\x02" + job_id + ipp_wire._attr(0x21, b"job-state", b"\x00\x00\x00\x03") + b"\x03",
            header + b"\x02" + job_id + b"\x01" + job_id + b"\x03",
        ):
            session = FakeSession(FakeResponse(data))
            client = transport.QueueClient(types.SimpleNamespace(session=session), "addon.local.hass.io")
            with self.assertRaises(transport.SubmissionError):
                await client.submit(b"%PDF-1.4", "ha-samsung-token")
            self.assertEqual(len(session.requests), 1)
