import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import { sniffPrintImage } from "../custom_components/ha_samsung_ipp_print/static/image-pdf.js";

const source = readFileSync(
  new URL("../custom_components/ha_samsung_ipp_print/static/card.js", import.meta.url),
  "utf8",
);
const contract = JSON.parse(readFileSync(new URL("./ipp/job-contract.json", import.meta.url), "utf8"));
const TOKEN = contract.token;
const OTHER_TOKEN = "fedcba9876543210fedcba9876543210";
const job = (job_id, state, job_token = TOKEN) => ({ job_id, state, job_token });
const DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";

async function makeCard(replies, config = { language: "auto" }) {
  const elements = new Map();
  const calls = [];
  const headers = [];
  const cacheModes = [];
  const bodies = [];
  const uploads = [];
  const revoked = [];
  const timers = new Map();
  let nextTimer = 0;
  let Card;
  runInNewContext(source, {
    HTMLElement: class {
      attachShadow() {
        this.shadowRoot = {
          querySelector(selector) {
            if (!elements.has(selector)) {
              const markup = this.innerHTML;
              const present = selector.startsWith(".")
                ? markup.includes(`class="${selector.slice(1)}"`)
                : selector === '[type="submit"]'
                  ? markup.includes('type="submit"')
                  : markup.includes(`<${selector}`);
              assert.ok(present, `Missing element for ${selector}`);
              elements.set(selector, {
                files: [],
                 addEventListener(name, callback) { this[`on${name}`] = callback; },
                 setAttribute(name, value) { this[name] = value; },
                 removeAttribute(name) { delete this[name]; },
                focus() {},
                get value() { return this._value; },
                set value(value) { this._value = value; if (value === "") this.files = []; },
              });
            }
            return elements.get(selector);
          },
          querySelectorAll(selector) {
            assert.equal(selector, "[data-text]");
            return [...this.innerHTML.matchAll(/data-text="([^"]+)"/g)].map((match) => {
              const key = `[data-text="${match[1]}"]`;
              if (!elements.has(key)) elements.set(key, { dataset: { text: match[1] } });
              return elements.get(key);
            });
          },
        };
      }
    },
    Blob,
    URL: {
      createObjectURL: () => "blob:test-preview",
      revokeObjectURL: (value) => revoked.push(value),
    },
    FormData: class { append(...args) { uploads.push(args); } },
    customElements: {
      get() {},
      define(name, constructor) {
        assert.equal(name, "ha-samsung-ipp-print-card");
        Card = constructor;
      },
    },
    AbortController,
    setTimeout(callback, delay) {
      const id = ++nextTimer;
      timers.set(id, { callback, delay });
      return id;
    },
    clearTimeout(id) { timers.delete(id); },
  });
  const card = new Card();
  card.setConfig(config);
  card.hass = {
    language: "en",
    async fetchWithAuth(path, options) {
      calls.push([path, options?.method ?? "GET"]);
      headers.push(options?.headers);
      cacheModes.push(options?.cache);
      bodies.push(options?.body);
      if (!replies.length) throw new Error("Unexpected request");
      const { status, body, response } = await replies.shift();
      if (response) return response;
      return { status, ok: status < 300, json: async () => body };
    },
  };
  elements.get("input").files = [new File(["%PDF-1.7\ntest"], "test.pdf", { type: "application/pdf" })];
  await card._selectDocument();
  return { card, calls, headers, cacheModes, bodies, uploads, revoked, timers, elements,
    status: () => elements.get(".status-note").textContent };
}

function previewResponse(count = 2) {
  return new Response(Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC", "base64"), {
    headers: { "Content-Type": "image/png", "X-HA-Samsung-Page-Count": String(count) },
  });
}

