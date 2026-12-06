import unittest

from klipipe.errors import ClientError, RpcError
from klipipe.protocol import console_text, decode_message, response_id, response_result


class ProtocolTests(unittest.TestCase):
    def test_unrelated_status_notification_accepts_nonfinite_values(self):
        message = decode_message(
            '{"jsonrpc":"2.0","method":"notify_status_update",'
            '"params":[{"samples":[NaN,Infinity,-Infinity]},0]}'
        )
        self.assertIsNone(response_id(message))
        self.assertIsNone(console_text(message))

    def test_peer_request_with_same_id_cannot_match_or_emit_console(self):
        message = decode_message(
            '{"jsonrpc":"2.0","id":1,"method":"notify_gcode_response","params":["peer request"]}'
        )
        self.assertIsNone(response_id(message))
        self.assertIsNone(console_text(message))
        reply = decode_message('{"jsonrpc":"2.0","id":1,"result":"ok"}')
        self.assertEqual(response_id(reply), 1)
        self.assertEqual(response_result(reply), "ok")

    def test_null_id_error_and_string_id_are_not_correlated(self):
        frames = (
            '{"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}',
            '{"jsonrpc":"2.0","id":"1","result":"ok"}',
        )
        for frame in frames:
            with self.subTest(frame=frame):
                self.assertIsNone(response_id(decode_message(frame)))

    def test_rejects_invalid_response_ids(self):
        frames = (
            '{"jsonrpc":"2.0","result":"ok"}',
            '{"jsonrpc":"2.0","id":null,"result":"ok"}',
            '{"jsonrpc":"2.0","id":true,"result":"ok"}',
            '{"jsonrpc":"2.0","id":1.0,"result":"ok"}',
            '{"jsonrpc":"2.0","id":NaN,"result":"ok"}',
        )
        for frame in frames:
            with self.subTest(frame=frame):
                with self.assertRaisesRegex(ClientError, "invalid JSON-RPC response ID"):
                    response_id(decode_message(frame))

    def test_rejects_ambiguous_method_and_response_members(self):
        frames = (
            '{"jsonrpc":"2.0","id":1,"method":"peer.call","result":"ok"}',
            '{"jsonrpc":"2.0","id":1,"method":1}',
        )
        for frame in frames:
            with self.subTest(frame=frame):
                with self.assertRaisesRegex(ClientError, "invalid JSON-RPC method message"):
                    response_id(decode_message(frame))

    def test_rejects_duplicate_members_before_correlating(self):
        frames = (
            '{"jsonrpc":"2.0","id":1,"id":2,"result":"ok"}',
            '{"jsonrpc":"2.0","id":2,"id":1,"result":"ok"}',
            '{"jsonrpc":"2.0","id":1,"result":"ok","result":"other"}',
            '{"jsonrpc":"2.0","id":1,"error":{"code":400,"code":503,"message":"failed"}}',
        )
        for frame in frames:
            with self.subTest(frame=frame):
                with self.assertRaisesRegex(ClientError, "invalid JSON from Moonraker"):
                    decode_message(frame)

    def test_matching_reply_requires_exactly_one_valid_result_or_error(self):
        fields = (
            {},
            {"result": "ok", "error": {"code": 400, "message": "failed"}},
            {"error": "failed"},
            {"error": {"code": True, "message": "failed"}},
            {"error": {"code": 400.0, "message": "failed"}},
            {"error": {"code": float("inf"), "message": "failed"}},
            {"error": {"code": 400, "message": None}},
        )
        for reply_fields in fields:
            with self.subTest(reply=reply_fields):
                with self.assertRaises(ClientError):
                    response_result({"id": 1, **reply_fields})

    def test_matching_error_preserves_code_and_message(self):
        reply = decode_message(
            '{"jsonrpc":"2.0","id":1,"error":{"code":503,"message":"Klippy Disconnected"}}'
        )
        self.assertEqual(response_id(reply), 1)
        with self.assertRaisesRegex(RpcError, "^Klippy Disconnected$") as error:
            response_result(reply)
        self.assertEqual(error.exception.code, 503)
