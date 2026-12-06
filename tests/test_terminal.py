import asyncio
import fcntl
import importlib.util
import json
import os
import pty
import re
import shutil
import struct
import subprocess
import sys
import termios
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from .mock_moonraker import moonraker, notify, receive, reject, respond


PROMPT = b"klip> "
SGR = re.compile(rb"\x1b\[[0-9;]*m")
WAIT = 5
# Give the command a foreground controlling terminal so VINTR is exercised by
# the kernel. The small exec shim avoids preexec_fn in the threaded test runner.
ACQUIRE_TTY = (
    "import fcntl, os, sys, termios; "
    "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
    "os.execvp('klip', ['klip', *sys.argv[1:]])"
)


def plain(data):
    return SGR.sub(b"", data).replace(b"\r\n", b"\n")


def terminfo_reports_color():
    tput = shutil.which("tput")
    if tput and importlib.util.find_spec("_curses") is not None:
        colors = subprocess.run(
            [tput, "-T", "xterm-256color", "colors"], capture_output=True, timeout=WAIT,
        )
        return colors.returncode == 0 and colors.stdout.strip().isdigit() and int(colors.stdout) >= 8
    return False


def pending(master):
    data = bytearray()
    while True:
        try:
            chunk = os.read(master, 4096)
        except BlockingIOError:
            break
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data)


async def read_until(master, marker):
    loop = asyncio.get_running_loop()
    found = loop.create_future()
    data = bytearray()

    def on_readable():
        try:
            data.extend(pending(master))
        except OSError as error:
            loop.remove_reader(master)
            found.set_exception(error)
            return
        if marker in plain(data):
            loop.remove_reader(master)
            found.set_result(bytes(data))

    loop.add_reader(master, on_readable)
    try:
        return await asyncio.wait_for(found, WAIT)
    finally:
        loop.remove_reader(master)


@asynccontextmanager
async def terminal(*args, width=72, stdout=asyncio.subprocess.PIPE, env=None):
    environment = os.environ.copy()
    for key in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "NO_COLOR",
                "PYTHONPATH", "COLUMNS", "LINES"):
        environment.pop(key, None)
    environment["TERM"] = "xterm-256color"
    environment["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{environment['PATH']}"
    environment.update(env or {})
    master, slave = pty.openpty()
    try:
        os.set_blocking(master, False)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, width, 0, 0))
        modes = termios.tcgetattr(slave)
        modes[3] = (modes[3] | termios.ICANON | termios.ISIG) & ~termios.ECHO
        modes[6][termios.VERASE] = b"\x7f"
        modes[6][termios.VEOF] = b"\x04"
        modes[6][termios.VINTR] = b"\x03"
        termios.tcsetattr(slave, termios.TCSANOW, modes)
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-c", ACQUIRE_TTY, *args,
            stdin=slave, stdout=slave if stdout == "tty" else stdout, stderr=slave,
            start_new_session=True, env=environment,
        )
        try:
            yield process, master
        finally:
            if process.returncode is None:
                process.kill()
                await asyncio.wait_for(process.communicate(), WAIT)
    finally:
        os.close(master)
        os.close(slave)


