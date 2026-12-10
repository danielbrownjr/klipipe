"""Observe actual blocked PTY writes and real Bash job control."""

import asyncio
from contextlib import asynccontextmanager, suppress
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import signal
import sys
import tempfile
import termios
from time import monotonic
import unittest

from websockets.exceptions import ConnectionClosedError

from .mock_moonraker import moonraker, notify
from .workbench_shell_pty import ENTER_SCREEN, EXIT_SCREEN, ShellPeer, terminal


_SCAFFOLD = b"PHASEGLASS pressure scaffold"
_PROMPT = b"__NEON_JOB_SHELL__ "
_BASH = ("env", f"PS1={_PROMPT.decode()}", "PROMPT_COMMAND=", "HISTFILE=/dev/null",
         "bash", "--noprofile", "--norc", "--noediting", "-i")
_PASTE_MODES = (b"\x1b[?2004h", b"\x1b[?2004l")
# Linux UAPI write and writev numbers. Do not infer a blocked writer on
# architectures whose syscall numbers and procfs contract are not known.
_WRITE_SYSCALLS = {"x86_64": {1, 20}, "aarch64": {64, 66}}
LINUX_WRITE_PROBE = sys.platform == "linux" and platform.machine() in _WRITE_SYSCALLS
_EXIT_LIMIT = 2.5


async def until(predicate, *, timeout=5):
    deadline = monotonic() + timeout
    while not (result := predicate()):
        if monotonic() >= deadline:
            raise TimeoutError("synthetic PTY milestone not observed")
        await asyncio.sleep(.005)
    return result


def receipts(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_bytes().splitlines(keepends=True)
            if line.endswith(b"\n")]


def event(path, name, **attributes):
    return next((row for row in receipts(path) if row["event"] == name
                 and all(row.get(key) == value for key, value in attributes.items())), None)


def blocking_write(pid):
    try:
        line = Path(f"/proc/{pid}/task/{pid}/syscall").read_text().strip()
    except FileNotFoundError:
        return None
    fields = line.split()
    if not fields or not fields[0].isdigit() or int(fields[0]) not in _WRITE_SYSCALLS.get(platform.machine(), ()):
        return None
    return {"syscall_number": int(fields[0]), "fd": int(fields[1], 0)} if int(fields[1], 0) == 1 else None


def command(url, mode, gate, receipt):
    return [sys.executable, "-m", "tests.workbench_shell_pressure_child", url,
            mode, str(gate), str(receipt)]


def send(session, data, meaning):
    sent = monotonic()
    session.timeline.append({"stage": "input", "value": meaning, "monotonic": sent})
    session.send(data)
    return sent


def assert_quiet_background(output):
    if _SCAFFOLD in output or ENTER_SCREEN in output or EXIT_SCREEN in output or any(
        mode in output for mode in _PASTE_MODES
    ):
        raise AssertionError("workbench output leaked into the background shell")


def assert_forced_shutdown(status, signum, elapsed, exact):
    if status != 128 + signum:
        raise AssertionError("missing signal-derived shutdown status")
    if not exact:
        raise AssertionError("PTY attributes were not restored before fallback")
    if not .75 <= elapsed <= _EXIT_LIMIT:
        raise AssertionError("forced shutdown outside grace/tolerance")


class PressurePeer(ShellPeer):
    def __init__(self, expected_close):
        super().__init__()
        self.expected_close = expected_close

    async def __call__(self, socket):
        try:
            await super().__call__(socket)
        except ConnectionClosedError:
            if socket.close_code != self.expected_close:
                raise


@unittest.skipUnless(LINUX_WRITE_PROBE,
                     "requires Linux x86-64 or ARM64 /proc syscall and controlling PTY evidence")
class WorkbenchShellPressureTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_pty_deadline_control_fails_without_shutdown(self):
        program = ("import os,signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                   "os.write(1,b'DEADLINE CONTROL READY'); "
                   "os.write(1,b'D' * 1048576)")
        async with terminal("", command=(sys.executable, "-c", program),
                            evidence_name="negative-real-deadline") as session:
            await session.wait_output(b"DEADLINE CONTROL READY")
            await until(lambda: blocking_write(session.pid))
            session.kill(signal.SIGTERM)
            with self.assertRaisesRegex(TimeoutError, "exit deadline"):
                await session.finish(read=False, timeout=.2)
            self.assertIsNotNone(blocking_write(session.pid))

    @asynccontextmanager
    async def blocked(self, mode):
        peer = PressurePeer(expected_close=1012 if mode == "raw-backoff" else 1006)
        with tempfile.TemporaryDirectory(prefix="phaseglass-pressure-") as directory:
            path = Path(directory)
            trace, gate = path / "receipt.jsonl", path / "pressure"
            async with moonraker(peer, process_request=peer.upgrade) as url:
                async with terminal(url, width=160, height=48,
                                    command=command(url, mode, gate, trace)) as session:
                    await session.wait_output(_SCAFFOLD)
                    await asyncio.wait_for(peer.subscribed.wait(), 5)
                    await until(lambda: event(trace, "draw-ready"))
                    session.active = session.sample("active")
                    self.assertTrue(session.baseline[0] & termios.IXON)
                    self.assertFalse(session.active[0] & termios.IXON)
                    self.assertFalse(session.active[3] & termios.ICANON)
                    self.assertTrue(session.active[3] & termios.ISIG)
                    gate.touch()
                    await peer.status({"extruder": {"temperature": 55}}, 2)
                    await until(lambda: event(trace, "writer-enter"))
                    # Once the foreground child enters write(1), there must
                    # be no reader between these checks and the caller's stimulus.
                    await until(lambda: blocking_write(session.pid))
                    before = len(session.output)
                    for index in range(260):
                        await peer.status({"extruder": {"temperature": 56 + index / 1000}}, 3 + index)
                        await notify(peer.socket, "synthetic observation pressure")
                    await peer.status({"extruder": {"temperature": 72.5}}, 263)
                    delivered = await until(lambda: event(trace, "telemetry", value=72.5))
                    witness = await until(lambda: blocking_write(session.pid))
                    self.assertEqual(delivered["event_count"], 256)
                    self.assertEqual(delivered["history_count"], 240)
                    self.assertNotEqual(delivered["thread"], "MainThread")
                    self.assertEqual(len(session.output), before)
                    self.assertIsNone(event(trace, "writer-return"))
                    yield session, peer, trace, witness

    async def verify_forced(self, name, mode, signum):
        async with self.blocked(mode) as (session, peer, trace, witness):
            out_start = len(session.output)
            session.kill(signum)
            status = await session.finish(read=False, timeout=_EXIT_LIMIT)
            self.assertEqual(len(session.output), out_start)
            elapsed = session.exited_at - session.stimulus_at
            assert_forced_shutdown(status, signum, elapsed, session.raw_after == session.baseline)
            self.assertIsNotNone(session.restored_at)
            self.assertLessEqual(session.restored_at, session.exited_at)
            await asyncio.wait_for(peer.closed.wait(), 5)
            self.assertIsNone(event(trace, "app-return"))
            self.assertIsNone(event(trace, "writer-return"))
            self.assertEqual(peer.connections, 1)
            peer.assert_read_only(self)
            child_receipts = receipts(trace)
            wakeups = [row["monotonic"] for row in child_receipts
                       if row["event"] == "watchdog-wakeup" and row["monotonic"] >= session.stimulus_at]
            self.assertTrue(wakeups, "watchdog did not wake from signal receipt")
            wakeup = wakeups[0]
            self.assertLess(wakeup, session.restored_at)
            session.drain()
            session.evidence(name, peer, writer_witness=witness, reader_resumed_before_exit=False,
                             exit_path="watchdog-forced", child_receipts=child_receipts,
                             signal_to_watchdog_wakeup_s=wakeup - session.stimulus_at,
                             websocket_close_code=peer.socket.close_code)

    async def test_permanent_curses_refresh_block_sigterm_restores_and_exits(self):
        await self.verify_forced("blocked-refresh-term", "refresh", signal.SIGTERM)

    async def test_permanent_raw_write_block_sighup_restores_and_exits(self):
        await self.verify_forced("blocked-raw-hup", "raw", signal.SIGHUP)

    async def test_temporary_pause_and_peer_loss_unblock_and_cancel_backoff(self):
        async with self.blocked("raw-backoff") as (session, peer, trace, witness):
            await peer.socket.close(code=1012)
            await until(lambda: event(trace, "retry-enter"))
            self.assertIsNotNone(blocking_write(session.pid))
            self.assertIsNone(event(trace, "writer-return"))
            await session.wait_output(b"RECOVERED PRESSURE")
            self.assertIsNotNone(event(trace, "writer-return"))
            session.mark("q after output recovery with a pending reconnect")
            session.send(b"q")
            self.assertEqual(await session.finish(), 0)
            self.assertEqual(session.raw_after, session.baseline)
            self.assertIn(EXIT_SCREEN, session.output)
            self.assertIsNotNone(event(trace, "retry-cancel"))
            self.assertEqual(event(trace, "app-return")["remaining_threads"], [])
            self.assertEqual(peer.connections, 1)
            self.assertTrue(peer.closed.is_set())
            peer.assert_read_only(self)
            session.evidence("temporary-pause-retry", peer, writer_witness=witness,
                             exit_path="normal", child_receipts=receipts(trace),
                             websocket_close_code=peer.socket.close_code)

    @unittest.skipUnless(shutil.which("bash"), "requires Bash job control")
    async def test_bash_foreground_stop_background_quiet_and_resume(self):
        peer = ShellPeer()
        with tempfile.TemporaryDirectory(prefix="phaseglass-job-") as directory:
            path = Path(directory)
            trace = path / "receipt.jsonl"
            async with moonraker(peer, process_request=peer.upgrade) as url:
                async with terminal(url, command=_BASH) as session:
                    await session.wait_output(_PROMPT)
                    expected = session.sample("bash initial")
                    self.assertEqual(expected, session.baseline)
                    shell_group = os.tcgetpgrp(session.master)
                    self.assertEqual(shell_group, session.pid)
                    start = len(session.output)
                    session.send(shlex.join(command(url, "job", path / "unused", trace)).encode() + b"\r")
                    await session.wait_output(_SCAFFOLD, start=start)
                    ready = await until(lambda: event(trace, "draw-ready"))
                    app_group = event(trace, "child-entry")["group"]
                    finished = False
                    try:
                        self.assertEqual(ready["foreground"], app_group)
                        self.assertEqual(os.tcgetpgrp(session.master), app_group)
                        self.assertNotEqual(app_group, shell_group)
                        session.active = session.sample("app foreground")
                        self.assertFalse(session.active[0] & termios.IXON)
                        start = len(session.output)
                        suspended_at = send(session, b"\x1a", "Ctrl-Z")
                        await session.wait_output(b"Stopped", start=start)
                        await session.wait_output(_PROMPT, start=start)
                        self.assertIn(EXIT_SCREEN, session.output[start:])
                        self.assertEqual(os.tcgetpgrp(session.master), shell_group)
                        self.assertEqual(session.sample("stopped, bash foreground"), expected)
                        suspend_verified_at = session.timeline[-1]["monotonic"]

                        start = len(session.output)
                        send(session, b"bg\r", "background continue")
                        await session.wait_output(_PROMPT, start=start)
                        await peer.status({"extruder": {"temperature": 77}}, 2)
                        session.send(b"printf '__BASH_STILL_FOREGROUND__\\n'\r")
                        await session.wait_output(b"\r\n__BASH_STILL_FOREGROUND__\r\n", start=start)
                        self.assertEqual(os.tcgetpgrp(session.master), shell_group)
                        self.assertEqual(session.sample("background, bash foreground"), expected)
                        assert_quiet_background(session.output[start:])

                        start = len(session.output)
                        send(session, b"fg\r", "foreground continue")
                        await session.wait_output(_SCAFFOLD, start=start)
                        self.assertIn(ENTER_SCREEN, session.output[start:])
                        self.assertEqual(os.tcgetpgrp(session.master), app_group)
                        self.assertFalse(session.sample("resumed, app foreground")[0] & termios.IXON)
                        await until(lambda: event(trace, "telemetry", value=77))
                        start = len(session.output)
                        quit_at = send(session, b"q", "quit the resumed app")
                        await session.wait_output(_PROMPT, start=start)
                        await asyncio.wait_for(peer.closed.wait(), 5)
                        returned = await until(lambda: event(trace, "app-return"))
                        finished = True
                        self.assertEqual(returned["code"], 0)
                        self.assertEqual(returned["remaining_threads"], [])
                        self.assertEqual(os.tcgetpgrp(session.master), shell_group)
                        self.assertEqual(session.sample("quit, bash foreground"), expected)
                        self.assertTrue(all(paste_mode not in session.output for paste_mode in _PASTE_MODES))
                        self.assertEqual(peer.connections, 1)
                        peer.assert_read_only(self)

                        session.send(b"exit\r")
                        self.assertEqual(await session.finish(), 0)
                        self.assertEqual(session.raw_after, expected)
                        session.evidence("bash-job-control", peer, shell_group=shell_group,
                                         app_group=app_group, child_receipts=receipts(trace),
                                         background_workbench_bytes=0,
                                         ctrl_z_to_verified_modes_s=suspend_verified_at - suspended_at,
                                         q_to_app_return_s=returned["monotonic"] - quit_at,
                                         app_exit_status=returned["code"],
                                         websocket_close_code=peer.socket.close_code)
                    finally:
                        if not finished:
                            with suppress(ProcessLookupError):
                                os.killpg(app_group, signal.SIGKILL)

    @unittest.skipUnless(shutil.which("bash"), "requires Bash job control")
    async def test_background_signal_leaves_distinct_shell_modes_untouched(self):
        peer = ShellPeer()
        with tempfile.TemporaryDirectory(prefix="phaseglass-bg-") as directory:
            path = Path(directory)
            trace = path / "receipt.jsonl"
            async with moonraker(peer, process_request=peer.upgrade) as url:
                async with terminal(url, command=_BASH) as session:
                    await session.wait_output(_PROMPT)
                    initial = session.sample("initial shell modes")
                    start = len(session.output)
                    session.send(shlex.join(command(url, "job", path / "unused", trace)).encode() + b"\r")
                    await session.wait_output(_SCAFFOLD, start=start)
                    await until(lambda: event(trace, "draw-ready"))
                    app_group = event(trace, "child-entry")["group"]
                    finished = False
                    try:
                        session.active = session.sample("foreground app")
                        start = len(session.output)
                        send(session, b"\x1a", "Ctrl-Z")
                        await session.wait_output(b"Stopped", start=start)
                        await session.wait_output(_PROMPT, start=start)
                        self.assertEqual(session.attrs(), initial)
                        start = len(session.output)
                        session.send(b"stty -ixon; printf '__DIFFERENT_SHELL_MODE__\\n'\r")
                        await session.wait_output(b"\r\n__DIFFERENT_SHELL_MODE__\r\n", start=start)
                        await session.wait_output(_PROMPT, start=start)
                        changed = session.sample("distinct shell modes")
                        self.assertEqual(changed[0], initial[0] & ~termios.IXON)
                        self.assertNotEqual(changed, initial)
                        start = len(session.output)
                        send(session, b"bg\r", "background continue")
                        await session.wait_output(_PROMPT, start=start)
                        self.assertEqual(os.tcgetpgrp(session.master), session.pid)
                        signaled_at = monotonic()
                        session.timeline.append({"stage": "background signal", "value": "SIGTERM",
                                                 "monotonic": signaled_at})
                        os.killpg(app_group, signal.SIGTERM)
                        returned = await until(lambda: event(trace, "app-return"))
                        finished = True
                        self.assertEqual(returned["code"], 143)
                        self.assertEqual(returned["remaining_threads"], [])
                        self.assertEqual(session.sample("background shutdown returned"), changed)
                        assert_quiet_background(session.drain()[start:])
                        # Pass a full would-be watchdog interval before inspecting
                        # ownership and attributes again. Keep Bash foreground.
                        await asyncio.sleep(1.1)
                        self.assertEqual(os.tcgetpgrp(session.master), session.pid)
                        self.assertEqual(session.sample("after watchdog interval"), changed)
                        await asyncio.wait_for(peer.closed.wait(), 5)
                        peer.assert_read_only(self)
                        session.send(b"stty ixon; exit\r")
                        self.assertEqual(await session.finish(), 0)
                        self.assertEqual(session.raw_after, initial)
                        session.evidence("bash-background-signal", peer, app_group=app_group,
                                         app_exit_status=returned["code"],
                                         app_signal_to_return_s=returned["monotonic"] - signaled_at,
                                         app_background_modes=repr(changed), child_receipts=receipts(trace),
                                         websocket_close_code=peer.socket.close_code)
                    finally:
                        if not finished:
                            with suppress(ProcessLookupError):
                                os.killpg(app_group, signal.SIGKILL)


