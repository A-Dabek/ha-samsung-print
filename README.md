# HA Samsung Print

Print PDFs from Home Assistant to a Samsung printer that supports Apple Raster (`image/urf`) over IPP. The app (add-on) gives the IPP Print card a CUPS queue without exposing a host port or a web interface.

```text
IPP Print card → Home Assistant Core → CUPS queue (Samsung) → IPP printer
                                          PDF → Apple Raster
```

| Requirement | Supported setup |
|---|---|
| Home Assistant | Home Assistant OS on ARM64 (`aarch64`), including Home Assistant Blue |
| Printer | IPP with Apple Raster (`image/urf`), reachable at a private IPv4 address |
| Network | Trusted printer network; plain IPP is not encrypted |

## Install from GitHub

1. Copy the URL of **this public GitHub repository**, not the URL of a file.
2. In Home Assistant, open **Settings → Apps (Add-ons) → Store → ⋮ → Repositories**. Paste the URL and add the repository.
3. Open **HA Samsung Print** and select **Install**. Supervisor builds the image on HAOS. The first install requires access to the base-image registry and Debian snapshot archives.
4. Set `printer_uri` to the **physical printer's IPP URL**, for example `ipp://192.168.1.50/ipp/print`. Replace the IP address and path with the ones your printer uses. Turn on the printer, then start the app.
5. Add a separate IPP Print entry: use the **hostname from the readiness log**, port `631`, path `/printers/Samsung`, and TLS off. Send a one-page PDF from the card and confirm that exactly one page prints.

**Status:** local tests pass. The ARM64 build, live HAOS installation, and physical printing have not been verified. Keep your existing CUPS queue until the new setup passes acceptance testing.

## Local checks

Run `python3 -B -m unittest discover -s tests -v` and `sh -n runtime/ipp-once`. These checks do not start CUPS or send anything to a printer.

Before switching from an existing CUPS queue, test a multi-page PDF and an interrupted print on HAOS. If delivery is uncertain, check the printer before submitting the job again.
