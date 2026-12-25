import json
from pathlib import Path
import runpy
import unittest


_COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "ha_samsung_ipp_print"
_CONSTANTS = runpy.run_path(str(_COMPONENT / "const.py"))
_HOST = _CONSTANTS["normalize_host"]


class IntegrationConfigTests(unittest.TestCase):
    def test_domain_matches_component_directory(self):
        manifest = json.loads((_COMPONENT / "manifest.json").read_text())
        self.assertEqual(manifest["domain"], _COMPONENT.name)
        self.assertEqual(manifest["domain"], _CONSTANTS["DOMAIN"])

    def test_normalizes_app_dns_name(self):
        self.assertEqual(
            _HOST("  ABC12345-ha-samsung-print.Local.Hass.IO  "),
            "abc12345-ha-samsung-print.local.hass.io",
        )

    def test_rejects_urls_and_non_app_destinations(self):
        for value in (
            "localhost",
            "192.168.1.50",
            "foo.bar.local.hass.io",
            "foo.local.hass.io:631",
            "foo.local.hass.io/printers/Samsung",
            "ipp://foo.local.hass.io",
            "foo.local.hass.io.evil.example",
            "foo.local.hass.io.",
            "-foo.local.hass.io",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                _HOST(value)