class WorkbenchShellPressureNegativeTests(unittest.TestCase):
    def test_harness_rejects_missing_signal_status_mismatched_attrs_and_late_exit(self):
        assert_forced_shutdown(143, signal.SIGTERM, 1.0, True)
        for status, elapsed, exact, diagnostic in (
            (-signal.SIGTERM, 1.0, True, "missing signal"),
            (143, 1.0, False, "not restored"),
            (143, _EXIT_LIMIT + .01, True, "outside grace"),
        ):
            with self.subTest(status=status, elapsed=elapsed, exact=exact):
                with self.assertRaisesRegex(AssertionError, diagnostic):
                    assert_forced_shutdown(status, signal.SIGTERM, elapsed, exact)

    def test_harness_rejects_background_screen_output_and_unexpected_actuation(self):
        assert_quiet_background(b"bash-prompt")
        for output in (_SCAFFOLD, ENTER_SCREEN, EXIT_SCREEN, *_PASTE_MODES):
            with self.subTest(output=output):
                with self.assertRaisesRegex(AssertionError, "background shell"):
                    assert_quiet_background(b"bash-prompt" + output)
        peer = ShellPeer()
        peer.receipts = [{"method": "printer.gcode.script", "params": {}}]
        with self.assertRaisesRegex(AssertionError, "printer.gcode.script"):
            peer.assert_read_only(self)