test("layout must be applied and the exact result is previewed and printed once", async () => {
  const { card, calls, elements, headers, bodies, uploads } = await makeCard([
    { response: new Response("%PDF-1.7\nlayout", { headers: { "Content-Type": "application/pdf" } }) },
    { response: previewResponse(4) },
    { status: 201, body: job(42, "queued") },
  ]);
  const source = card._printDocument();
  elements.get(".ranges").value = "1, 3";
  elements.get(".copies").value = "2";
  elements.get(".orientation").value = "landscape";
  elements.get(".layout").oninput();
  await card._submit();
  assert.equal(calls.length, 0);
  await card._applyLayout();
  assert.equal(headers[0]["Content-Type"], "application/octet-stream");
  assert.equal(headers[0]["X-HA-Samsung-Layout"], undefined);
  assert.equal(await bodies[0].text(), '["1,3",2,"landscape",100,0]\n' + await source.text());
  await card._showPreview(1);
  assert.equal(await bodies[1].text(), "%PDF-1.7\nlayout");
  await card._submit();
  assert.equal(uploads.length, 1);
  assert.equal(uploads[0][1], bodies[1]);
  assert.equal(calls.length, 3);
});

test("two copies use an empty range and an empty HTTP 400 is not a range error", async () => {
  const { card, elements, bodies, status } = await makeCard([
    { response: new Response(null, { status: 400 }) },
    { status: 400, body: { message: "Invalid layout" } },
  ]);
  elements.get(".copies").value = "2";
  elements.get(".layout").oninput();
  await card._applyLayout();
  assert.match(await bodies[0].text(), /^\["",2,"auto",100,0\]\n%PDF-/);
  assert.match(status(), /Could not apply print options.*HTTP 400/);
  await card._applyLayout();
  assert.match(status(), /ascending page ranges/);
});

test("failed layout closes the old preview and never silently prints the source", async () => {
  const { card, elements, uploads, revoked } = await makeCard([
    { response: previewResponse() }, { status: 502 },
  ]);
  const source = card._printDocument();
  await card._showPreview(1);
  elements.get(".ranges").value = "9-1";
  elements.get(".layout").oninput();
  assert.equal(revoked.length, 1);
  await card._applyLayout();
  await card._submit();
  assert.equal(uploads.length, 0);
  elements.get(".reset-layout").onclick();
  assert.equal(card._printDocument(), source);
});

test("paper defaults are read-only and do not change submitted bytes or headers", async () => {
  const { card, calls, headers, uploads, elements } = await makeCard([
    { response: Response.json({ media_default: "iso_a4_210x297mm", sides_default: "one-sided" }) },
    { status: 201, body: job(42, "queued") },
  ]);
  const pdf = card._printDocument();
  await card._readPaperDefaults();
  assert.equal(elements.get(".paper-note").textContent, "Paper format: A4 · One-sided. Read-only; printing uses the queue defaults.");
  assert.deepEqual(calls, [["/api/ha_samsung_ipp_print/options", "GET"]]);
  await card._submit();
  assert.equal(uploads[0][1], pdf);
  assert.equal(headers[1]?.["X-HA-Samsung-Media"], undefined);
});

test("preview navigates one page at a time and prints exactly the previewed PDF only on submit", async () => {
  const { card, calls, bodies, headers, uploads, revoked, elements } = await makeCard([
    { response: previewResponse() }, { response: previewResponse() },
    { status: 201, body: job(42, "queued") },
  ]);
  const pdf = card._printDocument();
  await card._showPreview(1);
  assert.equal(card._previewNext.disabled, true);
  card._previewImage.onload();
  assert.equal(card._previewNext.disabled, false);
  assert.equal(elements.get(".preview-note").textContent, "Page 1 / 2");
  await card._showPreview(2);
  card._previewImage.onload();
  assert.equal(card._previewNext.disabled, true);
  assert.equal(elements.get(".preview-note").textContent, "Page 2 / 2");
  assert.deepEqual(calls, Array(2).fill(["/api/ha_samsung_ipp_print/preview", "POST"]));
  assert.deepEqual(bodies, [pdf, pdf]);
  assert.deepEqual(headers.map((entry) => entry["X-HA-Samsung-Page"]), ["1", "2"]);
  await card._submit();
  assert.equal(uploads[0][1], pdf);
  assert.deepEqual(revoked, ["blob:test-preview", "blob:test-preview"]);
  assert.equal(card._previewPanel.hidden, true);
});

