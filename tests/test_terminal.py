import ast
import asyncio
import errno
import fcntl
import importlib.util
import json
import os
import pty
import re
import shutil
import signal
import struct
import subprocess
import sys
import termios
import unittest
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from .mock_moonraker import moonraker, notify, receive, reject, respond
from .pty_session_owner import restored_terminal_modes


PROMPT = b"klip> "
MOBILE_PROMPT = b"k> "
WIDTHS = (24, 32, 40, 60, 80)
HELP_FLAGS = (
    b"--allow-insecure-auth", b"--connect-timeout", b"--follow", b"--help",
    b"--host", b"--interactive", b"--json", b"--port",
    b"--observe", b"--raw-console", b"--show-text", b"--timeout", b"--url", b"--version",
)
SGR = re.compile(rb"\x1b\[[0-9;]*m")
WAIT = 5
INTERRUPTION = b"klip: interrupted with a request in flight (execution outcome unknown)\n"
# Give the command a foreground controlling terminal so VINTR is exercised by
# the kernel. The small exec shim avoids preexec_fn in the threaded test runner.
CONTROLLING_TTY = (
    "import fcntl, os, sys, termios; "
    "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
)
ACQUIRE_TTY = CONTROLLING_TTY + "os.execvp('klip', ['klip', *sys.argv[1:]])"
ACQUIRE_PROGRAM_TTY = CONTROLLING_TTY + (
    "os.execvp(sys.argv[1], sys.argv[1:])"
)
PTY_SESSION_OWNER = Path(__file__).with_name("pty_session_owner.py")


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


def read_available(master):
    data = bytearray()
    while True:
        try:
            chunk = os.read(master, 4096)
        except BlockingIOError:
            return bytes(data), False
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            # Linux reports a closed PTY slave as EIO on the master.
            return bytes(data), True
        if not chunk:
            return bytes(data), True
        data.extend(chunk)


def resize_terminal(fd, width):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, width, 0, 0))


async def read_until(master, marker):
    loop = asyncio.get_running_loop()
    found = loop.create_future()
    data = bytearray()

    def on_readable():
        try:
            chunk, eof = read_available(master)
            data.extend(chunk)
        except OSError as error:
            loop.remove_reader(master)
            found.set_exception(error)
            return
        if marker in plain(data):
            loop.remove_reader(master)
            found.set_result(bytes(data))
        elif eof:
            loop.remove_reader(master)
            found.set_exception(EOFError(f"PTY closed before {marker!r}"))

    loop.add_reader(master, on_readable)
    try:
        return await asyncio.wait_for(found, WAIT)
    finally:
        loop.remove_reader(master)


async def communicate_terminal(process, master):
    """Read terminal output alongside any redirected pipes and child exit."""
    loop = asyncio.get_running_loop()
    data = bytearray()
    read_error = None

    def drain():
        nonlocal read_error
        try:
            chunk, eof = read_available(master)
        except OSError as error:
            read_error = error
            eof = True
        else:
            data.extend(chunk)
        if eof:
            loop.remove_reader(master)

    # Darwin can hold a session leader in exit until its PTY output is read.
    loop.add_reader(master, drain)
    try:
        try:
            out, err = await asyncio.wait_for(process.communicate(), WAIT)
        except asyncio.TimeoutError as error:
            if read_error is not None:
                raise read_error from None
            raise asyncio.TimeoutError(
                f"PTY child {process.pid} did not finish "
                f"(returncode={process.returncode}, captured {len(data)} terminal bytes)"
            ) from error
        if read_error is None:
            drain()
        if read_error is not None:
            raise read_error
        return out, err, bytes(data)
    finally:
        loop.remove_reader(master)


async def session_report(state):
    record = await asyncio.wait_for(state["reports"].readline(), WAIT)
    if not record:
        raise AssertionError("PTY session owner closed its report pipe")
    return json.loads(record)


async def terminal_result(state):
    report = await session_report(state)
    state["raw_modes_after_exit"] = ast.literal_eval(report["raw_modes"])
    return report["returncode"], ast.literal_eval(report["modes"])


