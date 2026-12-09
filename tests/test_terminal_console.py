import asyncio
import json
import unittest

from .mock_moonraker import moonraker, notify, receive, reject, respond
from .test_terminal import communicate_terminal, terminal


SECRET = "synthetic-console-credential"
PEER_TEXT = (
    SECRET + " café 東京 مرحبا \\literal\n"
    "\x00\x07\t\x1b[0m\x1b]example\x07\x1bPexample\x1b\\"
    "\r \x7f\x85\x9b\u202e\u2066\u2028\u2029\ud800"
)
MASKED_TEXT = PEER_TEXT.replace(SECRET, "[redacted]")
SAFE_TEXT = (
    "[redacted] café 東京 مرحبا \\literal\n"
    r"\x00\x07\t\x1b[0m\x1b]example\x07\x1bPexample\x1b" + "\\"
    r"\r \x7f\x85\x9b\u202e\u2066\u2028\u2029\ud800"
)
NEXT_LINE = "separate broadcast\n"
DIAGNOSTIC = "unique error\r\nsecond error line\x1b[0m"
REDACTION_NOTICE = b"klip: console text matched the configured credential and was redacted\n"


class TerminalConsoleTests(unittest.IsolatedAsyncioTestCase):
    async def emit(self, *args, stdout="tty", stderr=asyncio.subprocess.PIPE, env=None,
                   rpc_failure=False):
        seen = []

        async def handler(socket):
            request = await receive(socket)
            method = request["method"]
            seen.append(method)
            if method == "server.websocket.id":
                await respond(socket, request, {"websocket_id": 1})
            await notify(socket, PEER_TEXT)
            await notify(socket, NEXT_LINE)
            if method == "server.websocket.id":
                await socket.close()
            elif rpc_failure:
                await reject(socket, request, 400, DIAGNOSTIC)
            else:
                await respond(socket, request)

        environment = {"MOONRAKER_API_KEY": SECRET, "PYTHONIOENCODING": "utf-8", **(env or {})}
        async with moonraker(handler) as url:
            async with terminal("--url", url, *args, stdout=stdout, stderr=stderr,
                                env=environment) as (process, tty):
                out, err, capture = await communicate_terminal(process, tty)
        return process.returncode, out, err, capture.replace(b"\r\n", b"\n"), seen

    async def test_human_stdout_escapes_controls_in_all_console_modes(self):
        for mode, expected_code, expected_method in (
            ("STATUS", 0, "printer.gcode.script"),
            ("--follow", 3, "server.websocket.id"),
            ("--interactive", 3, "server.websocket.id"),
        ):
            with self.subTest(mode=mode):
                code, out, err, tty, seen = await self.emit(mode)
                self.assertEqual((code, out, seen), (expected_code, None, [expected_method]))
                self.assertEqual(tty, (SAFE_TEXT + "\n" + NEXT_LINE).encode())
                self.assertTrue(err.startswith(REDACTION_NOTICE), err)
                self.assertNotIn(b"\x1b", tty)

    async def test_terminal_color_configuration_does_not_change_console_safety(self):
        for env in ({"NO_COLOR": "1"}, {"TERM": "dumb"}, {"TERM": "klipipe-missing-terminfo"}):
            with self.subTest(env=env):
                code, out, err, tty, seen = await self.emit("STATUS", env=env)
                self.assertEqual((code, out, err, seen), (0, None, REDACTION_NOTICE, ["printer.gcode.script"]))
                self.assertEqual(tty, (SAFE_TEXT + "\n" + NEXT_LINE).encode())

    async def test_redirected_stdout_and_tty_json_preserve_console_representation(self):
        code, out, err, tty, seen = await self.emit("STATUS", stdout=asyncio.subprocess.PIPE)
        legacy_output = (MASKED_TEXT + "\n" + NEXT_LINE).encode("utf-8", errors="backslashreplace")
        self.assertEqual((code, out, err, tty, seen), (0, legacy_output, REDACTION_NOTICE, b"",
                                                       ["printer.gcode.script"]))

        code, out, err, tty, seen = await self.emit("--json", "STATUS")
        expected = [
            {"type": "console", "scope": "broadcast", "text": MASKED_TEXT, "redacted": True},
            {"type": "console", "scope": "broadcast", "text": NEXT_LINE},
            {"type": "result", "request_id": 1, "outcome": "completed"},
        ]
        self.assertEqual((code, out, err, seen), (0, None, b"", ["printer.gcode.script"]))
        self.assertEqual(tty, "".join(json.dumps(event) + "\n" for event in expected).encode())
        self.assertEqual([json.loads(line) for line in tty.splitlines()], expected)

    async def test_raw_console_preserves_payload_but_keeps_masking_and_safe_tty_diagnostics(self):
        code, out, err, tty, seen = await self.emit(
            "--raw-console", "STATUS", stderr="tty", rpc_failure=True, env={"NO_COLOR": "1"},
        )
        self.assertEqual((code, out, err, seen), (5, None, None, ["printer.gcode.script"]))
        self.assertIn((MASKED_TEXT + "\n").encode("utf-8", errors="backslashreplace"), tty)
        self.assertIn(NEXT_LINE.encode(), tty)
        self.assertIn(REDACTION_NOTICE, tty)
        self.assertIn(rb"klip: Moonraker RPC 400: unique error\r\nsecond error line\x1b[0m" + b"\n", tty)
        self.assertNotIn(DIAGNOSTIC.encode(), tty)
        self.assertNotIn(SECRET.encode(), tty)

    async def test_raw_console_rejects_modes_without_plain_console_text(self):
        seen = []

        async def handler(socket):
            seen.append(socket.request.path)

        async with moonraker(handler) as url:
            for args in (
                ("--json", "STATUS"), ("--observe",), ("--snapshot", "modes"),
                ("--compare", "before.json", "after.json"),
            ):
                with self.subTest(args=args):
                    async with terminal("--url", url, "--raw-console", *args,
                                        stderr=asyncio.subprocess.PIPE) as (process, tty):
                        out, err, capture = await communicate_terminal(process, tty)
                    self.assertEqual((process.returncode, out, capture), (2, b"", b""))
                    self.assertIn(b"--raw-console requires console text output", err)
        self.assertEqual(seen, [])