test("preview image failure keeps navigation disabled and can be retried", async () => {
  const { card, calls } = await makeCard([{ response: previewResponse() }, { response: previewResponse() }]);
  await card._showPreview(1);
  card._previewImage.onerror();
  assert.equal(card._previewNext.disabled, true);
  assert.match(card._previewNote.textContent, /unavailable/i);
  assert.equal(card._previewRetry.hidden, false);
  await card._previewRetry.onclick();
  card._previewImage.onload();
  assert.equal(card._previewNext.disabled, false);
  assert.equal(card._previewRetry.hidden, true);
  assert.equal(calls.length, 2);
});

test("closing a pending preview ignores its late response and submits nothing", async () => {
  let resolve;
  const late = new Promise((done) => { resolve = done; });
  const { card, calls } = await makeCard([late]);
  const preview = card._showPreview(1);
  card._closePreview();
  resolve({ response: previewResponse() });
  await preview;
  assert.equal(card._previewUrl, undefined);
  assert.equal(card._previewPanel.hidden, true);
  assert.deepEqual(calls, [["/api/ha_samsung_ipp_print/preview", "POST"]]);
});

test("DOCX preparation only sends a canonical PDF on a separate explicit print", async () => {
  const pdf = "%PDF-1.7\nsample";
  const { card, calls, headers, bodies, uploads } = await makeCard([
    { response: new Response(pdf, { headers: { "Content-Type": "application/pdf" } }) },
    { status: 201, body: job(42, "queued") },
  ]);
  const source = new File(["office input"], "private.docx");
  card._input.files = [source];
  await card._selectDocument();
  assert.deepEqual(calls, [["/api/ha_samsung_ipp_print/prepare", "POST"]]);
  assert.equal(card._print.disabled, false);
  assert.equal(headers[0]["Content-Type"], DOCX);
  assert.equal(bodies[0], source);
  await card._submit();
  assert.deepEqual(calls[1], ["/api/ha_samsung_ipp_print/print", "POST"]);
  const [[name, converted, filename]] = uploads;
  assert.equal(name, "file");
  assert.equal(filename, "document.pdf");
  assert.equal(await converted.text(), pdf);
  assert.notEqual(converted, source);
  assert.equal(card._prepared, undefined);
});

test("a stale DOCX conversion cannot replace a newer PDF selection", async () => {
  let resolve;
  const late = new Promise((done) => { resolve = done; });
  const { card, calls, uploads } = await makeCard([late, { status: 201, body: job(1, "queued") }]);
  card._input.files = [new File(["office"], "late.docx")];
  const preparing = card._selectDocument();
  await new Promise(setImmediate);
  assert.equal(card._print.disabled, true);
  const selected = new File(["%PDF-1.7\nnew"], "new.pdf");
  card._input.files = [selected];
  await card._selectDocument();
  resolve({ response: new Response("%PDF-1.7\nold", { headers: { "Content-Type": "application/pdf" } }) });
  await preparing;
  await card._submit();
  assert.equal(uploads[0][1], selected);
  assert.equal(calls.length, 2);
});

test("unavailable, malformed or oversized conversion cannot print", async () => {
  for (const response of [
    new Response(null, { status: 503 }),
    new Response("Not PDF", { headers: { "Content-Type": "application/pdf" } }),
    new Response(new Uint8Array(7 * 1024 * 1024 + 1), { headers: { "Content-Type": "application/pdf" } }),
  ]) {
    const { card, calls } = await makeCard([{ response }]);
    card._input.files = [new File(["office"], "input.docx")];
    await card._selectDocument();
    assert.equal(card._print.disabled, true);
    await card._submit();
    assert.deepEqual(calls, [["/api/ha_samsung_ipp_print/prepare", "POST"]]);
    assert.equal(card._uncertain, undefined);
  }
});

test("DOCX name follows the file retained for retry or cleared after rejection", async () => {
  for (const status of [502, 413]) {
    const { card } = await makeCard([{ status, body: {} }]);
    const file = Object.assign(new Blob(["docx"], { type: DOCX }), { name: "test.docx" });
    card._input.files = [file];
    await card._selectDocument();
    assert.equal(card._input.files[0], status === 502 ? file : undefined);
    assert.equal(card._fileName.textContent, status === 502 ? file.name : "No file selected");
    assert.equal(card._print.disabled, true);
  }
});

