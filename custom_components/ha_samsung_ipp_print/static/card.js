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
const POLISH = {
  "PDF printing": "Drukowanie PDF", "Document": "Dokument",
  "No file selected": "Nie wybrano pliku", "One PDF · maximum 7 MiB": "Jeden PDF · maks. 7 MiB",
  "maximum 7 MiB": "maks. 7 MiB", "Print PDF": "Drukuj PDF",
  "Cancel job": "Anuluj zadanie", "Check status": "Sprawdź status",
  "I checked the printer": "Drukarka sprawdzona", "Job details": "Szczegóły zadania",
  "Job number": "Numer zadania", "Status source": "Źródło statusu", "CUPS queue": "Kolejka CUPS",
  "No job": "Brak zadania", "Accepted": "Przyjęto", "Queued": "W kolejce",
  "Printing": "Drukuje", "Stopped": "Wstrzymano", "Completed": "Zakończono",
  "Canceled": "Anulowano", "Aborted": "Przerwano", "Outcome unknown": "Wynik nieznany",
  "Working": "Przetwarzanie", "Status unavailable": "Status niedostępny",
  "Select a PDF to get started.": "Wybierz dokument, aby rozpocząć.",
  "PDF selected. Ready to send.": "Wybrano PDF. Możesz wysłać dokument.",
  "Sending PDF…": "Wysyłanie PDF-u…",
  "Sign in to Home Assistant again.": "Zaloguj się ponownie do Home Assistant.",
  "An administrator account is required to print.": "Do drukowania wymagane jest konto administratora.",
  "The integration rejected the request.": "Integracja odrzuciła żądanie.",
  [MESSAGES.accepted]: "Kolejka przyjęła dokument; sprawdzanie zadania.",
  [MESSAGES.queued]: "Kolejka przyjęła dokument.",
  [MESSAGES.printing]: "Kolejka zgłasza drukowanie.",
  [MESSAGES.stopped]: "Kolejka zgłasza wstrzymanie zadania, nie jego zakończenie.",
  [MESSAGES.completed]: "Kolejka zgłasza zakończenie zadania.",
  [MESSAGES.canceled]: "Kolejka zgłasza anulowanie zadania.",
  [MESSAGES.aborted]: "Kolejka zgłasza przerwanie zadania.",
  [MESSAGES.unknown]: "Wynik nieznany. Sprawdź drukarkę przed ponownym wysłaniem.",
  "Could not check the job status. Do not send the document again.": "Nie udało się sprawdzić statusu zadania. Nie wysyłaj dokumentu ponownie.",
  "Cancellation not confirmed.": "Nie potwierdzono anulowania.",
  "Use Check status before sending again.": "Przed ponowną wysyłką wybierz „Sprawdź status”.",
};

class SamsungIppPrintCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>
        * { box-sizing: border-box; }
        ha-card { overflow: hidden; color: var(--primary-text-color); }
        .hero { padding: 22px 24px; background: var(--secondary-background-color, var(--card-background-color)); }
        .heading { display: flex; align-items: center; gap: 10px; }
        .heading ha-icon { color: var(--secondary-text-color); --mdc-icon-size: 22px; }
        h2 { margin: 0; font-size: 1.4rem; overflow-wrap: anywhere; }
        .eyebrow { margin: 0 0 6px; color: var(--secondary-text-color); font-size: .73rem; font-weight: 700; letter-spacing: .1em; text-transform: uppercase; }
        .status-label { display: inline-flex; align-items: center; gap: 7px; margin: 14px 0 0; padding: 4px 10px; border: 1px solid var(--divider-color); border-radius: 999px; font-size: .78rem; font-weight: 650; }
        .status-label::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
        .status-note { margin: 7px 0 0; color: var(--secondary-text-color); font-size: .85rem; overflow-wrap: anywhere; }
        form { padding: 18px 24px 22px; }
        .file-panel { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; margin-top: 9px; padding: 13px; border: 1px solid var(--divider-color); border-radius: 12px; }
        .file-name { min-width: 0; overflow-wrap: anywhere; }
        .file-meta { color: var(--secondary-text-color); font-size: .78rem; }
        .actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
        input, button { font: inherit; max-width: 100%; }
        input { min-width: 0; color: var(--secondary-text-color); font-size: .85rem; }
        button { min-height: 42px; padding: 6px 13px; border: 1px solid var(--divider-color); border-radius: 9px; background: var(--secondary-background-color); color: var(--primary-text-color); font-size: .85rem; font-weight: 650; cursor: pointer; }
        button[type=submit] { flex: 1 1 140px; background: #086759; color: #fff; border-color: #086759; }
        button:disabled { opacity: .5; cursor: not-allowed; }
        button:focus-visible, input:focus-visible, summary:focus-visible { outline: 2px solid var(--primary-text-color, #202124); outline-offset: 3px; }
        details { margin-top: 14px; border-top: 1px solid var(--divider-color); }
        summary { padding: 12px 0; color: var(--secondary-text-color); cursor: pointer; }
        dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(120px, 100%), 1fr)); gap: 10px; margin: 0; }
        dl > div { padding: 9px 11px; border-radius: 9px; background: var(--secondary-background-color); }
        dt { color: var(--secondary-text-color); font-size: .75rem; }
        dd { margin: 2px 0 0; overflow-wrap: anywhere; }
        [hidden] { display: none !important; }
        @media (max-width: 470px) { .hero, form { padding-left: 16px; padding-right: 16px; } }
      </style>
      <ha-card>
        <header class="hero">
          <p class="eyebrow" data-text="PDF printing">PDF printing</p>
          <div class="heading"><ha-icon icon="mdi:printer" aria-hidden="true"></ha-icon><h2>Samsung Print</h2></div>
          <div aria-live="polite" aria-atomic="true">
            <p class="status-label">No job</p>
            <p class="status-note">Select a PDF to get started.</p>
          </div>
        </header>
        <form>
          <label class="eyebrow" for="document" data-text="Document">Document</label>
          <div class="file-panel">
            <strong class="file-name">No file selected</strong>
            <span class="file-meta">One PDF · maximum 7 MiB</span>
            <input id="document" type="file" accept="application/pdf,.pdf" required>
          </div>
          <div class="actions">
            <button type="submit" data-text="Print PDF">Print PDF</button>
            <button type="button" class="cancel" data-text="Cancel job" hidden>Cancel job</button>
            <button type="button" class="recheck" data-text="Check status" hidden>Check status</button>
            <button type="button" class="acknowledge" data-text="I checked the printer" hidden>I checked the printer</button>
          </div>
          <details hidden>
            <summary data-text="Job details">Job details</summary>
            <dl><div><dt data-text="Job number">Job number</dt><dd class="job-id"></dd></div><div><dt data-text="Status source">Status source</dt><dd data-text="CUPS queue">CUPS queue</dd></div></dl>
          </details>
        </form>
      </ha-card>`;
    this._input = this.shadowRoot.querySelector("input");
    this._print = this.shadowRoot.querySelector('[type="submit"]');
    this._cancel = this.shadowRoot.querySelector(".cancel");
    this._recheck = this.shadowRoot.querySelector(".recheck");
    this._acknowledge = this.shadowRoot.querySelector(".acknowledge");
    this._status = this.shadowRoot.querySelector(".status-note");
    this._statusLabel = this.shadowRoot.querySelector(".status-label");
    this._fileName = this.shadowRoot.querySelector(".file-name");
    this._fileMeta = this.shadowRoot.querySelector(".file-meta");
    this._details = this.shadowRoot.querySelector("details");
    this._jobNumber = this.shadowRoot.querySelector(".job-id");
    this._statusFailures = 0;
    this._pollGeneration = 0;
    this._statusParts = ["Select a PDF to get started."];
    this._input.addEventListener("change", () => {
      if (this._input.disabled) {
        this._input.value = "";
        return;
      }
      const file = this._input.files[0];
      if (file) {
        this._clearJob();
        this._show("PDF selected. Ready to send.");
        this._refreshControls();
      }
      this._displayFile(file);
    });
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
      if (!this._uncertain || this._busy) return;
      this._uncertain = false;
      this._clearJob();
      this._input.value = "";
      this._displayFile();
      this._show("Select a PDF to get started.");
      this._refreshControls();
      this._input.focus();
    });
  }

  setConfig() {}

  set hass(hass) {
    this._hass = hass;
    const language = hass?.language?.toLowerCase().split("-")[0] === "pl" ? "pl" : "en";
    if (this._language !== language) {
      this._language = language;
      for (const element of this.shadowRoot.querySelectorAll("[data-text]")) {
        this._setText(element, this._translate(element.dataset.text));
      }
      this._displayFile(this._displayedFile);
      this._show(...this._statusParts);
    }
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
    const labels = { accepted: "Accepted", queued: "Queued", printing: "Printing",
      stopped: "Stopped", completed: "Completed", canceled: "Canceled", aborted: "Aborted",
      unknown: "Outcome unknown" };
    const label = this._uncertain ? "Outcome unknown"
      : this._busy ? "Working" : this._statusFailures ? "Status unavailable"
      : labels[this._state] || "No job";
    this._setText(this._statusLabel, this._translate(label));
  }

  _translate(text) {
    return this._language === "pl" && Object.hasOwn(POLISH, text) ? POLISH[text] : text;
  }

  _setText(element, text) {
    if (element.textContent !== text) element.textContent = text;
  }

  _clearJob() {
    this._state = undefined;
    this._jobId = undefined;
    this._jobToken = undefined;
    this._statusFailures = 0;
    this._details.hidden = true;
    this._details.open = false;
    this._jobNumber.textContent = "";
  }

  _displayFile(file) {
    this._displayedFile = file ? { name: file.name, size: file.size } : undefined;
    this._fileName.textContent = file?.name || this._translate("No file selected");
    this._fileMeta.textContent = Number.isFinite(file?.size)
      ? `PDF · ${(file.size / 1024).toLocaleString(this._language, { maximumFractionDigits: 1 })} KiB · ${this._translate("maximum 7 MiB")}`
      : this._translate("One PDF · maximum 7 MiB");
  }

  _show(...parts) {
    this._statusParts = parts;
    this._setText(this._status, parts.map((part) =>
      typeof part === "string" ? this._translate(part) : part.detail).join(" "));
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
    this._jobNumber.textContent = `#${job.job_id}`;
    this._details.hidden = false;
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
    const userMessage = response.status === 401 ? "Sign in to Home Assistant again."
      : response.status === 403 ? "An administrator account is required to print."
      : typeof body.message === "string" ? { detail: body.message } : "The integration rejected the request.";
    const definiteRejection = [400, 401, 403, 409, 413].includes(response.status) &&
      body.job_may_exist === false;
    throw Object.assign(new Error(typeof userMessage === "string" ? userMessage : userMessage.detail), {
      safe: definiteRejection, userMessage,
      status: response.status, jobMayExist: !definiteRejection });
  }

  async _submit() {
    const file = this._input.files[0];
    if (!file || this._print.disabled) return;
    this._displayFile(file);
    this._clearJob();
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
        if (authFailure) this._show(MESSAGES.unknown, error.userMessage ?? error.message);
        else this._show(MESSAGES.unknown);
        this._input.value = "";
      } else {
        this._show(error.userMessage ?? error.message);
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
        const message = error.status ? (error.userMessage ?? error.message) : "Cancellation not confirmed.";
        this._show(message, "Use Check status before sending again.");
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
          this._show(error.userMessage ?? error.message);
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
