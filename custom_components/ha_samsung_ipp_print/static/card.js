// Native Lovelace card for the HA Samsung IPP Print integration.
const ROOT = "/api/ha_samsung_ipp_print";
const TAG = "ha-samsung-ipp-print-card";
const ACTIVE = new Set(["accepted", "queued", "printing", "stopped"]);
const JOB_HEADER = "X-HA-Samsung-Job-Token";
const MAX_STATUS_FAILURES = 3;
// Allow for Core's upload/IPP deadlines and frontend overhead.
const REQUEST_TIMEOUT = { print: 185_000, poll: 15_000, cancel: 45_000 };
const MESSAGES = {
  accepted: "Accepted by the queue; checking the job.",
  queued: "Accepted by the queue.",
  printing: "The queue reports that printing is in progress.",
  stopped: "The queue reports that the job is stopped, not finished.",
  completed: "The queue reports that the job completed.",
  canceled: "The queue reports that the job was canceled.",
  aborted: "The queue reports that the job was aborted.",
  unknown: "Print outcome unknown. Check the printer before sending again.",
};

class SamsungIppPrintCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>
        form { display: grid; gap: 12px; padding: 16px; }
        .actions { display: flex; flex-wrap: wrap; gap: 8px; }
        input, button { font: inherit; max-width: 100%; }
        button { padding: 6px 12px; }
      </style>
      <ha-card header="Samsung Print">
        <form>
          <label for="document">PDF document</label>
          <input id="document" type="file" accept="application/pdf,.pdf" required>
          <div class="actions">
            <button type="submit">Print PDF</button>
            <button type="button" class="cancel" hidden>Cancel job</button>
            <button type="button" class="recheck" hidden>Check status</button>
            <button type="button" class="acknowledge" hidden>I checked the printer</button>
          </div>
          <div role="status" aria-live="polite"></div>
        </form>
      </ha-card>`;
    this._input = this.shadowRoot.querySelector("input");
    this._print = this.shadowRoot.querySelector('[type="submit"]');
    this._cancel = this.shadowRoot.querySelector(".cancel");
    this._recheck = this.shadowRoot.querySelector(".recheck");
    this._acknowledge = this.shadowRoot.querySelector(".acknowledge");
    this._status = this.shadowRoot.querySelector("[role=status]");
    this._statusFailures = 0;
    this._pollGeneration = 0;
    this.shadowRoot.querySelector("form").addEventListener("submit", (event) => {
      event.preventDefault();
      void this._submit();
    });
    this._cancel.addEventListener("click", () => void this._cancelJob());
    this._recheck.addEventListener("click", () => {
      this._statusFailures = 0;
      this._refreshControls();
      void this._poll();
    });
    this._acknowledge.addEventListener("click", () => {
      this._uncertain = false;
      this._show("Select a PDF to start a new print.");
      this._refreshControls();
      this._input.focus();
    });
  }

  setConfig() {}

  set hass(hass) {
    this._hass = hass;
    this._refreshControls();
  }

  getCardSize() {
    return 3;
  }

  connectedCallback() {
    this._refreshControls();
    this._schedulePoll();
  }

  disconnectedCallback() {
    this._invalidatePoll();
  }

  _refreshControls() {
    const active = ACTIVE.has(this._state);
    this._print.disabled = !this._hass || !!this._busy || active || !!this._uncertain;
    this._input.disabled = !!this._busy || !!this._uncertain || active;
    this._cancel.hidden = !active || !!this._cancelAttempted;
    this._cancel.disabled = !!this._busy;
    this._recheck.hidden = !active || this._statusFailures < MAX_STATUS_FAILURES;
    this._recheck.disabled = !!this._busy;
    this._acknowledge.hidden = !this._uncertain;
  }

  _show(text) {
    this._status.textContent = text;
  }

  _update(job, expectedId = job.job_id, expectedToken = job.job_token) {
    if (!Number.isSafeInteger(job.job_id) || job.job_id <= 0 || job.job_id > 2147483647 ||
        job.job_id !== expectedId || typeof job.job_token !== "string" ||
        !/^[0-9a-f]{32}$/.test(job.job_token) || job.job_token !== expectedToken ||
        typeof job.state !== "string" || !Object.hasOwn(MESSAGES, job.state)) {
      throw new Error("Unexpected response from the integration");
    }
    this._statusFailures = 0;
    this._jobId = job.job_id;
    this._jobToken = job.job_token;
    this._state = job.state;
    if (job.state === "unknown") {
      this._uncertain = true;
      this._input.value = "";
    }
    this._show(MESSAGES[job.state]);
    this._refreshControls();
  }

  async _request(path, options, timeout, controller = new AbortController()) {
    const { signal } = controller;
    let abort;
    const interrupted = new Promise((_, reject) => {
      abort = () => reject(new Error("Request interrupted"));
      signal.addEventListener("abort", abort, { once: true });
    });
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
      return await Promise.race([
        this._readResponse(path, { ...options, signal }),
        interrupted,
      ]);
    } finally {
      clearTimeout(timer);
      signal.removeEventListener("abort", abort);
    }
  }

  async _readResponse(path, options) {
    const response = await this._hass.fetchWithAuth(`${ROOT}${path}`, options);
    const body = await response.json().catch(() => ({}));
    if (response.ok && response.status < 300) return body;
    const message = response.status === 401 ? "Sign in to Home Assistant again."
      : response.status === 403 ? "An administrator account is required to print."
      : typeof body.message === "string" ? body.message : "The integration rejected the request.";
    const definiteRejection = [400, 401, 403, 409, 413].includes(response.status) &&
      body.job_may_exist === false;
    throw Object.assign(new Error(message), { safe: definiteRejection,
      status: response.status, jobMayExist: !definiteRejection });
  }

  async _submit() {
    const file = this._input.files[0];
    if (!file || this._print.disabled) return;
    this._busy = true;
    this._refreshControls();
    this._show("Sending PDF…");
    const body = new FormData();
    body.append("file", file);
    try {
      this._update(await this._request("/print", {
        method: "POST", body, redirect: "error",
      }, REQUEST_TIMEOUT.print));
      this._cancelAttempted = false;
      this._input.value = "";
    } catch (error) {
      if (!error.safe || error.jobMayExist) {
        this._uncertain = true;
        const authFailure = error.status === 401 || error.status === 403;
        this._show(authFailure ? `${MESSAGES.unknown} ${error.message}` : MESSAGES.unknown);
        this._input.value = "";
      } else {
        this._show(error.message);
      }
    } finally {
      this._busy = false;
      this._refreshControls();
      if (this.isConnected && ACTIVE.has(this._state)) void this._poll();
    }
  }

  async _cancelJob() {
    if (this._busy || this._cancelAttempted || !ACTIVE.has(this._state)) return;
    this._cancelAttempted = true;
    this._busy = true;
    this._refreshControls();
    this._invalidatePoll();
    const jobId = this._jobId;
    const token = this._jobToken;
    try {
      this._update(await this._request(`/job/${jobId}/cancel`, {
        method: "POST",
        redirect: "error",
        headers: { [JOB_HEADER]: token },
      }, REQUEST_TIMEOUT.cancel), jobId, token);
    } catch (error) {
      if (error.status === 404) {
        this._state = "unknown";
        this._uncertain = true;
        this._input.value = "";
        this._show(MESSAGES.unknown);
      } else {
        this._statusFailures = MAX_STATUS_FAILURES;
        const message = error.status ? error.message : "Cancellation not confirmed.";
        this._show(`${message} Use Check status before sending again.`);
      }
    } finally {
      this._busy = false;
      this._refreshControls();
      this._schedulePoll();
    }
  }

  _invalidatePoll() {
    this._pollGeneration += 1;
    this._pollRequest?.abort();
    this._pollRequest = undefined;
    clearTimeout(this._timer);
  }

  _schedulePoll() {
    clearTimeout(this._timer);
    if (!this.isConnected || this._busy || !ACTIVE.has(this._state) ||
        this._statusFailures >= MAX_STATUS_FAILURES || this._pollRequest) return;
    this._timer = setTimeout(() => void this._poll(), 2000);
  }

  async _poll() {
    if (this._pollRequest || this._busy || !ACTIVE.has(this._state)) return;
    const jobId = this._jobId;
    const token = this._jobToken;
    const generation = this._pollGeneration;
    const request = new AbortController();
    this._pollRequest = request;
    try {
      const job = await this._request(`/job/${jobId}`, {
        cache: "no-store",
        headers: { [JOB_HEADER]: token },
      }, REQUEST_TIMEOUT.poll, request);
      if (generation === this._pollGeneration) this._update(job, jobId, token);
    } catch (error) {
      if (generation === this._pollGeneration) {
        if (error.status === 404) {
          this._state = "unknown";
          this._uncertain = true;
          this._input.value = "";
          this._show(MESSAGES.unknown);
        } else if (error.status === 401 || error.status === 403) {
          this._statusFailures = MAX_STATUS_FAILURES;
          this._show(error.message);
        } else {
          this._statusFailures += 1;
          this._show("Could not check the job status. Do not send the document again.");
        }
        this._refreshControls();
      }
    } finally {
      if (generation === this._pollGeneration) {
        this._pollRequest = undefined;
        this._schedulePoll();
      }
    }
  }
}

if (!customElements.get(TAG)) customElements.define(TAG, SamsungIppPrintCard);