test("busy conversion after closing a preview retains DOCX for explicit retry without printing", async () => {
  let finishPreview;
  const pendingPreview = new Promise((resolve) => { finishPreview = resolve; });
  const { card, calls, status } = await makeCard([
    pendingPreview,
    { status: 409 },
    { response: new Response("%PDF-1.7\nresult", { headers: { "Content-Type": "application/pdf" } }) },
  ]);
  const preview = card._showPreview(1);
  const original = new File(["office"], "repeat.docx");
  card._input.files = [original];
  await card._selectDocument();
  assert.match(status(), /busy/i);
  assert.equal(card._input.files[0], original);
  assert.equal(card._prepareRetry.hidden, false);
  assert.equal(card._print.disabled, true);
  finishPreview({ response: previewResponse() });
  await preview;
  assert.equal(card._previewPanel.hidden, true);
  await card._prepareRetry.onclick();
  assert.equal(card._print.disabled, false);
  assert.equal(card._prepareRetry.hidden, true);
  assert.deepEqual(calls, [
    ["/api/ha_samsung_ipp_print/preview", "POST"],
    ...Array(2).fill(["/api/ha_samsung_ipp_print/prepare", "POST"]),
  ]);
});

test("image bytes stay in the browser and only the prepared PDF is submitted", async () => {
  const { card, calls, uploads } = await makeCard([{ status: 201, body: job(42, "queued") }]);
  const source = new File(["image input"], "private.png", { type: "image/png" });
  const prepared = new Blob(["%PDF-1.4\nbrowser result"], { type: "application/pdf" });
  card._prepareImage = async (file) => {
    assert.equal(file, source);
    return prepared;
  };
  card._input.files = [source];
  await card._selectDocument();
  assert.deepEqual(calls, []);
  await card._submit();
  assert.deepEqual(calls, [["/api/ha_samsung_ipp_print/print", "POST"]]);
  assert.equal(uploads[0][1], prepared);
});

test("document and queue details remain visible while active controls are locked", async () => {
  const { card, elements } = await makeCard([{ status: 201, body: job(42, "queued") }]);
  elements.get("input").files = [new File([new Uint8Array(2048)], "report.pdf")];
  await card._selectDocument();
  assert.equal(elements.get(".file-name").textContent, "report.pdf");
  assert.match(elements.get(".file-meta").textContent, /2 KiB.*7 MiB/);
  await card._submit();
  assert.equal(elements.get(".status-label").textContent, "Queued");
  assert.equal(elements.get(".job-id").textContent, "#42");
  assert.equal(elements.get("details").hidden, false);
  assert.equal(elements.get("input").disabled, true);
  assert.equal(card._print.disabled, true);
  assert.equal(card._cancel.hidden, false);
});

test("late picker or acknowledgement events cannot discard an active job", async () => {
  const { card, calls, elements } = await makeCard([{ status: 201, body: job(42, "queued") }]);
  const input = elements.get("input");
  input.files = [new File([new Uint8Array(2048)], "report.pdf")];
  await card._selectDocument();
  await card._submit();
  input.files = [{ name: "late.pdf", size: 1024 }];
  input.onchange();
  elements.get(".acknowledge").onclick();
  await card._submit();
  assert.deepEqual(calls, [["/api/ha_samsung_ipp_print/print", "POST"]]);
  assert.equal(card._jobId, 42);
  assert.equal(card._jobToken, TOKEN);
  assert.equal(elements.get(".file-name").textContent, "report.pdf");
  assert.equal(card._print.disabled, true);
});

test("ambiguous submission hides old job details and requires acknowledgement", async () => {
  const { card, elements } = await makeCard([
    { status: 201, body: job(42, "completed") },
    contract.ambiguous_error,
  ]);
  await card._submit();
  elements.get("input").files = [new File([new Uint8Array(1024)], "next.pdf")];
  await card._selectDocument();
  await card._submit();
  assert.equal(elements.get("details").hidden, true);
  assert.equal(elements.get(".status-label").textContent, "Outcome unknown");
  assert.equal(elements.get("input").disabled, true);
  elements.get(".acknowledge").onclick();
  assert.equal(elements.get(".status-label").textContent, "No job");
  assert.equal(elements.get("input").disabled, false);
  assert.equal(elements.get(".file-name").textContent, "No file selected");
});

