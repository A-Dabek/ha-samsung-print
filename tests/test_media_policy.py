import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


path = Path(__file__).resolve().parents[1] / "runtime/media_policy.py"
spec = importlib.util.spec_from_file_location("media_policy", path)
policy = importlib.util.module_from_spec(spec)
protocol_spec = importlib.util.spec_from_file_location(
    "prepare_protocol", path.parents[1] / "custom_components/ha_samsung_ipp_print/prepare_protocol.py"
)
protocol = importlib.util.module_from_spec(protocol_spec)
protocol_spec.loader.exec_module(protocol)
with patch.dict(sys.modules, {"prepare_protocol": protocol}):
    spec.loader.exec_module(policy)


class MediaPolicyTests(unittest.TestCase):
    def test_only_shared_supported_defaults_are_projected(self):
        snapshot = {
            "media-default": ["iso_a4_210x297mm"],
            "media-supported": ["iso_a4_210x297mm"],
            "sides-default": ["one-sided"],
            "sides-supported": ["one-sided", "two-sided-long-edge"],
        }
        self.assertEqual(policy.defaults(snapshot, snapshot), {
            "media_default": "iso_a4_210x297mm", "sides_default": "one-sided",
            "media": ["iso_a4_210x297mm"],
        })
        other = dict(snapshot, **{"media-supported": [], "sides-default": ["two-sided-long-edge"]})
        self.assertEqual(policy.defaults(snapshot, other), {
            "media_default": None, "sides_default": None,
        })

    def test_capabilities_only_include_shared_allowlisted_values(self):
        queue = {"media-type-supported": ["labels", "stationery", "private"]}
        printer = {"media-type-supported": ["stationery", "private"]}
        result = protocol.validate_options(policy.defaults(queue, printer))
        self.assertEqual(result["media-type"], ["stationery"])
        result["media-type"].append("private")
        with self.assertRaises(ValueError):
            protocol.validate_options(result)

    def test_ambiguous_and_unknown_media_are_unavailable(self):
        for value in (["iso_a4_210x297mm"] * 2, ["na_unknown_8.5x11in"], []):
            snapshot = {"media-default": value, "media-supported": value}
            self.assertIsNone(policy.defaults(snapshot, snapshot)["media_default"])
