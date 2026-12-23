import ipaddress
import unittest

from runtime.uri import validate_printer_uri


class PrinterUriTests(unittest.TestCase):
    def setUp(self):
        self.networks = [ipaddress.IPv4Network("172.30.32.0/23")]

    def test_valid_uri_is_canonicalized(self):
        self.assertEqual(
            validate_printer_uri("ipp://192.168.1.20/ipp/print", self.networks),
            "ipp://192.168.1.20:631/ipp/print",
        )
        self.assertEqual(
            validate_printer_uri("ipp://10.2.3.4:8631/a-b", self.networks),
            "ipp://10.2.3.4:8631/a-b",
        )

    def test_invalid_uris(self):
        for uri in (
            "ipp://172.30.32.1/ipp/print",
            "ipp://172.30.33.4/ipp/print",
            "ipp://8.8.8.8/ipp/print",
            "ipp://127.0.0.1/ipp/print",
            "ipp://192.168.1.1",
            "ipp://192.168.1.1/",
            "ipp://user@192.168.1.1/ipp",
            "ipp://192.168.1.1/ipp?x",
            "ipp://192.168.1.1/ipp#x",
            "ipp://192.168.1.1/a%2fb",
            "ipp://192.168.1.1/a/../b",
            "ipp://192.168.1.1/a//b",
            "ipp://192.168.1.1/printer._ipp._tcp",
            "ipp://192.168.1.1/" + "a" * 512,
            "ipp://192.168.1.1:0/ipp",
            "ipp://192.168.1.1:/ipp",
            "ipps://192.168.1.1/ipp",
            "ipp://192.168.1.1/hello\nworld",
        ):
            with self.subTest(uri=uri), self.assertRaises(ValueError):
                validate_printer_uri(uri, self.networks)


if __name__ == "__main__":
    unittest.main()
