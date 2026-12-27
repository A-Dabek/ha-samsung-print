// Native Lovelace card for the HA Samsung IPP Print integration.
const ROOT = "/api/ha_samsung_ipp_print";
const TAG = "ha-samsung-ipp-print-card";
const ACTIVE = new Set(["accepted", "queued", "printing", "stopped"]);
const JOB_HEADER = "X-HA-Samsung-Job-Token";
const MAX_STATUS_FAILURES = 3;
const MAX_DOCUMENT_BYTES = 7 * 1024 * 1024;
const PDF_TYPE = "application/pdf";
const DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const JPEG_TYPE = "image/jpeg";
const PNG_TYPE = "image/png";
const PAGE_HEADER = "X-HA-Samsung-Page";
const PAGE_COUNT_HEADER = "X-HA-Samsung-Page-Count";
const MAX_PREVIEW_BYTES = 6 * 1024 * 1024;
const MAX_PREVIEW_PAGES = 100;
const PREVIEW_ERROR = "Preview unavailable. This did not send a print job.";
const FILE_LIMIT_NOTE = "PDF, DOCX, JPEG or PNG · maximum 7 MiB";
const SELECT_FORMAT_NOTE = "Select a PDF, DOCX, JPEG or PNG file.";
const INITIAL_NOTE = "Select a document to get started.";
// Allow for Core's upload/IPP deadlines and frontend overhead.
const REQUEST_TIMEOUT = { prepare: 85_000, preview: 75_000, options: 18_000, print: 185_000, poll: 15_000, cancel: 45_000 };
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
  "Choose file": "Wybierz plik",
  "Unknown job": "Nie znaleziono zadania.",
  "Job status temporarily unavailable": "Status zadania jest chwilowo niedostępny.",
  "Printer is not configured": "Drukarka nie jest skonfigurowana.",
  "Another submission is in progress": "Trwa wysyłanie innego dokumentu.",
  "Expected a PDF file": "Wymagany jest plik PDF.",
  "PDF exceeds size limit": "Plik PDF przekracza limit rozmiaru.",
  "Only one file is allowed": "Możesz wysłać tylko jeden plik.",
  "Invalid or incomplete upload": "Plik jest nieprawidłowy lub nie został przesłany w całości.",
  "Print result is unknown": "Wynik drukowania jest nieznany.",
  "Print request rejected": "Żądanie wydruku zostało odrzucone.",
  "Cancellation not confirmed": "Nie potwierdzono anulowania.",
  "Print options": "Opcje wydruku", "Pages (empty = all)": "Strony (puste = wszystkie)",
  "Shared sizes": "Wspólne formaty", "Paper types": "Rodzaje papieru", "Sources": "Podajniki",
  "Copies (1–10)": "Kopie (1–10)", "Orientation": "Orientacja",
  "Automatic": "Automatyczna", "Portrait A4": "A4 pionowo", "Landscape A4": "A4 poziomo",
  "Scale (% of fit)": "Skala (% dopasowania)", "Margin (mm)": "Margines (mm)",
  "Apply options": "Zastosuj opcje", "Reset options": "Przywróć domyślne",
  "Apply options before printing.": "Zastosuj opcje przed drukiem.",
  "Preparing pages…": "Przygotowywanie stron…", "Pages ready.": "Strony gotowe.",
  "Use ascending page ranges (e.g. 1-3,5) and check the numeric settings.": "Użyj rosnących zakresów stron (np. 1-3,5) i sprawdź ustawienia liczbowe.",
  "Could not apply print options.": "Nie udało się zastosować opcji wydruku.",
  "PDF preparation failed. Check the page count, range and add-on log.": "Błąd przygotowania PDF. Sprawdź liczbę stron, zakres i log dodatku.",
  "Document printing": "Drukowanie dokumentów", "Document": "Dokument",
  "No file selected": "Nie wybrano pliku", [FILE_LIMIT_NOTE]: "PDF, DOCX, JPEG lub PNG · maks. 7 MiB",
  "maximum 7 MiB": "maks. 7 MiB", "Print PDF": "Drukuj PDF",
  "Cancel job": "Anuluj zadanie", "Check status": "Sprawdź status",
  "I checked the printer": "Drukarka sprawdzona", "Job details": "Szczegóły zadania",
  "Job number": "Numer zadania", "Status source": "Źródło statusu", "CUPS queue": "Kolejka CUPS",
  "No job": "Brak zadania", "Accepted": "Przyjęto", "Queued": "W kolejce",
  "Printing": "Drukuje", "Stopped": "Wstrzymano", "Completed": "Zakończono",
  "Canceled": "Anulowano", "Aborted": "Przerwano", "Outcome unknown": "Wynik nieznany",
  "Working": "Przetwarzanie", "Status unavailable": "Status niedostępny",
  [INITIAL_NOTE]: "Wybierz dokument, aby rozpocząć.",
  "PDF selected. Ready to send.": "Wybrano PDF. Możesz wysłać dokument.",
  "Preparing DOCX…": "Przygotowywanie DOCX…",
  "DOCX converted to PDF. Ready to send.": "Przekonwertowano DOCX do PDF-u. Możesz wysłać dokument.",
  "DOCX conversion is unavailable. You can still print a PDF.": "Konwersja DOCX jest niedostępna. Nadal możesz wydrukować PDF.",
  "DOCX could not be converted to PDF.": "Nie udało się przekonwertować DOCX do PDF-u.",
  "Conversion is busy. Wait a moment and retry.": "Konwerter jest zajęty. Odczekaj chwilę i ponów konwersję.",
  "Retry conversion": "Ponów konwersję",
  "The DOCX or resulting PDF exceeds 7 MiB.": "DOCX lub wynikowy PDF przekracza 7 MiB.",
  [SELECT_FORMAT_NOTE]: "Wybierz plik PDF, DOCX, JPEG lub PNG.",
  "Preparing image…": "Przygotowywanie obrazu…",
  "Preview": "Podgląd", "Close preview": "Zamknij podgląd", "Previous page": "Poprzednia strona", "Next page": "Następna strona",
  "Page preview": "Podgląd strony",
  "Check paper defaults": "Sprawdź ustawienia papieru",
  "Reading paper defaults…": "Odczytywanie ustawień papieru…",
  "Paper defaults unavailable. Printing is unchanged.": "Nie udało się odczytać ustawień papieru. Drukowanie działa bez zmian.",
  "Paper format": "Format papieru", "One-sided": "Jednostronnie",
  "No matching defaults reported by the queue and printer.": "Kolejka i drukarka nie zgłosiły zgodnych ustawień domyślnych.",
  "Read-only; printing uses the queue defaults.": "Tylko do odczytu. Drukowanie używa ustawień domyślnych kolejki.",
  "Rendering preview…": "Renderowanie podglądu…",
  [PREVIEW_ERROR]: "Podgląd niedostępny. Nie wysłano zadania druku.",
  "Retry preview": "Ponów podgląd",
  "Image converted to PDF. Ready to send.": "Przekonwertowano obraz do PDF-u. Możesz wysłać dokument.",
  "Image conversion failed. Select a valid JPEG or PNG up to 7 MiB and 16 megapixels.": "Nie udało się przekonwertować obrazu. Wybierz poprawny JPEG lub PNG do 7 MiB i 16 megapikseli.",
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