test("reselection clears completed job before a definite rejection", async () => {
  const { card, elements, status } = await makeCard([
    { status: 201, body: job(42, "completed") },
    { status: 413, body: { message: "Too large", job_may_exist: false } },
  ]);
  await card._submit();
  assert.equal(elements.get(".status-label").textContent, "Completed");
  elements.get("input").files = [new File([new Uint8Array(9000000)], "next.pdf")];
  await card._selectDocument();
  assert.equal(elements.get(".status-label").textContent, "No job");
  assert.equal(elements.get("details").hidden, true);
  await card._submit();
  assert.equal(elements.get(".status-label").textContent, "No job");
  assert.equal(status(), "Too large");
  assert.equal(elements.get(".file-name").textContent, "next.pdf");
});

test("acknowledging a known job lost on poll or cancel clears its presentation", async () => {
  for (const action of ["_poll", "_cancelJob"]) {
    const { card, elements } = await makeCard([
      { status: 201, body: job(42, "queued") },
      { status: 404, body: {} },
    ]);
    elements.get("input").files = [new File([new Uint8Array(2048)], "report.pdf")];
    await card._selectDocument();
    await card._submit();
    await card[action]();
    assert.equal(elements.get(".job-id").textContent, "#42");
    elements.get(".acknowledge").onclick();
    assert.equal(elements.get(".status-label").textContent, "No job");
    assert.equal(elements.get(".file-name").textContent, "No file selected");
    assert.equal(elements.get(".file-meta").textContent, "PDF, DOCX, JPEG or PNG · maximum 7 MiB");
    assert.equal(elements.get(".job-id").textContent, "");
    assert.equal(elements.get("details").hidden, true);
  }
});

test("status live region is atomic and unchanged hass updates do not rewrite it", async () => {
  const { card, elements } = await makeCard([]);
  const markup = card.shadowRoot.innerHTML;
  assert.equal((markup.match(/aria-live=/g) || []).length, 1);
  assert.match(markup, /aria-live="polite" aria-atomic="true"/);
  assert.doesNotMatch(markup.split("</header>")[0], /role="status"/);
  const badge = elements.get(".status-label");
  let writes = 0;
  let text = badge.textContent;
  Object.defineProperty(badge, "textContent", {
    get() { return text; },
    set(value) { writes += 1; text = value; },
  });
  card.hass = card._hass;
  assert.equal(writes, 0);
});

test("Polish is the default even for English profiles, including upload errors", async () => {
  const { card, elements, status } = await makeCard([
    { status: 413, body: { message: "PDF exceeds size limit", job_may_exist: false } },
  ], {});
  assert.equal(elements.get('[data-text="Choose file"]').textContent, "Wybierz plik");
  assert.equal(elements.get('[data-text="Print options"]').textContent, "Opcje wydruku");
  await card._submit();
  assert.equal(status(), "Plik PDF przekracza limit rozmiaru.");
  card.setConfig({ language: "en" });
  assert.equal(status(), "PDF exceeds size limit");
});

test("Polish language shows localized card copy and preserves backend rejection", async () => {
  const { card, elements, status } = await makeCard([
    { status: 413, body: { message: "constructor", job_may_exist: false } },
  ]);
  card.hass = { ...card._hass, language: "pl-PL" };
  assert.equal(elements.get('[data-text="Print PDF"]').textContent, "Drukuj PDF");
  assert.equal(elements.get(".status-label").textContent, "Brak zadania");
  assert.equal(elements.get(".file-meta").textContent, "PDF · 0 KiB · maks. 7 MiB");
  await card._submit();
  assert.equal(status(), "constructor");
});

test("cancellation recovery names the localized status button and retains backend detail", async () => {
  const scenarios = [
    { reply: { status: 502, body: { message: "Keep checking the queue." } }, detail: "Keep checking the queue." },
    { reply: new Promise(() => {}), detail: "Nie potwierdzono anulowania.", timeout: true },
  ];
  for (const { reply, detail, timeout } of scenarios) {
    const { card, elements, status, timers } = await makeCard([{ status: 201, body: job(42, "queued") }, reply]);
    card.hass = { ...card._hass, language: "pl" };
    await card._submit();
    const cancel = card._cancelJob();
    if (timeout) [...timers.values()].find(({ delay }) => delay === 45_000).callback();
    await cancel;
    assert.equal(card._recheck.hidden, false);
    const button = elements.get('[data-text="Check status"]').textContent;
    assert.equal(status(), `${detail} Przed ponowną wysyłką wybierz „${button}”.`);
  }
});