class TerminalTests(unittest.IsolatedAsyncioTestCase):
    async def test_tty_chrome_and_native_erase_with_stdout_redirected(self):
        seen = []

        async def handler(socket):
            auth = await receive(socket)
            seen.append((auth["method"], socket.request.headers.get("X-Api-Key")))
            await respond(socket, auth, {"websocket_id": 1})
            command = await receive(socket)
            seen.append(command["params"]["script"])
            await notify(socket, "// position")
            await respond(socket, command)
            await socket.wait_closed()

        secret = "mock-terminal-secret"
        async with moonraker(handler) as url:
            url = url.replace("/websocket", "/private-proxy/websocket")
            async with terminal("--url", url, "--interactive", env={"MOONRAKER_API_KEY": secret}) as (process, tty):
                raw_startup = await read_until(tty, PROMPT)
                if terminfo_reports_color():
                    self.assertIsNotNone(SGR.search(raw_startup))
                startup = plain(raw_startup)
                self.assertIn(b"KliPipe", startup)
                self.assertIn(urlsplit(url).netloc.encode(), startup)
                self.assertNotIn(b"private-proxy", startup)
                self.assertNotIn(secret.encode(), startup)
                os.write(tty, b"GET_POSITIOX\x7fN\n")
                next_prompt = plain(await read_until(tty, PROMPT))
                self.assertNotIn(b"KliPipe", next_prompt)
                os.write(tty, b"\x04")
                out, _ = await asyncio.wait_for(process.communicate(), WAIT)
                self.assertEqual(plain(pending(tty)), b"\n")
        self.assertEqual((process.returncode, out), (0, b"// position\n"))
        self.assertEqual(seen, [("server.websocket.id", secret), "GET_POSITION"])

    async def test_narrow_help_keeps_groups_and_examples_without_ansi(self):
        async with terminal("--help", width=28, stdout="tty", env={"PYTHON_COLORS": "1"}) as (process, tty):
            await asyncio.wait_for(process.wait(), WAIT)
            raw = pending(tty)
        self.assertEqual(process.returncode, 0)
        self.assertNotIn(b"\x1b", raw)
        rendered = plain(raw)
        self.assertTrue(all(len(line) <= 28 for line in rendered.splitlines()), rendered)
        for heading in (b"Session:", b"Connection:", b"Output:", b"Examples:"):
            self.assertIn(heading, rendered)

    async def test_plain_modes_fit_a_narrow_terminal(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await socket.wait_closed()

        async with moonraker(handler) as url:
            authority = urlsplit(url).netloc.encode()
            for env, width, title in (
                ({"NO_COLOR": "1"}, 22, b"KliPipe | connected"),
                ({"TERM": "dumb"}, 28, b"KliPipe | " + authority),
            ):
                with self.subTest(env=env, width=width):
                    async with terminal("--url", url, "--interactive", width=width, env=env) as (process, tty):
                        startup = await read_until(tty, PROMPT)
                        self.assertNotIn(b"\x1b", startup)
                        rendered = plain(startup)
                        self.assertEqual(rendered.splitlines()[0], title)
                        self.assertTrue(rendered.endswith(PROMPT), rendered)
                        self.assertTrue(all(len(line) <= width for line in rendered.splitlines()), rendered)
                        os.write(tty, b"\x04")
                        out, _ = await asyncio.wait_for(process.communicate(), WAIT)
                    self.assertEqual((process.returncode, out), (0, b""))

    async def test_auth_failure_never_displays_connection_identity_or_prompt(self):
        async def handler(socket):
            await reject(socket, await receive(socket), -32602, "Unauthorized")

        async with moonraker(handler) as url:
            async with terminal("--url", url, "--interactive") as (process, tty):
                out, _ = await asyncio.wait_for(process.communicate(), WAIT)
                diagnostic = pending(tty)
        self.assertEqual((process.returncode, out), (4, b""))
        self.assertIn(b"klip: Moonraker RPC -32602: Unauthorized", plain(diagnostic))
        if terminfo_reports_color():
            self.assertIsNotNone(SGR.search(diagnostic))
        self.assertNotIn(b"KliPipe", diagnostic)
        self.assertNotIn(PROMPT, plain(diagnostic))

    async def test_text_console_is_not_styled_even_with_stdout_on_the_tty(self):
        async def handler(socket):
            request = await receive(socket)
            await notify(socket, "// info")
            await notify(socket, "!! error from a broadcast")
            await respond(socket, request)

        async with moonraker(handler) as url:
            async with terminal("--url", url, "GET_POSITION", stdout="tty") as (process, tty):
                await asyncio.wait_for(process.wait(), WAIT)
                capture = pending(tty)
        self.assertEqual(process.returncode, 0)
        self.assertEqual(capture.replace(b"\r\n", b"\n"), b"// info\n!! error from a broadcast\n")

    async def test_json_events_are_plain_even_with_stdout_on_the_tty(self):
        authorized = asyncio.Event()
        replied = asyncio.Event()
        scripts = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            authorized.set()
            request = await receive(socket)
            scripts.append(request["params"]["script"])
            await notify(socket, "// position")
            await respond(socket, request)
            replied.set()
            await socket.wait_closed()

        async with moonraker(handler) as url:
            async with terminal("--url", url, "--interactive", "--json", stdout="tty") as (process, tty):
                await asyncio.wait_for(authorized.wait(), WAIT)
                os.write(tty, b"GET_POSITION\n")
                await asyncio.wait_for(replied.wait(), WAIT)
                os.write(tty, b"\x04")
                await asyncio.wait_for(process.wait(), WAIT)
                capture = pending(tty)
        self.assertEqual((process.returncode, scripts), (0, ["GET_POSITION"]))
        self.assertNotIn(b"\x1b", capture)
        self.assertEqual([json.loads(line) for line in plain(capture).splitlines()], [
            {"type": "console", "scope": "broadcast", "text": "// position"},
            {"type": "result", "request_id": 2, "outcome": "completed"},
        ])

    async def test_terminal_interrupt_retains_unknown_outcome_with_no_replay(self):
        arrived = asyncio.Event()
        scripts = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            request = await receive(socket)
            scripts.append(request["params"]["script"])
            arrived.set()
            async for replay in socket:
                scripts.append(json.loads(replay)["params"]["script"])

        async with moonraker(handler) as url:
            async with terminal("--url", url, "--interactive") as (process, tty):
                await read_until(tty, PROMPT)
                os.write(tty, b"GET_POSITION\n")
                await asyncio.wait_for(arrived.wait(), WAIT)
                os.write(tty, b"\x03")
                out, _ = await asyncio.wait_for(process.communicate(), WAIT)
                diagnostic = plain(pending(tty))
        self.assertEqual((process.returncode, out, scripts), (130, b"", ["GET_POSITION"]))
        self.assertIn(b"execution outcome unknown", diagnostic)

    async def test_follow_identity_and_interrupt_keep_stdout_as_console_only(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await notify(socket, "// live broadcast")
            await socket.wait_closed()

        async with moonraker(handler) as url:
            async with terminal("--url", url, "--follow") as (process, tty):
                startup = await read_until(tty, b"KliPipe")
                line = await asyncio.wait_for(process.stdout.readline(), WAIT)
                os.write(tty, b"\x03")
                out, _ = await asyncio.wait_for(process.communicate(), WAIT)
                transcript = plain(startup + pending(tty))
        self.assertEqual((process.returncode, line + out), (130, b"// live broadcast\n"))
        self.assertIn(urlsplit(url).netloc.encode(), transcript)
        self.assertNotIn(PROMPT, transcript)
