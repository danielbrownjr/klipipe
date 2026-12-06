import unittest

from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close, CloseCode

from klipipe.client import closed_error
from klipipe.errors import RpcError


class CloseErrorTests(unittest.TestCase):
    def test_uses_direction_to_identify_a_local_keepalive_timeout(self):
        keepalive = Close(CloseCode.INTERNAL_ERROR, "keepalive ping timeout")
        peer = Close(CloseCode.INTERNAL_ERROR, "peer text that should never be printed")
        local_errors = (
            ConnectionClosedError(None, keepalive, None),
            ConnectionClosedError(peer, keepalive, False),
        )
        for error in local_errors:
            result = closed_error(error, may_have_sent=True)
            self.assertTrue(result.may_have_sent)
            self.assertEqual(str(result), "client closed the Moonraker WebSocket after a keepalive ping timeout")
        self.assertEqual(
            str(closed_error(ConnectionClosedError(keepalive, keepalive, True))),
            "Moonraker peer closed the WebSocket",
        )

    def test_unframed_transport_loss_does_not_assign_blame(self):
        result = closed_error(ConnectionClosedError(None, None, None))
        self.assertEqual(str(result), "Moonraker WebSocket connection ended without a close frame")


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
                error = RpcError(code, message)
                self.assertEqual(error.unauthorized, expected)
                self.assertEqual(error.rejected_before_dispatch, expected)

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
                error = RpcError(code, message)
                self.assertEqual(error.execution_unknown, expected)
                self.assertEqual(error.rejected_before_dispatch, message == "Klippy Host not connected")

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