test("the current auth warning follows Home Assistant's language", async () => {
  const { card, status } = await makeCard([{ status: 401, body: {} }]);
  await card._submit();
  assert.match(status(), /outcome unknown.*Sign in/i);
  card.hass = { ...card._hass, language: "pl" };
  assert.match(status(), /Wynik nieznany.*Zaloguj się/);
});

test("shared HTTP contract accepts active and terminal envelopes", async () => {
  for (const id of [contract.minimum_id, contract.maximum_id]) {
    for (const state of [...contract.active_states, ...contract.terminal_states]) {
      const { card, status } = await makeCard([
        { status: contract.submit_status, body: job(id, state) },
      ]);
      await card._submit();
      assert.doesNotMatch(status(), /outcome unknown/i);
    }
  }
  const { card, status } = await makeCard([contract.ambiguous_error]);
  await card._submit();
  assert.match(status(), /outcome unknown/i);
});

test("connected acceptance reads immediately without overlapping polls or resubmission", async () => {
  let resolvePoll;
  const pending = new Promise((resolve) => { resolvePoll = resolve; });
  const { card, calls, cacheModes, timers } = await makeCard([
    { status: contract.submit_status, body: job(7, "accepted") },
    pending,
    { status: 200, body: job(7, "completed") },
  ]);
  card.isConnected = true;
  card.connectedCallback();
  await card._submit();
  assert.deepEqual(calls, [
    ["/api/ha_samsung_ipp_print/print", "POST"],
    ["/api/ha_samsung_ipp_print/job/7", "GET"],
  ]);
  await card._submit();
  await card._poll();
  assert.equal(calls.length, 2);
  assert.deepEqual([...timers.values()].map(({ delay }) => delay), [15000]);
  resolvePoll({ status: 200, body: job(7, "printing") });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(timers.size, 1);
  const timer = [...timers.values()][0];
  assert.equal(timer.delay, 2000);
  timer.callback();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(calls.length, 3);
  assert.equal(calls.filter(([, method]) => method === "POST").length, 1);
  assert.deepEqual(cacheModes.slice(1), ["no-store", "no-store"]);
});

test("queue acceptance is distinct from completion", async () => {
  const { card, calls, status } = await makeCard([
    { status: 201, body: job(7, "queued") },
    { status: 200, body: job(7, "completed") },
  ]);
  await card._submit();
  assert.match(status(), /Accepted by the queue/);
  await card._poll();
  assert.match(status(), /job completed/);
  assert.deepEqual(calls, [
    ["/api/ha_samsung_ipp_print/print", "POST"],
    ["/api/ha_samsung_ipp_print/job/7", "GET"],
  ]);
});

test("ambiguous response never retries a submission", async () => {
  const { card, calls, status } = await makeCard([
    { status: 502, body: { message: "Printer lost", job_may_exist: true } },
  ]);
  await card._submit();
  assert.match(status(), /outcome unknown/);
  assert.equal(card._print.disabled, true);
  assert.equal(card._acknowledge.hidden, false);
  assert.deepEqual(calls, [["/api/ha_samsung_ipp_print/print", "POST"]]);
});

test("cancel targets the accepted job instead of submitting another", async () => {
  const { card, calls, headers, status } = await makeCard([
    { status: 201, body: job(3, "printing") },
    { status: 200, body: job(3, "canceled") },
  ]);
  await card._submit();
  await card._cancelJob();
  assert.match(status(), /job was canceled/);
  assert.deepEqual(calls, [
    ["/api/ha_samsung_ipp_print/print", "POST"],
    ["/api/ha_samsung_ipp_print/job/3/cancel", "POST"],
  ]);
  assert.equal(headers[1]["X-HA-Samsung-Job-Token"], TOKEN);
});

