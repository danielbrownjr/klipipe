import asyncio
import json
import os
import unittest

from .mock_moonraker import moonraker, notify, receive, reject
from .test_terminal import communicate_terminal, plain, terminal


SECRET = "wp3-test-credential"
PEER_TEXT = (
    SECRET + " café 東京 مرحبا \\literal"
    "\x00\x07\x1b[31m\x1b]0;title\x07"
    "\r\n\t\x7f\x85\x9b\u202e\u2066\u2028\u2029\ud800"
)
ESCAPED_PEER_TEXT = (
    "[redacted] café 東京 مرحبا " + r"\\literal"
    r"\x00\x07\x1b[31m\x1b]0;title\x07"
    r"\r\n\t\x7f\x85\x9b\u202e\u2066\u2028\u2029\ud800"
)
CONSOLE_TEXT = "// terminal boundary \x1b[33m\r café"


class TerminalDiagnosticTests(unittest.IsolatedAsyncioTestCase):
    async def rejection(
        self, *args, code=400, message=PEER_TEXT, secret=SECRET,
        stdout=asyncio.subprocess.PIPE, stderr="tty", env=None,
    ):
        seen = []

        async def handler(socket):
            request = await receive(socket)
            seen.append(request["method"])
            if request["method"] == "printer.gcode.script":
                await notify(socket, CONSOLE_TEXT)
            await reject(socket, request, code, message)
            async for request in socket:
                seen.append(request)

        async with moonraker(handler) as url:
            async with terminal(
                "--url", url, *args, width=40, stdout=stdout, stderr=stderr,
                env={"MOONRAKER_API_KEY": secret, "PYTHONIOENCODING": "utf-8", **(env or {})},
            ) as (process, tty):
                stdout, redirected_stderr, capture = await communicate_terminal(process, tty)
        return process.returncode, stdout, redirected_stderr, capture, seen

    async def test_terminal_escapes_untrusted_controls_and_preserves_visible_unicode(self):
        for env in (
            {}, {"NO_COLOR": "1"}, {"TERM": "dumb"}, {"TERM": "klipipe-unavailable-terminfo"},
        ):
            with self.subTest(env=env):
                result = await self.rejection("STATUS", env=env)
                code, stdout, stderr, capture, seen = result
                self.assertEqual((code, stdout, stderr, seen), (
                    5, (CONSOLE_TEXT + "\n").encode(), None, ["printer.gcode.script"],
                ))
                self.assertEqual(
                    plain(capture), f"klip: Moonraker RPC 400: {ESCAPED_PEER_TEXT}\n".encode(),
                )
                self.assertNotIn(SECRET.encode(), capture)

    async def test_redaction_precedes_clipping_and_no_escape_is_torn(self):
        for message, expected in (
            ("x" * 510 + SECRET + "z" * 60_000, "x" * 510 + "[r..."),
            ("\u202e" * 1_000, r"\u202e" * 85 + "..."),
        ):
            with self.subTest(expected_end=expected[-9:]):
                code, _, _, capture, seen = await self.rejection("STATUS", message=message)
                self.assertEqual((code, seen), (5, ["printer.gcode.script"]))
                self.assertEqual(plain(capture), f"klip: Moonraker RPC 400: {expected}\n".encode())

    async def test_unknown_outcome_error_code_is_masked_and_bounded_on_terminal(self):
        secret = "91731"
        code = int(secret + "9" * 99)
        status, _, _, capture, seen = await self.rejection(
            "STATUS", code=code, message="printer detail", secret=secret,
        )
        rendered_code = "[redacted]" + "9" * 22 + "..."
        self.assertEqual((status, seen), (6, ["printer.gcode.script"]))
        self.assertEqual(
            plain(capture),
            f"klip: execution outcome unknown: Moonraker RPC {rendered_code}: printer detail\n".encode(),
        )

    async def test_interactive_authorization_probe_has_the_same_terminal_boundary(self):
        code, out, _, capture, seen = await self.rejection("--interactive", code=403)
        self.assertEqual((code, out, seen), (4, b"", ["server.websocket.id"]))
        self.assertEqual(plain(capture), f"klip: Moonraker RPC 403: {ESCAPED_PEER_TEXT}\n".encode())

    async def test_redirected_stderr_preserves_masked_bytes(self):
        expected = f"klip: Moonraker RPC 400: {PEER_TEXT.replace(SECRET, '[redacted]')}\n"
        code, out, err, tty, seen = await self.rejection("STATUS", stderr=asyncio.subprocess.PIPE)
        self.assertEqual((code, out, err, tty, seen), (
            5, (CONSOLE_TEXT + "\n").encode(), expected.encode("utf-8", errors="backslashreplace"),
            b"", ["printer.gcode.script"],
        ))

    async def test_json_mode_escapes_terminal_diagnostic_and_preserves_machine_events(self):
        peer_text = PEER_TEXT.replace(SECRET, "[redacted]")
        events = [
            {"type": "console", "scope": "broadcast", "text": CONSOLE_TEXT},
            {"type": "result", "request_id": 1, "outcome": "failed", "message": peer_text, "rpc_code": 400},
        ]
        expected = "".join(json.dumps(event) + "\n" for event in events).encode()
        code, out, err, tty, seen = await self.rejection("--json", "STATUS")
        self.assertEqual((code, out, err, seen), (5, expected, None, ["printer.gcode.script"]))
        self.assertEqual(
            tty.replace(b"\r\n", b"\n"),
            f"klip: Moonraker RPC 400: {ESCAPED_PEER_TEXT}\n".encode(),
        )

        code, out, err, tty, seen = await self.rejection(
            "--json", "STATUS", stderr=asyncio.subprocess.PIPE,
        )
        self.assertEqual((code, out, tty, seen), (5, expected, b"", ["printer.gcode.script"]))
        self.assertEqual(
            err,
            f"klip: Moonraker RPC 400: {peer_text}\n".encode("utf-8", errors="backslashreplace"),
        )

    async def test_terminal_json_fallback_retains_the_machine_representation(self):
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb", buffering=0) as destination:
            code, out, err, tty, seen = await self.rejection("--json", "STATUS", stdout=destination)

        fallback = json.dumps({
            "type": "result", "request_id": 1, "outcome": "failed",
            "message": PEER_TEXT.replace(SECRET, "[redacted]"), "rpc_code": 400, "output": "incomplete",
        })
        diagnostic = (
            f"klip: Moonraker RPC 400: {ESCAPED_PEER_TEXT}\n"
            f"klip: stdout closed; output may be incomplete\n{fallback}\n"
        ).encode()
        self.assertEqual((code, out, err, seen), (5, None, None, ["printer.gcode.script"]))
        self.assertEqual(tty.replace(b"\r\n", b"\n"), diagnostic)
