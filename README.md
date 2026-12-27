# HA Samsung Print

Print PDFs from Home Assistant to a Samsung printer that supports Apple Raster (`image/urf`) over IPP. The app (add-on) gives the IPP Print card a CUPS queue without exposing a host port or a web interface.

```text
IPP Print card → Home Assistant Core → CUPS queue (Samsung) → IPP printer
                                          PDF → Apple Raster
```

| Requirement | Supported setup |
|---|---|
| Home Assistant | Home Assistant OS on ARM64 (`aarch64`), including Home Assistant Green and Blue |
| Printer | IPP with Apple Raster (`image/urf`), reachable at a private IPv4 address |
| Network | Trusted printer network; plain IPP is not encrypted |

## Install from GitHub

1. Copy the URL of **this public GitHub repository**, not the URL of a file.
2. In Home Assistant, open **Settings → Apps (Add-ons) → Store → ⋮ → Repositories**. Paste the URL and add the repository.
3. Open **HA Samsung Print** and select **Install**. Supervisor builds the image on HAOS. The first install requires access to the base-image registry and Debian snapshot archives.
4. Set `printer_uri` to the **physical printer's IPP URL**, for example `ipp://192.168.1.50/ipp/print`. Replace the IP address and path with the ones your printer uses. Turn on the printer, then start the app.
5. Add a separate IPP Print entry: use the **hostname from the readiness log**, port `631`, path `/printers/Samsung`, and TLS off. Send a one-page PDF from the card and confirm that exactly one page prints.

**Status:** A PDF physically printed through add-on `0.1.3` on Home Assistant Green with the existing IPP Print integration, but its card reported an unknown outcome and later attempts did not always print. Keep your existing CUPS queue until the new setup passes repeatable acceptance tests.

## Local checks

Run `python3 -B -m unittest discover -s tests -v` and `sh -n runtime/ipp-once`. These checks do not start CUPS or send anything to a printer.

Before switching from an existing CUPS queue, test a multi-page PDF and an interrupted print on HAOS. If delivery is uncertain, check the printer before submitting the job again.

The fixed-length transport trial buffers up to 64 MiB of converted Apple
Raster per job in the CUPS temporary directory. It submits one IPP Print-Job
over HTTP/1.1 with Content-Length and Connection: close. It does not force
HTTP/1.0. The previous CUPS backend's intermediate log markers are unavailable
in this trial. Acceptance does not confirm physical output.

## Experimental: HA Samsung IPP Print integration

This repository includes a separate, optional HA integration and dashboard card for this queue. The app above still runs CUPS; the integration runs inside Home Assistant Core. It does not replace `ipp_print` and does not discover printers. Its scope is one Samsung queue, PDF upload, job status and cancellation, for Home Assistant administrators only.

Keep the working add-on installed for PDF printing. In HACS, add `https://github.com/A-Dabek/ha-samsung-print` under **Custom repositories** as an **Integration**, then download **HA Samsung IPP Print**. Without HACS, copy the complete `custom_components/ha_samsung_ipp_print/` directory to Home Assistant's `/config/custom_components/` instead.

Restart Core, then add **HA Samsung IPP Print** under **Settings → Devices & services**. Use the internal hostname from the app's readiness log.

[![Configure HA Samsung IPP Print](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ha_samsung_ipp_print)

The button opens configuration; it does not install the integration. After configuration, add a manual dashboard card with type `custom:ha-samsung-ipp-print-card`. It accepts PDFs up to 7 MiB and tracks jobs temporarily. Test the card against an isolated queue before using a physical printer. For a physical test, send one non-sensitive one-page PDF once and record the paper output separately from the card status. The queue may discard a job before its final state can be read. An unknown outcome is not a failure or a success: check the printer and queue before sending again.

The card defaults to Polish. Set `language: en` in the card configuration for English or `language: auto` to follow the Home Assistant profile (Polish or English).

The IPP code adapted from upstream is attributed in [`LICENSE.ipp-print`](custom_components/ha_samsung_ipp_print/LICENSE.ipp-print). HACS installation uses a custom repository, not a listing in the default catalog. This preview has not been tested on live Home Assistant.

The DOCX feature requires a matching add-on image with the local converter. Select a `.docx`, wait for conversion, then explicitly select **Print PDF**. Input and output are each limited to 7 MiB. Legacy `.doc` and `.docm` are not accepted. Layout can differ from Word when fonts are substituted; PDF printing works without the converter.

At startup, `prepare: isolation=landlock probe=0` or `prepare: isolation=chroot probe=0` indicates that the document worker passed its isolation check. When Landlock is unavailable, the add-on uses a separate filesystem root with an unprivileged user, the same network filter and resource limits. In this mode temporary files use the container's writable layer, outside `/data`; they are removed after the job and stale work is cleared at worker initialization. If neither check succeeds, the preparation listener stays off. The image build tests DOCX conversion, page layout and preview with a synthetic document inside the alternate root.

Baseline single-scan JPEG and non-animated PNG stay in the browser. Progressive JPEG is not accepted. The card fits one image onto a portrait A4 page without cropping, flattens transparency on white, and sends only the resulting PDF when **Print PDF** is selected. Input is limited to 7 MiB, 16 megapixels and 8192 pixels on either side.

**Preview** renders the selected page of exactly the PDF that **Print PDF** would send. It requires the matching add-on and does not create a CUPS job. The preview shows document layout, not the printer's physical margins; previews are limited to documents up to 100 pages and 7 MiB.

**Print options** → **Apply options** prepares a new PDF without printing. Enter ascending page ranges (e.g. `1-3,5`) or leave blank for all pages. Up to 10 collated copies are combined in one job (100 input and output pages maximum, 7 MiB per PDF). Page selection and copies alone preserve page sizes. Changing orientation, scale (10–100% of fit) or margins (0–40 mm) centers the content on A4. Preview before printing. Selecting another file resets the options.

**Check paper defaults** reads the live queue and physical printer separately. It reports shared supported defaults (A4 and one-sided) and recognized common sizes, types and sources. These lists do not establish which combinations work. Physical paper overrides require verification through CUPS, Apple Raster and the device.

Development order: [DOCX → JPEG/PNG → PDF preview → verified paper formats and options](docs/roadmap-drukowania.md) (Polish).

### Diagnose an uncertain job

Before a controlled test, enable debug logging for **HA Samsung IPP Print** from its integration menu. After the test, disable debug logging and look for `custom_components.ha_samsung_ipp_print` in the Home Assistant Core logs. The integration logs submission and status changes, not document data. These logs cover **Core → CUPS**; they cannot confirm **CUPS → printer** or that paper came out. Check the physical printer and the queue before submitting again.

Do not use the card's Cancel button after a queue restart or if you suspect job IDs have been reused. The integration checks the job identity before sending the cancellation, but CUPS does not combine those two steps in one operation.