@asynccontextmanager
async def terminal(*args, width=72, stdout=asyncio.subprocess.PIPE, stderr="tty", env=None, echo=False,
                   inspect_state=None, program=None, supervise=False, onlcr=None):
    if supervise and inspect_state is None:
        raise ValueError("a supervised PTY requires inspection state")
    environment = os.environ.copy()
    for key in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "NO_COLOR",
                "PYTHONPATH", "COLUMNS", "LINES"):
        environment.pop(key, None)
    environment["TERM"] = "xterm-256color"
    environment["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{environment['PATH']}"
    environment.update(env or {})
    master, slave = pty.openpty()
    inspection_fd = None
    report_transport = None
    try:
        try:
            os.set_blocking(master, False)
            resize_terminal(slave, width)
            modes = termios.tcgetattr(slave)
            if onlcr is not None:
                modes[1] = modes[1] | termios.ONLCR if onlcr else modes[1] & ~termios.ONLCR
            modes[3] = (modes[3] | termios.ICANON | termios.ISIG) & ~termios.ECHO
            if echo:
                modes[3] |= termios.ECHO | getattr(termios, "ECHOCTL", 0)
            modes[6][termios.VERASE] = b"\x7f"
            modes[6][termios.VKILL] = b"\x15"
            modes[6][termios.VEOF] = b"\x04"
            modes[6][termios.VINTR] = b"\x03"
            termios.tcsetattr(slave, termios.TCSANOW, modes)
            if inspect_state is not None:
                # A duplicate supports live inspection. Darwin can revoke
                # it when the controlling session owner exits.
                inspection_fd = os.dup(slave)
                inspect_state.update(fd=inspection_fd, initial_modes=termios.tcgetattr(inspection_fd))
            streams = dict(
                stdin=slave, stdout=slave if stdout == "tty" else stdout,
                stderr=slave if stderr == "tty" else stderr, start_new_session=True, env=environment,
            )
            if supervise:
                read_fd, report_fd = os.pipe()
                pipe = os.fdopen(read_fd, "rb", buffering=0)
                try:
                    reader = asyncio.StreamReader()
                    report_transport, _ = await asyncio.get_running_loop().connect_read_pipe(
                        lambda: asyncio.StreamReaderProtocol(reader), pipe,
                    )
                    inspect_state["reports"] = reader
                    process = await asyncio.create_subprocess_exec(
                        sys.executable, PTY_SESSION_OWNER, str(report_fd), program or "klip", *args,
                        pass_fds=(report_fd,), **streams,
                    )
                finally:
                    os.close(report_fd)
                    if report_transport is None:
                        pipe.close()
            else:
                shim = (ACQUIRE_TTY, *args) if program is None else (ACQUIRE_PROGRAM_TTY, program, *args)
                process = await asyncio.create_subprocess_exec(sys.executable, "-c", *shim, **streams)
        finally:
            os.close(slave)
        original_error = None
        try:
            if supervise:
                report = await session_report(inspect_state)
                inspect_state["pid"] = report["pid"]
                if report["foreground"] != report["pid"]:
                    raise AssertionError("PTY test command did not receive foreground ownership")
                if ast.literal_eval(report["initial_modes"]) != inspect_state["initial_modes"]:
                    raise AssertionError("PTY modes changed before the test command started")
            yield process, master
        except BaseException as error:
            original_error = error
            raise
        finally:
            if process.returncode is None:
                try:
                    with suppress(ProcessLookupError):
                        if supervise and "pid" in inspect_state:
                            os.killpg(inspect_state["pid"], signal.SIGKILL)
                        else:
                            process.kill()
                    await communicate_terminal(process, master)
                except Exception as cleanup_error:
                    if original_error is None:
                        raise
                    if hasattr(original_error, "add_note"):
                        original_error.add_note(f"PTY subprocess cleanup also failed: {cleanup_error!r}")
    finally:
        if report_transport is not None:
            report_transport.close()
        if inspection_fd is not None:
            os.close(inspection_fd)
        os.close(master)


class TerminalTests(unittest.IsolatedAsyncioTestCase):
    async def test_supervised_snapshot_detects_modes_left_by_a_reaped_child(self):
        state = {}
        program = (
            "import termios; "
            "modes = termios.tcgetattr(0); "
            "modes[3] &= ~termios.ECHO; "
            "termios.tcsetattr(0, termios.TCSANOW, modes)"
        )
        async with terminal("-c", program, program=sys.executable, echo=True,
                            inspect_state=state, supervise=True) as (owner, master):
            await communicate_terminal(owner, master)
            returncode, after = await terminal_result(state)
        self.assertEqual(owner.returncode, returncode)
        self.assertEqual(returncode, 0)
        self.assertNotEqual(owner.pid, state["pid"])
        expected = state["initial_modes"].copy()
        expected[3] &= ~termios.ECHO
        self.assertNotEqual(expected, state["initial_modes"])
        self.assertEqual(after, expected)

    def test_darwin_pending_input_is_settled_without_masking_other_mode_changes(self):
        initial = [0, 0, 0, termios.ICANON | termios.ECHO, 0, 0, []]
        pending = initial.copy()
        pending[3] |= termios.PENDIN
        mismatch = pending.copy()
        mismatch[3] &= ~termios.ECHO
        with patch("tests.pty_session_owner.sys") as system:
            system.platform = "darwin"
            with patch("tests.pty_session_owner.termios.tcgetattr", side_effect=(pending, initial, mismatch)):
                with patch("tests.pty_session_owner.fcntl.ioctl") as ioctl:
                    self.assertEqual(restored_terminal_modes(42, initial), (pending, initial))
                    self.assertEqual(restored_terminal_modes(42, initial), (mismatch, mismatch))
                    ioctl.assert_called_once_with(42, termios.FIONREAD, struct.pack("i", 0))

    async def test_teardown_keeps_the_original_failure_if_reaping_reports_an_error(self):
        finish = communicate_terminal

        async def failing_cleanup(process, master):
            await finish(process, master)
            raise TimeoutError("simulated cleanup failure")

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await socket.wait_closed()

        async with moonraker(handler) as url:
            with patch(f"{__name__}.communicate_terminal", failing_cleanup):
                with self.assertRaisesRegex(RuntimeError, "original test failure") as failure:
                    async with terminal("--url", url, "--interactive") as (process, tty):
                        await read_until(tty, PROMPT)
                        raise RuntimeError("original test failure")
        self.assertEqual(process.returncode, -signal.SIGKILL)
        if hasattr(failure.exception, "add_note"):
            self.assertIn("simulated cleanup failure", failure.exception.__notes__[0])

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
                out, _, end = await communicate_terminal(process, tty)
                self.assertEqual(plain(end), b"\n")
        self.assertEqual((process.returncode, out), (0, b"// position\n"))
        self.assertEqual(seen, [("server.websocket.id", secret), "GET_POSITION"])

    async def help_at_width(self, width, *args):
        async with terminal(*args, width=width, stdout="tty", env={"PYTHON_COLORS": "1"}) as (process, tty):
            _, _, raw = await communicate_terminal(process, tty)
        self.assertEqual(process.returncode, 0)
        self.assertNotIn(b"\x1b", raw)
        rendered = plain(raw)
        self.assertNotIn(b"--mobile", rendered)
        self.assertTrue(all(len(line) <= width for line in rendered.splitlines()), rendered)
        for flag in HELP_FLAGS:
            self.assertIn(flag, rendered)
        return rendered

    async def test_help_stays_plain_and_retains_all_flags_at_requested_widths(self):
        for width in WIDTHS:
            with self.subTest(width=width):
                rendered = await self.help_at_width(width, "--help")
                self.assertEqual(b"Keys:" in rendered, width <= 40)

    async def test_forced_mobile_help_has_same_layout_in_either_option_order(self):
        desktop = await self.help_at_width(80, "--help")
        mobile = await self.help_at_width(80, "--mobile", "--help")
        reordered = await self.help_at_width(80, "--help", "--mobile")
        self.assertEqual(mobile, reordered)
        self.assertNotEqual(desktop, mobile)
        self.assertIn(b"Keys:", mobile)
        for heading in (b"Session:", b"Connection:", b"Output:", b"Examples:"):
            self.assertIn(heading, desktop)
        self.assertNotIn(b"Keys:", desktop)

    async def test_mobile_flag_does_not_change_redirected_help(self):
        captures = []
        for args in (("--help",), ("--mobile", "--help")):
            async with terminal(*args, width=24) as (process, tty):
                out, _, capture = await communicate_terminal(process, tty)
                self.assertEqual(capture, b"")
            self.assertEqual(process.returncode, 0)
            captures.append(out)
        self.assertEqual(captures[0], captures[1])
        self.assertNotIn(b"--mobile", captures[0])

    async def test_width_selects_mobile_chrome_only_up_to_40_columns(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await socket.wait_closed()

        async with moonraker(handler) as url:
            authority = urlsplit(url).netloc.encode()
            profiles = [(width, ()) for width in (*WIDTHS, 41)] + [(80, ("--mobile",))]
            for width, flags in profiles:
                with self.subTest(width=width, flags=flags):
                    mobile = width <= 40 or bool(flags)
                    prompt = MOBILE_PROMPT if mobile else PROMPT
                    async with terminal("--url", url, "--interactive", *flags, width=width) as (process, tty):
                        startup = plain(await read_until(tty, prompt))
                        lines = startup.splitlines()
                        self.assertEqual(lines[-1], prompt)
                        self.assertTrue(all(len(line) <= width for line in lines), startup)
                        if mobile:
                            self.assertEqual(lines, [b"KliPipe  " + authority, prompt])
                        else:
                            self.assertEqual(lines[0], b"KliPipe | ws://" + authority)
                            self.assertIn(b"Ctrl-D exits", startup)
                        os.write(tty, b"\x04")
                        out, _, _ = await communicate_terminal(process, tty)
                    self.assertEqual((process.returncode, out), (0, b""))

    async def test_resizing_changes_next_prompt_and_preserves_partial_input(self):
        scripts = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            for line in ("// position", "// status"):
                request = await receive(socket)
                scripts.append(request["params"]["script"])
                await notify(socket, line)
                await respond(socket, request)
            await socket.wait_closed()

        async with moonraker(handler) as url:
            async with terminal("--url", url, "--interactive", width=80) as (process, tty):
                await read_until(tty, PROMPT)
                os.write(tty, b"GET_POSITIOX")
                resize_terminal(tty, 24)
                os.write(tty, b"\x7fN\n")
                self.assertEqual(plain(await read_until(tty, MOBILE_PROMPT)), MOBILE_PROMPT)
                os.write(tty, b"discard this\x15STATUX")
                resize_terminal(tty, 80)
                os.write(tty, b"\x7fS\n")
                self.assertEqual(plain(await read_until(tty, PROMPT)), PROMPT)
                os.write(tty, b"\x04")
                out, _, _ = await communicate_terminal(process, tty)
        self.assertEqual(scripts, ["GET_POSITION", "STATUS"])
        self.assertEqual((process.returncode, out), (0, b"// position\n// status\n"))

    async def test_plain_modes_fit_a_narrow_terminal(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await socket.wait_closed()

        async with moonraker(handler) as url:
            authority = urlsplit(url).netloc.encode()
            title_with_authority = b"KliPipe  " + authority
            port = str(urlsplit(url).port).encode()
            for env, width in (
                ({"NO_COLOR": "1"}, 22),
                ({"TERM": "dumb"}, 28),
            ):
                with self.subTest(env=env, width=width):
                    async with terminal("--url", url, "--interactive", width=width, env=env) as (process, tty):
                        startup = await read_until(tty, MOBILE_PROMPT)
                        self.assertNotIn(b"\x1b", startup)
                        rendered = plain(startup)
                        title = rendered.splitlines()[0]
                        if len(title_with_authority) <= width:
                            self.assertEqual(title, title_with_authority)
                        else:
                            self.assertTrue(title.startswith(b"KliPipe  127."), title)
                            self.assertTrue(title.endswith(b"~:" + port), title)
                        self.assertTrue(rendered.endswith(MOBILE_PROMPT), rendered)
                        self.assertTrue(all(len(line) <= width for line in rendered.splitlines()), rendered)
                        os.write(tty, b"\x04")
                        out, _, _ = await communicate_terminal(process, tty)
                    self.assertEqual((process.returncode, out), (0, b""))

    async def test_auth_failure_never_displays_connection_identity_or_prompt(self):
        async def handler(socket):
            await reject(socket, await receive(socket), -32602, "Unauthorized")

        async with moonraker(handler) as url:
            async with terminal("--url", url, "--interactive") as (process, tty):
                out, _, diagnostic = await communicate_terminal(process, tty)
        self.assertEqual((process.returncode, out), (4, b""))
        self.assertIn(b"klip: Moonraker RPC -32602: Unauthorized", plain(diagnostic))
        if terminfo_reports_color():
            self.assertIsNotNone(SGR.search(diagnostic))
        self.assertNotIn(b"KliPipe", diagnostic)
        self.assertNotIn(PROMPT, plain(diagnostic))

    async def test_text_console_is_not_styled_even_with_stdout_on_the_tty(self):
        # Exceed the PTY queue. Waiting for the child first stalls even on Linux.
        long_broadcast = "// " + "x" * (64 * 1024)

        async def handler(socket):
            request = await receive(socket)
            await notify(socket, "// info")
            await notify(socket, "!! error from a broadcast")
            await notify(socket, long_broadcast)
            await respond(socket, request)

        async with moonraker(handler) as url:
            async with terminal("--url", url, "GET_POSITION", stdout="tty") as (process, tty):
                _, _, capture = await communicate_terminal(process, tty)
        self.assertEqual(process.returncode, 0)
        expected = f"// info\n!! error from a broadcast\n{long_broadcast}\n".encode()
        self.assertEqual(capture.replace(b"\r\n", b"\n"), expected)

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
            for flags in ((), ("--mobile",)):
                with self.subTest(flags=flags):
                    async with terminal("--url", url, "--interactive", "--json", *flags,
                                        stdout="tty") as (process, tty):
                        await asyncio.wait_for(authorized.wait(), WAIT)
                        os.write(tty, b"GET_POSITION\n")
                        await asyncio.wait_for(replied.wait(), WAIT)
                        os.write(tty, b"\x04")
                        _, _, capture = await communicate_terminal(process, tty)
                    self.assertEqual(process.returncode, 0)
                    self.assertNotIn(b"\x1b", capture)
                    self.assertEqual([json.loads(line) for line in plain(capture).splitlines()], [
                        {"type": "console", "scope": "broadcast", "text": "// position"},
                        {"type": "result", "request_id": 2, "outcome": "completed"},
                    ])
                    authorized.clear()
                    replied.clear()
        self.assertEqual(scripts, ["GET_POSITION"] * 2)

    async def in_flight_interruption(self, signum, *, echo=False, as_json=False, stderr="tty"):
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
            flags = ("--json",) if as_json else ()
            async with terminal("--url", url, "--interactive", "--mobile", *flags,
                                echo=echo, stderr=stderr) as (process, tty):
                if stderr == "tty" and not as_json:
                    await read_until(tty, MOBILE_PROMPT)
                os.write(tty, b"GET_POSITION\n")
                await asyncio.wait_for(arrived.wait(), WAIT)
                # VINTR may flush unread terminal output (notably on Darwin).
                # Capture the command echo before interrupting, rather than
                # depending on the kernel retaining it after SIGINT.
                before_interrupt = await read_until(tty, b"GET_POSITION\n") if echo else b""
                if signum == signal.SIGINT:
                    os.write(tty, b"\x03")
                else:
                    process.send_signal(signum)
                out, err, capture = await communicate_terminal(process, tty)
                diagnostic = (before_interrupt + capture).replace(b"\r\n", b"\n") if err is None else err
        return process.returncode, out, diagnostic, scripts

    @unittest.skipUnless(hasattr(termios, "ECHOCTL"), "TTY must support caret echo of control characters")
    async def test_terminal_interrupt_starts_diagnostic_below_echo_and_keeps_unknown_outcome(self):
        code, out, diagnostic, scripts = await self.in_flight_interruption(signal.SIGINT, echo=True)
        self.assertEqual((code, out, scripts), (130, b"", ["GET_POSITION"]))
        self.assertEqual(plain(diagnostic), b"GET_POSITION\n^C\n" + INTERRUPTION)

    async def test_redirected_and_json_interrupt_diagnostics_keep_their_byte_format(self):
        code, out, diagnostic, scripts = await self.in_flight_interruption(
            signal.SIGINT, stderr=asyncio.subprocess.PIPE,
        )
        self.assertEqual((code, out, diagnostic, scripts), (130, b"", INTERRUPTION, ["GET_POSITION"]))

        code, out, diagnostic, scripts = await self.in_flight_interruption(signal.SIGINT, as_json=True)
        self.assertEqual((code, diagnostic, scripts), (130, INTERRUPTION, ["GET_POSITION"]))
        self.assertEqual(out, b'{"type": "result", "request_id": 2, "outcome": "unknown", "message": "interrupted"}\n')

    async def test_sigterm_does_not_add_an_interactive_line_break(self):
        code, out, diagnostic, scripts = await self.in_flight_interruption(signal.SIGTERM)
        self.assertEqual((code, out, scripts), (143, b"", ["GET_POSITION"]))
        self.assertEqual(plain(diagnostic), INTERRUPTION)

    async def test_mobile_deadline_preserves_unknown_json_result_and_plain_diagnostic(self):
        scripts = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            async for message in socket:
                scripts.append(json.loads(message)["params"]["script"])

        async with moonraker(handler) as url:
            async with terminal("--url", url, "--interactive", "--mobile", "--json", "--timeout", ".25",
                                stderr=asyncio.subprocess.PIPE) as (process, tty):
                os.write(tty, b"GET_POSITION\n")
                out, err, capture = await communicate_terminal(process, tty)
                self.assertEqual(capture, b"")
        self.assertEqual((process.returncode, scripts), (6, ["GET_POSITION"]))
        event = json.loads(out)
        self.assertEqual((event["type"], event["request_id"], event["outcome"]), ("result", 2, "unknown"))
        self.assertIn("timed out", event["message"])
        self.assertTrue(err.startswith(b"klip: execution outcome unknown: "), err)
        self.assertNotIn(b"\x1b", err)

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
                out, _, capture = await communicate_terminal(process, tty)
                transcript = plain(startup + capture)
        self.assertEqual((process.returncode, line + out), (130, b"// live broadcast\n"))
        self.assertIn(urlsplit(url).netloc.encode(), transcript)
        self.assertNotIn(PROMPT, transcript)

    async def test_mobile_follow_uses_one_terminal_line_and_leaves_stdout_alone(self):
        broadcast = "// live broadcast: " + "0123456789 " * 12 + "end"

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await notify(socket, broadcast)
            await socket.wait_closed()

        async with moonraker(handler) as url:
            async with terminal("--url", url, "--follow", width=32) as (process, tty):
                startup = await read_until(tty, b"\n")
                line = await asyncio.wait_for(process.stdout.readline(), WAIT)
                os.write(tty, b"\x03")
                out, _, capture = await communicate_terminal(process, tty)
                transcript = plain(startup + capture)
        self.assertEqual((process.returncode, line + out), (130, (broadcast + "\n").encode()))
        self.assertEqual(transcript, b"KliPipe live  " + urlsplit(url).netloc.encode() + b"\n")

    async def test_forced_mobile_keeps_redirected_streams_and_confirmed_failure_status(self):
        scripts = []

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            invalid = await receive(socket)
            scripts.append(invalid["params"]["script"])
            await notify(socket, "// first broadcast")
            await reject(socket, invalid, 400, "command failed")
            valid = await receive(socket)
            scripts.append(valid["params"]["script"])
            await notify(socket, "// second broadcast")
            await respond(socket, valid)
            await socket.wait_closed()

        async with moonraker(handler) as url:
            for flags in ((), ("--mobile",)):
                with self.subTest(flags=flags):
                    async with terminal("--url", url, "--interactive", *flags,
                                        stderr=asyncio.subprocess.PIPE) as (process, tty):
                        os.write(tty, b"STATUS\nGET_POSITION\n\x04")
                        out, err, capture = await communicate_terminal(process, tty)
                        self.assertEqual(capture, b"")
                    self.assertEqual(process.returncode, 5)
                    self.assertEqual(out, b"// first broadcast\n// second broadcast\n")
                    self.assertEqual(err, b"klip: Moonraker RPC 400: command failed\n")
        self.assertEqual(scripts, ["STATUS", "GET_POSITION"] * 2)
