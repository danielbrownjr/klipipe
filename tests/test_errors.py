import unittest

from klipipe.errors import RpcError


class RpcErrorTests(unittest.TestCase):
    def test_recognizes_only_the_documented_auth_error_shapes(self):
        cases = (
            (401, "Invalid API Key", True),
            (403, "Forbidden", True),
            (-32602, "Unauthorized", True),
            (-32602, "Invalid params", False),
            (400, "Unauthorized", False),
        )
        for code, message, expected in cases:
            with self.subTest(code=code, message=message):
                self.assertEqual(RpcError(code, message).unauthorized, expected)

    def test_distinguishes_pre_dispatch_rejection_from_lost_klipper_link(self):
        cases = (
            (400, "Must home axis first", False),
            (503, "Klippy Host not connected", False),
            (503, "Klippy Disconnected", True),
            (503, "Klippy Write Request Cancelled", True),
            (503, "Klippy Write Request Error", True),
            (500, "Klippy request timed out", True),
        )
        for code, message, expected in cases:
            with self.subTest(code=code, message=message):
                self.assertEqual(RpcError(code, message).execution_unknown, expected)

    def test_internal_and_server_error_code_boundaries(self):
        cases = (
            (499, False),
            (500, True),
            (-32602, False),
            (-32603, True),
            (-32604, False),
            (-31999, False),
            (-32000, True),
            (-32099, True),
            (-32100, False),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                self.assertEqual(RpcError(code, "request error").execution_unknown, expected)