test("a late status reply cannot override cancellation", async () => {
  let resolvePoll;
  const pending = new Promise((resolve) => { resolvePoll = resolve; });
  const { card, status } = await makeCard([
    { status: 201, body: job(3, "printing") },
    pending,
    { status: 409, body: { message: "Cancellation not accepted." } },
  ]);
  await card._submit();
  const poll = card._poll();
  await card._cancelJob();
  resolvePoll({ status: 200, body: job(3, "completed") });
  await poll;
  assert.match(status(), /^Cancellation not accepted\. Use Check status/);
});

test("malformed states and auth failures stay locked without hiding guidance", async () => {
  for (const [reply, expected] of [
    [{ status: 200, body: job(3, ["printing"]) }, /outcome unknown/],
    [{ status: 401, body: {} }, /outcome unknown.*Sign in/],
    [{ status: 403, body: {} }, /outcome unknown.*administrator/],
  ]) {
    const { card, calls, status } = await makeCard([reply]);
    await card._submit();
    assert.match(status(), expected);
    assert.equal(card._print.disabled, true);
    await card._submit();
    assert.equal(calls.length, 1);
  }
});

test("uncertain cancellation offers status recovery but never a second cancel", async () => {
  const { card, calls, status } = await makeCard([
    { status: 200, body: job(3, "printing") },
    { status: 502, body: {} },
    { status: 200, body: job(3, "completed") },
  ]);
  await card._submit();
  await card._cancelJob();
  assert.match(status(), /Use Check status/);
  assert.equal(card._recheck.hidden, false);
  await card._cancelJob();
  await card._poll();
  assert.match(status(), /job completed/);
  assert.deepEqual(calls.map(([, method]) => method), ["POST", "POST", "GET"]);
});

test("expired print deadline ignores late acceptance and requires inspection", async () => {
  let resolve;
  const pending = new Promise((done) => { resolve = done; });
  const { card, calls, status, timers } = await makeCard([pending]);
  const submit = card._submit();
  [...timers.values()][0].callback();
  await submit;
  assert.match(status(), /outcome unknown/);
  assert.equal(card._busy, false);
  assert.equal(card._acknowledge.hidden, false);
  resolve({ status: 200, body: job(3, "queued") });
  await new Promise((done) => setImmediate(done));
  assert.match(status(), /outcome unknown/);
  assert.equal(calls.length, 1);
});

test("stalled status reads consume the budget and stalled cancel unlocks recheck", async () => {
  const pending = new Promise(() => {});
  const { card, calls, status, timers } = await makeCard([
    { status: 200, body: job(3, "printing") },
    pending, pending, pending, pending,
    { status: 200, body: job(3, "completed") },
  ]);
  await card._submit();
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const poll = card._poll();
    [...timers.values()][0].callback();
    await poll;
  }
  assert.equal(card._recheck.hidden, false);
  const cancel = card._cancelJob();
  [...timers.values()][0].callback();
  await cancel;
  assert.match(status(), /Cancellation not confirmed.*Check status/);
  assert.equal(card._recheck.disabled, false);
  await card._poll();
  assert.match(status(), /job completed/);
  assert.deepEqual(calls.map(([, method]) => method), ["POST", "GET", "GET", "GET", "POST", "GET"]);
});

test("status failures retain the tracked job and allow a successful recheck", async () => {
  const { card, calls, status } = await makeCard([
    { status: 201, body: job(3, "queued") },
    { status: 503, body: {} },
    { status: 200, body: job(8, "completed") },
    { status: 200, body: job(3, "completed") },
  ]);
  await card._submit();
  await card._poll();
  assert.match(status(), /Do not send/);
  assert.equal(card._print.disabled, true);
  await card._poll();
  assert.match(status(), /Do not send/);
  await card._poll();
  assert.match(status(), /job completed/);
  assert.ok(calls.slice(1).every(([path]) => path.endsWith("/job/3")));
});

test("a reused ID with a different token cannot change the active job", async () => {
  const { card, headers, status } = await makeCard([
    { status: 201, body: job(3, "stopped") },
    { status: 200, body: job(3, "completed", OTHER_TOKEN) },
  ]);
  await card._submit();
  assert.match(status(), /stopped, not finished/);
  await card._poll();
  assert.match(status(), /Do not send/);
  assert.equal(card._print.disabled, true);
  assert.equal(headers[1]["X-HA-Samsung-Job-Token"], TOKEN);
});

