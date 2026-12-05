import unittest
from unittest.mock import patch

from klipipe.config import auth_headers, endpoint


class ConfigTests(unittest.TestCase):
    def test_default_host_and_ipv6_endpoints(self):
        self.assertEqual(endpoint(None, None, None), "ws://127.0.0.1:7125/websocket")
        self.assertEqual(endpoint("printer.local", None, None), "ws://printer.local:7125/websocket")
        for host in ("::1", "[::1]"):
            self.assertEqual(endpoint(host, 8000, None), "ws://[::1]:8000/websocket")

    def test_auth_configuration_errors_exclude_credentials(self):
        for variables in (
            {"MOONRAKER_API_KEY": "test-key", "MOONRAKER_ACCESS_TOKEN": "test-token"},
            {"MOONRAKER_API_KEY": "test-key\nUnsafe"},
        ):
            with self.subTest(names=list(variables)), patch.dict("os.environ", variables, clear=True):
                with self.assertRaises(ValueError) as error:
                    auth_headers()
                self.assertNotIn("test-key", str(error.exception))
                self.assertNotIn("test-token", str(error.exception))
