import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const source = readFileSync(
  new URL("../custom_components/ha_samsung_ipp_print/static/card.js", import.meta.url),
  "utf8",
);
const contract = JSON.parse(readFileSync(new URL("./ipp/job-contract.json", import.meta.url), "utf8"));
const TOKEN = contract.token;
const OTHER_TOKEN = "fedcba9876543210fedcba9876543210";
const job = (job_id, state, job_token = TOKEN) => ({ job_id, state, job_token });

function makeCard(replies) {
  const elements = new Map();
  const calls = [];
  const headers = [];
  const cacheModes = [];
  const timers = new Map();
  let nextTimer = 0;
  let Card;
  runInNewContext(source, {
    HTMLElement: class {
      attachShadow() {
        this.shadowRoot = {
          querySelector(selector) {
            if (!elements.has(selector)) {
              elements.set(selector, { files: [], addEventListener() {} });
            }
            return elements.get(selector);
          },
        };
      }
    },
    FormData: class { append() {} },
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
  card.hass = {
    async fetchWithAuth(path, options) {
      calls.push([path, options?.method ?? "GET"]);
      headers.push(options?.headers);
      cacheModes.push(options?.cache);
      if (!replies.length) throw new Error("Unexpected request");
      const { status, body } = await replies.shift();
      return { status, ok: status < 300, json: async () => body };
    },
  };
  elements.get("input").files = [{}];
  return { card, calls, headers, cacheModes, timers, status: () => elements.get("[role=status]").textContent };
}

test("shared HTTP contract accepts active and terminal envelopes", async () => {
  for (const id of [contract.minimum_id, contract.maximum_id]) {
    for (const state of [...contract.active_states, ...contract.terminal_states]) {
      const { card, status } = makeCard([
        { status: contract.submit_status, body: job(id, state) },
      ]);
      await card._submit();
      assert.doesNotMatch(status(), /outcome unknown/i);
    }
  }
  const { card, status } = makeCard([contract.ambiguous_error]);
  await card._submit();
  assert.match(status(), /outcome unknown/i);
});

test("connected acceptance reads immediately without overlapping polls or resubmission", async () => {
  let resolvePoll;
  const pending = new Promise((resolve) => { resolvePoll = resolve; });
  const { card, calls, cacheModes, timers } = makeCard([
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
  const { card, calls, status } = makeCard([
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
  const { card, calls, status } = makeCard([
    { status: 502, body: { message: "Printer lost", job_may_exist: true } },
  ]);
  await card._submit();
  assert.match(status(), /outcome unknown/);
  assert.equal(card._print.disabled, true);
  assert.equal(card._acknowledge.hidden, false);
  assert.deepEqual(calls, [["/api/ha_samsung_ipp_print/print", "POST"]]);
});

test("cancel targets the accepted job instead of submitting another", async () => {
  const { card, calls, headers, status } = makeCard([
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
  const { card, status } = makeCard([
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
    const { card, calls, status } = makeCard([reply]);
    await card._submit();
    assert.match(status(), expected);
    assert.equal(card._print.disabled, true);
    await card._submit();
    assert.equal(calls.length, 1);
  }
});

test("uncertain cancellation offers status recovery but never a second cancel", async () => {
  const { card, calls, status } = makeCard([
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
  const { card, calls, status, timers } = makeCard([pending]);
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
  const { card, calls, status, timers } = makeCard([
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
  const { card, calls, status } = makeCard([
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
  const { card, headers, status } = makeCard([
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