const realJpeg = Buffer.from("/9j/4AAQSkZJRgABAQAAAQABAAD/4gHYSUNDX1BST0ZJTEUAAQEAAAHIAAAAAAQwAABtbnRyUkdCIFhZWiAH4AABAAEAAAAAAABhY3NwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQAA9tYAAQAAAADTLQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAlkZXNjAAAA8AAAACRyWFlaAAABFAAAABRnWFlaAAABKAAAABRiWFlaAAABPAAAABR3dHB0AAABUAAAABRyVFJDAAABZAAAAChnVFJDAAABZAAAAChiVFJDAAABZAAAAChjcHJ0AAABjAAAADxtbHVjAAAAAAAAAAEAAAAMZW5VUwAAAAgAAAAcAHMAUgBHAEJYWVogAAAAAAAAb6IAADj1AAADkFhZWiAAAAAAAABimQAAt4UAABjaWFlaIAAAAAAAACSgAAAPhAAAts9YWVogAAAAAAAA9tYAAQAAAADTLXBhcmEAAAAAAAQAAAACZmYAAPKnAAANWQAAE9AAAApbAAAAAAAAAABtbHVjAAAAAAAAAAEAAAAMZW5VUwAAACAAAAAcAEcAbwBvAGcAbABlACAASQBuAGMALgAgADIAMAAxADb/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCACgAFADASIAAhEBAxEB/8QAFwABAQEBAAAAAAAAAAAAAAAAAAIHCf/EABgQAQEAAwAAAAAAAAAAAAAAAAACE1KR/8QAGAEBAQEBAQAAAAAAAAAAAAAAAAMJBAb/xAAaEQEAAgMBAAAAAAAAAAAAAAAAAQMTUpEU/9oADAMBAAIRAxEAPwDnuA1TeHAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABWK9K4Yr0rjn9FO8dhXDZrPEisV6VwxXpXD0U7x2DDZrPEisV6VwxXpXD0U7x2DDZrPEisV6VwxXpXD0U7x2DDZrPEisV6VwxXpXD0U7x2DDZrPG9gMSM9289lsBhq1jkABnu3nsmGrWOQAGe7eeyYatY5AAZ7t57Jhq1jkABnu3nsmGrWOQAILAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAP/Z", "base64");

test("image signatures override misleading PDF and DOCX names and MIME types", async () => {
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/aX8AAAAASUVORK5CYII=", "base64");
  for (const bytes of [png, realJpeg]) {
    for (const [name, type] of [["photo.pdf", "application/pdf"], ["photo.docx", DOCX]]) {
      const { card, calls, uploads } = await makeCard([{ status: 201, body: job(42, "queued") }]);
      const file = new File([bytes], name, { type });
      const pdf = new Blob(["%PDF-1.4"], { type: "application/pdf" });
      card._prepareImage = async (input) => { assert.equal(input, file); return pdf; };
      card._input.files = [file];
      const preparing = card._selectDocument();
      await card._submit();
      await preparing;
      assert.deepEqual(calls, []);
      await card._submit();
      assert.equal(uploads[0][1], pdf);
      assert.deepEqual(calls, [["/api/ha_samsung_ipp_print/print", "POST"]]);
    }
  }
});

test("a JPEG with a truncated nonempty scan cannot be printed", async () => {
  const sos = realJpeg.findIndex((byte, i) => byte === 255 && realJpeg[i + 1] === 218);
  const end = sos + 2 + (realJpeg[sos + 2] << 8) + realJpeg[sos + 3];
  for (const retained of [1, 10, 59]) {
    const { card, calls } = await makeCard([]);
    card._prepareImage = async (file) => {
      sniffPrintImage(new Uint8Array(await file.arrayBuffer()), 7 * 1024 * 1024);
      return new Blob(["%PDF-1.4"], { type: "application/pdf" });
    };
    const input = Buffer.concat([realJpeg.subarray(0, end + retained), Buffer.from([255, 217])]);
    card._input.files = [new File([input], "truncated.jpg", { type: "image/jpeg" })];
    await card._selectDocument();
    assert.equal(card._print.disabled, true);
    await card._submit();
    assert.deepEqual(calls, []);
  }
});