function documentType(file) {
  if (!file) return undefined;
  if (/\.docx$/i.test(file.name) || file.type === DOCX_TYPE) return DOCX_TYPE;
  if (/\.pdf$/i.test(file.name) || file.type === PDF_TYPE) return PDF_TYPE;
  if (/\.jpe?g$/i.test(file.name) || file.type === JPEG_TYPE) return JPEG_TYPE;
  if (/\.png$/i.test(file.name) || file.type === PNG_TYPE) return PNG_TYPE;
  return undefined;
}

async function readBinary(response, type, maximum) {
  if (response.headers.get("Content-Type")?.split(";")[0].trim() !== type || !response.body) {
    throw new Error("Unexpected binary response");
  }
  const reader = response.body.getReader();
  const chunks = [];
  let total = 0;
  let complete = false;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        complete = true;
        if (!total) throw new Error("Empty binary response");
        return new Blob(chunks, { type });
      }
      total += value.byteLength;
      if (total > maximum) throw new Error("Binary response exceeds limit");
      chunks.push(value);
    }
  } finally {
    if (!complete) void reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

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
        button, .picker { min-height: 42px; padding: 6px 13px; border: 1px solid var(--divider-color); border-radius: 9px; background: var(--secondary-background-color); color: var(--primary-text-color); font-size: .85rem; font-weight: 650; cursor: pointer; }
        .picker { position: relative; display: grid; place-items: center; }
        .picker input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; cursor: inherit; }
        .picker:focus-within { outline: 2px solid currentColor; outline-offset: 3px; }
        .picker:has(:disabled) { opacity: .5; cursor: not-allowed; }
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
        .preview-panel { margin-top: 12px; min-width: 0; }
        .preview-image { display: block; width: auto; max-width: 100%; max-height: 65vh; margin: 8px auto; }
        .preview-note { margin: 0; color: var(--secondary-text-color); }
        .paper-panel { margin-top: 12px; }
        .layout { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(140px,100%),1fr)); gap: 10px; margin: 14px 0; padding: 10px; border: 1px solid var(--divider-color); border-radius: 9px; min-width: 0; }
        .layout label { font-size: .82rem; min-width: 0; }
        .layout input, .layout select { display: block; width: 100%; padding: 8px; margin-top: 4px; background: var(--card-background-color); color: inherit; border: 1px solid var(--divider-color); border-radius: 6px; }
        .paper-note { margin: 6px 0 0; overflow-wrap: anywhere; color: var(--secondary-text-color); font-size: .85rem; }
        @media (max-width: 470px) { .hero, form { padding-left: 16px; padding-right: 16px; } }
      </style>
      <ha-card>
        <header class="hero">
          <p class="eyebrow" data-text="Document printing">Document printing</p>
          <div class="heading"><ha-icon icon="mdi:printer" aria-hidden="true"></ha-icon><h2>Samsung Print</h2></div>
          <div aria-live="polite" aria-atomic="true">
            <p class="status-label">No job</p>
            <p class="status-note">${INITIAL_NOTE}</p>
          </div>
        </header>
        <form>
          <label class="eyebrow" for="document" data-text="Document">Document</label>
          <div class="file-panel">
            <strong class="file-name">No file selected</strong>
            <span class="file-meta">${FILE_LIMIT_NOTE}</span>
            <label class="picker">
              <span data-text="Choose file"></span>
              <input id="document" type="file" accept="${PDF_TYPE},.pdf,${DOCX_TYPE},.docx,${JPEG_TYPE},.jpg,.jpeg,${PNG_TYPE},.png" required>
            </label>
          </div>
          <fieldset class="layout">
            <legend data-text="Print options">Print options</legend>
            <label><span data-text="Pages (empty = all)"></span><input class="ranges" placeholder="1-3,5" maxlength="400"></label>
            <label><span data-text="Copies (1–10)"></span><input class="copies" type="number" min="1" max="10" required></label>
            <label><span data-text="Orientation"></span><select class="orientation">
              <option value="auto" data-text="Automatic"></option>
              <option value="portrait" data-text="Portrait A4"></option>
              <option value="landscape" data-text="Landscape A4"></option>
            </select></label>
            <label><span data-text="Scale (% of fit)"></span><input class="scale" type="number" min="10" max="100" required></label>
            <label><span data-text="Margin (mm)"></span><input class="margin" type="number" min="0" max="40" required></label>
            <button type="button" class="apply" data-text="Apply options"></button>
            <button type="button" class="reset-layout" data-text="Reset options"></button>
          </fieldset>
          <div class="actions">
            <button type="submit" data-text="Print PDF">Print PDF</button>
            <button type="button" class="preview-toggle" aria-controls="preview-panel" aria-expanded="false" data-text="Preview">Preview</button>
            <button type="button" class="prepare-retry" data-text="Retry conversion" hidden>Retry conversion</button>
            <button type="button" class="cancel" data-text="Cancel job" hidden>Cancel job</button>
            <button type="button" class="recheck" data-text="Check status" hidden>Check status</button>
            <button type="button" class="acknowledge" data-text="I checked the printer" hidden>I checked the printer</button>
          </div>
          <section id="preview-panel" class="preview-panel" hidden>
            <p class="preview-note" role="status"></p>
            <img class="preview-image" alt="" hidden>
            <div class="actions">
              <button type="button" class="preview-prev" data-text="Previous page" disabled>Previous page</button>
              <button type="button" class="preview-next" data-text="Next page" disabled>Next page</button>
              <button type="button" class="preview-retry" data-text="Retry preview" hidden>Retry preview</button>
            </div>
          </section>
          <section class="paper-panel">
            <button type="button" class="paper-check" data-text="Check paper defaults">Check paper defaults</button>
            <p class="paper-note" role="status" hidden></p>
          </section>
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
    this._previewToggle = this.shadowRoot.querySelector(".preview-toggle");
    this._previewPanel = this.shadowRoot.querySelector(".preview-panel");
    this._previewImage = this.shadowRoot.querySelector(".preview-image");
    this._previewNote = this.shadowRoot.querySelector(".preview-note");
    this._previewPrev = this.shadowRoot.querySelector(".preview-prev");
    this._previewNext = this.shadowRoot.querySelector(".preview-next");
    this._previewRetry = this.shadowRoot.querySelector(".preview-retry");
    this._prepareRetry = this.shadowRoot.querySelector(".prepare-retry");
    this._paperCheck = this.shadowRoot.querySelector(".paper-check");
    this._paperNote = this.shadowRoot.querySelector(".paper-note");
    this._layout = this.shadowRoot.querySelector(".layout");
    this._fields = ["ranges", "copies", "orientation", "scale", "margin"].map(name => this.shadowRoot.querySelector(`.${name}`));
    this._apply = this.shadowRoot.querySelector(".apply");
    this._apply.addEventListener("click", () => void this._applyLayout());
    this._layout.addEventListener("input", () => {
      this._closePreview();
      this._layoutPdf = undefined;
      this._show(this._settings() ? "Apply options before printing." : "Pages ready.");
      this._refreshControls();
    });
    this.shadowRoot.querySelector(".reset-layout").addEventListener("click", () => {
      this._resetLayout();
      this._show("Pages ready.");
      this._refreshControls();
    });
    this._resetLayout();
    this._statusFailures = 0;
    this._pollGeneration = 0;
    this._statusParts = [INITIAL_NOTE];
    this._input.addEventListener("change", () => void this._selectDocument());
    this.shadowRoot.querySelector("form").addEventListener("submit", (event) => {
      event.preventDefault();
      void this._submit();
    });
    this._cancel.addEventListener("click", () => void this._cancelJob());
    this._paperCheck.addEventListener("click", () => void this._readPaperDefaults());
    this._previewToggle.addEventListener("click", () => {
      if (this._previewOpen) {
        this._closePreview();
        this._refreshControls();
      }
      else void this._showPreview(1);
    });
    this._previewPrev.addEventListener("click", () => {
      if (!this._previewPrev.disabled) void this._showPreview(this._previewPage - 1);
    });
    this._previewNext.addEventListener("click", () => {
      if (!this._previewNext.disabled) void this._showPreview(this._previewPage + 1);
    });
    this._previewRetry.addEventListener("click", () =>
      this._previewRetry.hidden ? undefined : this._showPreview(this._previewRequestedPage));
    this._prepareRetry.addEventListener("click", () =>
      this._prepareRetry.hidden ? undefined : this._selectDocument());
    this._recheck.addEventListener("click", () => {
      this._statusFailures = 0;
      this._refreshControls();
      void this._poll();
    });
    this._acknowledge.addEventListener("click", () => {
      if (!this._uncertain || this._busy) return;
      this._uncertain = false;
      this._clearJob();
      this._releaseDocument();
      this._displayFile();
      this._show(INITIAL_NOTE);
      this._refreshControls();
      this._input.focus();
    });
  }

  setConfig({ language = "pl" } = {}) {
    this._configuredLanguage = language;
    this._refreshLanguage();
  }

  set hass(hass) {
    this._hass = hass;
    this._refreshLanguage();
  }

  _refreshLanguage() {
    const preference = this._configuredLanguage === "auto"
      ? this._hass?.locale?.language ?? this._hass?.language
      : this._configuredLanguage;
    const language = /^en(?:-|$)/i.test(preference) ? "en" : "pl";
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
    return 8;
  }

  connectedCallback() {
    this._refreshControls();
    this._schedulePoll();
  }

  disconnectedCallback() {
    this._invalidatePoll();
    this._cancelPaperRead();
    const unsent = this._input.files[0] && !this._busy;
    this._releaseDocument();
    if (unsent) {
      this._displayFile();
      if (!this._uncertain && !ACTIVE.has(this._state)) this._show(INITIAL_NOTE);
    }
  }

  _refreshControls() {
    const active = ACTIVE.has(this._state);
    this._print.disabled = !this._hass || !!this._busy || active || !!this._uncertain || !this._printDocument();
    this._previewToggle.disabled = this._print.disabled;
    this._refreshPreview();
    this._paperCheck.disabled = !this._hass || !!this._paperRequest || !!this._prepareRequest || !!this._previewRequest;
    this._refreshPaperNote();
    this._input.disabled = !!this._busy || !!this._uncertain || active;
    this._layout.disabled = this._input.disabled || !this._basePdf() || !!this._prepareRequest;
    this._apply.disabled = this._layout.disabled || !this._settings() || !!this._printDocument();
    this._prepareRetry.hidden = this._input.disabled || !this._retrySource || this._retrySource !== this._input.files[0];
    this._cancel.hidden = !active || !!this._cancelAttempted;
    this._cancel.disabled = !!this._busy;
    this._recheck.hidden = !active || this._statusFailures < MAX_STATUS_FAILURES;
    this._recheck.disabled = !!this._busy;
    this._acknowledge.hidden = !this._uncertain;
    const labels = { accepted: "Accepted", queued: "Queued", printing: "Printing",
      stopped: "Stopped", completed: "Completed", canceled: "Canceled", aborted: "Aborted",
      unknown: "Outcome unknown" };
    const label = this._uncertain ? "Outcome unknown"
      : this._busy || this._prepareRequest ? "Working" : this._statusFailures ? "Status unavailable"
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
    this._displayedFile = file ? { name: file.name, size: file.size, type: file.type } : undefined;
    this._fileName.textContent = file?.name || this._translate("No file selected");
    const label = { [DOCX_TYPE]: "DOCX", [PDF_TYPE]: "PDF", [JPEG_TYPE]: "JPEG", [PNG_TYPE]: "PNG" }[documentType(file)];
    this._fileMeta.textContent = label && Number.isFinite(file?.size)
      ? `${label} · ${(file.size / 1024).toLocaleString(this._language, { maximumFractionDigits: 1 })} KiB · ${this._translate("maximum 7 MiB")}`
      : this._translate(FILE_LIMIT_NOTE);
  }

  _basePdf() {
    const file = this._input.files[0];
    if (this._prepared?.source === file) return this._prepared?.pdf;
    return this._checkedPdf === file ? file : undefined;
  }

  _resetLayout() {
    this._closePreview();
    this._layoutPdf = undefined;
    this._fields.forEach((field, i) => { field.value = ["", "1", "auto", "100", "0"][i]; });
  }

  _settings() {
    const [range, copies, orientation, scale, margin] = this._fields.map(field => field.value);
    if (!range.trim() && copies === "1" && orientation === "auto" && scale === "100" && margin === "0") return "";
    return JSON.stringify([range.trim().replace(/ *, */g, ","), Number(copies), orientation, Number(scale), margin === "" ? null : Number(margin)]);
  }

  _printDocument() {
    const source = this._basePdf(), settings = this._settings();
    if (!settings) return source;
    if (source && this._layoutPdf?.source === source && this._layoutPdf.settings === settings) return this._layoutPdf.pdf;
  }

  async _applyLayout() {
    if (this._apply.disabled) return;
    const source = this._basePdf(), settings = this._settings();
    const controller = new AbortController();
    this._prepareRequest = controller;
    this._show("Preparing pages…");
    this._refreshControls();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT.prepare);
    try {
      const body = new Blob([settings, "\n", source], { type: "application/octet-stream" });
      const response = await this._hass.fetchWithAuth(`${ROOT}/prepare`, {
        method: "POST", body, signal: controller.signal, redirect: "error", cache: "no-store",
        headers: { "Content-Type": body.type },
      });
      if (!response.ok) {
        const invalid = response.status === 400 &&
          (await response.json().catch(() => null))?.message === "Invalid layout";
        const note = invalid ? "Use ascending page ranges (e.g. 1-3,5) and check the numeric settings."
          : response.status === 409 ? "Conversion is busy. Wait a moment and retry."
          : response.status === 413 ? "maximum 7 MiB"
          : response.status === 502 ? "PDF preparation failed. Check the page count, range and add-on log."
          : "Could not apply print options.";
        if (this._prepareRequest === controller) this._show(note, `HTTP ${response.status}`);
        return;
      }
      const pdf = await readBinary(response, PDF_TYPE, MAX_DOCUMENT_BYTES);
      if (!(await pdf.slice(0, 5).text()).startsWith("%PDF-")) throw new Error();
      if (controller.signal.aborted) throw new Error();
      if (this._prepareRequest !== controller || source !== this._basePdf() || settings !== this._settings()) return;
      this._layoutPdf = { source, settings, pdf };
      this._show("Pages ready.");
    } catch {
      if (this._prepareRequest === controller) this._show("Could not apply print options.");
    } finally {
      clearTimeout(timer);
      if (this._prepareRequest === controller) {
        this._prepareRequest = undefined;
        this._refreshControls();
      }
    }
  }

  _discardPreparation() {
    this._resetLayout();
    const pending = this._prepareRequest;
    this._prepareRequest = undefined;
    this._prepared = undefined;
    this._checkedPdf = undefined;
    this._retrySource = undefined;
    pending?.abort();
  }

  _releaseDocument() {
    this._discardPreparation();
    this._input.value = "";
  }

  _refreshPreview() {
    this._previewPanel.hidden = !this._previewOpen;
    this._previewToggle.setAttribute("aria-expanded", String(!!this._previewOpen));
    this._previewRetry.hidden = !this._previewOpen || this._previewMessage !== PREVIEW_ERROR;
    this._setText(this._previewToggle, this._translate(this._previewOpen ? "Close preview" : "Preview"));
    this._previewPrev.disabled = !this._previewReady || this._previewPage <= 1;
    this._previewNext.disabled = !this._previewReady || this._previewPage >= this._previewCount;
    const text = this._previewReady
      ? `${this._language === "pl" ? "Strona" : "Page"} ${this._previewPage} / ${this._previewCount}`
      : this._translate(this._previewMessage || "");
    this._setText(this._previewNote, text);
    this._previewImage.alt = this._previewUrl ? this._translate("Page preview") : "";
  }

  _refreshPaperNote() {
    const output = this._paperDefaults;
    let text = this._translate(this._paperMessage || "");
    if (output) {
      const { media_default: media, sides_default: sides } = output;
      const size = media ? media.split("_")[1].toUpperCase() : "";
      const parts = [size && `${this._translate("Paper format")}: ${size}`, sides && this._translate("One-sided")].filter(Boolean);
      for (const [key, label] of [["media", "Shared sizes"], ["media-type", "Paper types"], ["media-source", "Sources"]]) {
        if (output[key]?.length) parts.push(`${this._translate(label)}: ${output[key].join(", ")}`);
      }
      text = parts.length
        ? `${parts.join(" · ")}. ${this._translate("Read-only; printing uses the queue defaults.")}`
        : this._translate("No matching defaults reported by the queue and printer.");
    }
    this._paperNote.hidden = !text;
    this._setText(this._paperNote, text);
  }

  _cancelPaperRead() {
    const pending = this._paperRequest;
    if (!pending) return;
    this._paperRequest = undefined;
    this._paperMessage = undefined;
    pending.abort();
    this._refreshControls();
  }

  async _readPaperDefaults() {
    if (this._paperCheck.disabled) return;
    const controller = new AbortController();
    this._paperRequest = controller;
    this._paperDefaults = undefined;
    this._paperMessage = "Reading paper defaults…";
    this._refreshControls();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT.options);
    try {
      const response = await this._hass.fetchWithAuth(`${ROOT}/options`, {
        signal: controller.signal, redirect: "error", cache: "no-store",
      });
      if (!response.ok) throw new Error("Paper settings unavailable");
      const result = JSON.parse(await (await readBinary(response, "application/json", 4096)).text());
      const media = result?.media_default, sides = result?.sides_default;
      if (!(media === null || (typeof media === "string" && /^[a-z]+_[a-z0-9.-]+_[a-z0-9.x]+$/.test(media)))
          || !(sides === null || sides === "one-sided")) throw new Error("Unexpected paper settings");
      if (this._paperRequest !== controller) return;
      controller.signal.throwIfAborted();
      this._paperDefaults = result;
      this._paperMessage = undefined;
    } catch {
      if (this._paperRequest === controller) this._paperMessage = "Paper defaults unavailable. Printing is unchanged.";
    } finally {
      clearTimeout(timer);
      if (this._paperRequest === controller) {
        this._paperRequest = undefined;
        this._refreshControls();
      }
    }
  }

  _clearPreviewImage() {
    this._previewImage.onload = null;
    this._previewImage.onerror = null;
    if (this._previewUrl) URL.revokeObjectURL(this._previewUrl);
    this._previewUrl = undefined;
    this._previewReady = false;
    this._previewImage.removeAttribute("src");
    this._previewImage.hidden = true;
  }

  _closePreview() {
    const pending = this._previewRequest;
    this._previewRequest = undefined;
    pending?.abort();
    this._previewOpen = false;
    this._previewMessage = undefined;
    this._clearPreviewImage();
    this._refreshPreview();
  }

  async _showPreview(page) {
    const pdf = this._printDocument();
    if (!pdf || this._print.disabled || !Number.isInteger(page) || page < 1 || page > MAX_PREVIEW_PAGES) return;
    this._cancelPaperRead();
    this._previewRequest?.abort();
    const controller = new AbortController();
    this._previewRequest = controller;
    this._previewOpen = true;
    this._previewRequestedPage = page;
    this._clearPreviewImage();
    this._previewMessage = "Rendering preview…";
    this._refreshControls();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT.preview);
    try {
      const response = await this._hass.fetchWithAuth(`${ROOT}/preview`, {
        method: "POST", body: pdf, signal: controller.signal, redirect: "error", cache: "no-store",
        headers: { "Content-Type": PDF_TYPE, [PAGE_HEADER]: String(page) },
      });
      if (!response.ok) throw new Error("Preview rejected");
      const rawCount = response.headers.get(PAGE_COUNT_HEADER);
      if (!/^[1-9]\d{0,2}$/.test(rawCount) || Number(rawCount) > MAX_PREVIEW_PAGES || Number(rawCount) < page) {
        throw new Error("Invalid page count");
      }
      const png = await readBinary(response, PNG_TYPE, MAX_PREVIEW_BYTES);
      const signature = new Uint8Array(await png.slice(0, 8).arrayBuffer());
      if (signature.length !== 8 || ![137, 80, 78, 71, 13, 10, 26, 10].every((n, i) => signature[i] === n)) {
        throw new Error("Invalid preview image");
      }
      if (this._previewRequest !== controller || this._printDocument() !== pdf) return;
      controller.signal.throwIfAborted();
      const url = URL.createObjectURL(png);
      this._previewImage.onload = () => {
        if (this._previewImage.src !== url || !this._previewOpen || this._printDocument() !== pdf) return;
        this._previewUrl = url;
        this._previewReady = true;
        this._previewImage.hidden = false;
        this._previewCount = Number(rawCount);
        this._previewPage = page;
        this._refreshPreview();
      };
      this._previewImage.onerror = () => {
        if (this._previewImage.src !== url) return;
        this._clearPreviewImage();
        this._previewMessage = PREVIEW_ERROR;
        this._refreshPreview();
      };
      this._previewUrl = url;
      this._previewImage.src = url;
    } catch {
      if (this._previewRequest === controller) this._previewMessage = PREVIEW_ERROR;
    } finally {
      clearTimeout(timer);
      if (this._previewRequest === controller) {
        this._previewRequest = undefined;
        this._refreshControls();
      }
    }
  }

  async _prepareImage(file, signal) {
    const { preparePrintImage } = await import("./image-pdf.js");
    return preparePrintImage(file, { maximum: MAX_DOCUMENT_BYTES, signal });
  }

  async _selectDocument() {
    if (this._input.disabled) {
      this._input.value = "";
      return;
    }
    this._cancelPaperRead();
    this._discardPreparation();
    const file = this._input.files[0];
    this._clearJob();
    this._displayFile(file);
    let type = documentType(file);
    let isImage = type === JPEG_TYPE || type === PNG_TYPE;
    const imageError = "Image conversion failed. Select a valid JPEG or PNG up to 7 MiB and 16 megapixels.";
    if (!file || !type) {
      this._show(!file ? INITIAL_NOTE : SELECT_FORMAT_NOTE);
      this._refreshControls();
      return;
    }
    const controller = new AbortController();
    this._prepareRequest = controller;
    this._refreshControls();
    try {
      const bytes = new Uint8Array(await file.slice(0, 8).arrayBuffer());
      if (this._prepareRequest !== controller || controller.signal.aborted || this._input.files[0] !== file) return;
      if (bytes[0] === 0xff && bytes[1] === 0xd8) type = JPEG_TYPE;
      else if ([137, 80, 78, 71, 13, 10, 26, 10].every((v, i) => bytes[i] === v)) type = PNG_TYPE;
      isImage = type === JPEG_TYPE || type === PNG_TYPE;
    } catch {
      if (this._prepareRequest === controller) {
        this._prepareRequest = undefined;
        this._show(SELECT_FORMAT_NOTE);
        this._refreshControls();
      }
      return;
    }
    if (type === PDF_TYPE) {
      this._prepareRequest = undefined;
      this._checkedPdf = file;
      this._show("PDF selected. Ready to send.");
      this._refreshControls();
      return;
    }
    if (!file.size || file.size > MAX_DOCUMENT_BYTES || (!isImage && !this._hass)) {
      this._prepareRequest = undefined;
      this._show(isImage ? imageError : file.size > MAX_DOCUMENT_BYTES ? "The DOCX or resulting PDF exceeds 7 MiB."
        : !this._hass ? "DOCX conversion is unavailable. You can still print a PDF."
        : "DOCX could not be converted to PDF.");
      this._refreshControls();
      return;
    }
    this._show(isImage ? "Preparing image…" : "Preparing DOCX…");
    this._refreshControls();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT.prepare);
    let note = isImage ? imageError : "DOCX could not be converted to PDF.";
    let retryable = false;
    try {
      if (isImage) {
        const pdf = await this._prepareImage(file, controller.signal);
        if (this._prepareRequest !== controller || controller.signal.aborted || this._input.files[0] !== file) return;
        this._prepared = { source: file, pdf };
        note = "Image converted to PDF. Ready to send.";
        return;
      }
      const response = await this._hass.fetchWithAuth(`${ROOT}/prepare`, {
        method: "POST", body: file, signal: controller.signal, redirect: "error", cache: "no-store",
        headers: { "Content-Type": DOCX_TYPE },
      });
      if (!response.ok) {
        if (response.status === 413) note = "The DOCX or resulting PDF exceeds 7 MiB.";
        retryable = response.status === 409 || response.status === 502;
        if (response.status === 409) note = "Conversion is busy. Wait a moment and retry.";
        if (response.status === 404 || response.status === 503) {
          note = "DOCX conversion is unavailable. You can still print a PDF.";
        }
        return;
      }
      const pdf = await readBinary(response, PDF_TYPE, MAX_DOCUMENT_BYTES);
      if (!(await pdf.slice(0, 1024).text()).includes("%PDF-")) return;
      if (this._prepareRequest !== controller || controller.signal.aborted || this._input.files[0] !== file) return;
      this._prepared = { source: file, pdf };
      note = "DOCX converted to PDF. Ready to send.";
    } catch {
      // Preparation cannot submit a job; fail without touching print uncertainty.
    } finally {
      clearTimeout(timer);
      if (this._prepareRequest === controller) {
        this._prepareRequest = undefined;
        if (!this._prepared) {
          if (retryable && this._input.files[0] === file) this._retrySource = file;
          else {
            this._input.value = "";
            this._displayFile();
          }
        }
        this._show(note);
        this._refreshControls();
      }
    }
  }

  _show(...parts) {
    this._statusParts = parts;
    this._setText(this._status, parts.map((part) =>
      this._translate(part)).join(" "));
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
      : typeof body.message === "string" ? body.message : "The integration rejected the request.";
    const definiteRejection = [400, 401, 403, 409, 413].includes(response.status) &&
      body.job_may_exist === false;
    throw Object.assign(new Error(userMessage), {
      safe: definiteRejection,
      status: response.status, jobMayExist: !definiteRejection });
  }

  async _submit() {
    const file = this._input.files[0];
    const document = this._printDocument();
    if (!file || !document || this._print.disabled) return;
    this._closePreview();
    this._displayFile(file);
    this._clearJob();
    this._busy = true;
    this._refreshControls();
    this._show("Sending PDF…");
    const body = new FormData();
    body.append("file", document, "document.pdf");
    try {
      this._update(await this._request("/print", {
        method: "POST", body, redirect: "error",
      }, REQUEST_TIMEOUT.print));
      this._cancelAttempted = false;
      this._releaseDocument();
    } catch (error) {
      if (!error.safe || error.jobMayExist) {
        this._uncertain = true;
        const authFailure = error.status === 401 || error.status === 403;
        if (authFailure) this._show(MESSAGES.unknown, error.message);
        else this._show(MESSAGES.unknown);
        this._releaseDocument();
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
