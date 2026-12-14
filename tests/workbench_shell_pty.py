"""Supervised Linux controlling-PTY and loopback fixtures for Stage 3."""

import ast
import asyncio
import errno
import fcntl
import json
import os
import platform
import pty
import signal
import struct
import subprocess
import sys
import termios
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from .mock_moonraker import respond


ENTER_SCREEN = b"\x1b[?1049h"
EXIT_SCREEN = b"\x1b[?1049l"
SUPERVISOR = Path(__file__).with_name("pty_session_owner.py")
REPOSITORY = Path(__file__).resolve().parents[1]
WAIT = 5.0

PROGRAM = """
import builtins, os, sys
from unittest.mock import patch

url, mode, stdin, stdout = sys.argv[1:]
if stdin == 'pipe':
    fd = os.open(os.devnull, os.O_RDONLY)
    os.dup2(fd, 0)
    os.close(fd)
if stdout == 'pipe':
    fd = os.open(os.devnull, os.O_WRONLY)
    os.dup2(fd, 1)
    os.close(fd)

if mode == 'missing_curses':
    prior = builtins.__import__
    def imports(name, *args, **kwargs):
        if name in ('curses', '_curses'):
            raise ImportError('synthetic private import details')
        return prior(name, *args, **kwargs)
    builtins.__import__ = imports

from klipipe.workbench import app

if mode == 'partial_init':
    import curses, termios
    original = curses.initscr
    def init_and_fail(*args, **kwargs):
        original(*args, **kwargs)
        attrs = termios.tcgetattr(0)
        attrs[0] &= ~termios.IXON
        attrs[3] &= ~termios.ICANON
        termios.tcsetattr(0, termios.TCSANOW, attrs)
        os.write(2, ("FIXTURE_PARTIAL " + repr(termios.tcgetattr(0)) + "\\n").encode())
        raise curses.error('synthetic private initialization details')
    with patch.object(curses, 'initscr', init_and_fail):
        raise SystemExit(app.run(url))

if mode == 'worker_failure':
    class BrokenObserver:
        def __init__(self, *args, **kwargs):
            pass
        async def run(self):
            raise RuntimeError('synthetic private worker details')
        def stop(self):
            pass
    with patch.object(app, 'ObserverTransport', BrokenObserver):
        raise SystemExit(app.run(url))

if mode == 'draw_failure':
    drawn = False
    def draw(screen, snapshot):
        global drawn
        if drawn and snapshot.baseline_received:
            raise RuntimeError('synthetic private draw details')
        screen.addstr(0, 0, 'SYNTHETIC DRAW')
        drawn = True
    raise SystemExit(app.run(url, draw=draw))

if mode == 'resize':
    def draw(screen, snapshot):
        rows, cols = screen.getmaxyx()
        screen.clear()
        screen.addstr(0, 0, f'Fixture size {cols} x {rows}')
    raise SystemExit(app.run(url, draw=draw))

raise SystemExit(app.run(url))
"""


class ShellPeer:
    """Serve stock-shaped ready data and retain all requests for test evidence."""

    def __init__(self):
        self.receipts = []
        self.upgrades = 0
        self.connections = 0
        self.socket = None
        self.subscribed = asyncio.Event()
        self.closed = asyncio.Event()

    def upgrade(self, connection, request):
        self.upgrades += 1

    async def __call__(self, socket):
        self.connections += 1
        self.closed.clear()
        self.socket = socket
        try:
            async for frame in socket:
                request = json.loads(frame)
                self.receipts.append(request)
                method = request["method"]
                responses = {
                    "server.websocket.id": {"websocket_id": self.connections},
                    "server.info": {"klippy_state": "ready"},
                    "printer.info": {"software_version": "synthetic-klippy"},
                    "printer.objects.list": {"objects": ["extruder", "webhooks"]},
                    "printer.objects.subscribe": {"eventtime": 1, "status": {
                        "extruder": {"temperature": 22, "target": 0}, "webhooks": {"state": "ready"},
                    }},
                    "server.gcode_store": {"gcode_store": []},
                }
                await respond(socket, request, responses.get(method, {}))
                if method == "printer.objects.subscribe":
                    self.subscribed.set()
        finally:
            self.closed.set()

    async def status(self, values, eventtime):
        await self.socket.send(json.dumps({"jsonrpc": "2.0", "method": "notify_status_update",
                                           "params": [values, eventtime]}))

    def assert_read_only(self, test):
        approved = {"server.websocket.id", "server.info", "printer.info", "printer.objects.list",
                    "printer.objects.subscribe", "server.gcode_store"}
        for request in self.receipts:
            test.assertIn(request["method"], approved)
            if request["method"] == "printer.objects.subscribe":
                test.assertEqual(request["params"], {"objects": {
                    "extruder": ["temperature", "target", "power"], "webhooks": ["state", "state_message"],
                }})
            elif request["method"] == "server.gcode_store":
                test.assertEqual(request["params"], {"count": 128})
            else:
                test.assertEqual(request["params"], {})


class ShellPty:
    def __init__(self, process, master, slave, reports, first, term, width, height):
        self.process, self.master, self.slave = process, master, slave
        self.reports = reports
        self.pid = first["pid"]
        self.baseline = ast.literal_eval(first["initial_modes"])
        if first["foreground"] != self.pid:
            raise AssertionError("PTY test command lacks foreground ownership")
        self.term, self.width, self.height = term, width, height
        self.output = bytearray()
        self.timeline = []
        self.active = None
        self.after = None
        self.raw_after = None
        self.returncode = None
        self.stimulus_at = None
        self.restored_at = None
        self.exited_at = None
        self.fallback = False

    def attrs(self):
        return termios.tcgetattr(self.slave)

    def sample(self, label):
        observed = self.attrs()
        self.timeline.append({"stage": label, "monotonic": time.monotonic(), "attrs": repr(observed)})
        return observed

    def drain(self):
        while self.master is not None:
            try:
                data = os.read(self.master, 65536)
            except BlockingIOError:
                break
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                break
            if not data:
                break
            self.output.extend(data)
        return bytes(self.output)

    async def wait_output(self, marker, timeout=WAIT, *, start=0):
        deadline = time.monotonic() + timeout
        while marker not in self.drain()[start:]:
            if self.master is None or time.monotonic() >= deadline or self.process.returncode is not None:
                raise AssertionError(f"{marker!r} absent from PTY output {bytes(self.output[-400:])!r}")
            await asyncio.sleep(.005)
        return bytes(self.output)

    def mark(self, stimulus):
        self.stimulus_at = time.monotonic()
        self.timeline.append({"stage": "stimulus", "monotonic": self.stimulus_at, "value": stimulus})

    def send(self, data):
        if self.master is None:
            raise RuntimeError("PTY master is closed")
        if os.write(self.master, data) != len(data):
            raise AssertionError("PTY input was partially written")

    def resize(self, width, height):
        set_size(self.slave, width, height)
        self.timeline.append({"stage": "resize", "monotonic": time.monotonic(), "size": [width, height]})

    def kill(self, signum):
        self.mark(signal.Signals(signum).name)
        os.kill(self.pid, signum)

    def close_master(self):
        fd, self.master = self.master, None
        if fd is not None:
            os.close(fd)

    async def reap_darwin_pressure_owner(self):
        # The foreground command has exited and the owner has read its modes.
        # Darwin can wait for tty output before revoking the controlling terminal.
        directory = os.getenv("KLIP_WORKBENCH_SHELL_EVIDENCE")
        base = Path(directory) if directory else None
        identity = {}
        if base is not None:
            base.mkdir(parents=True, exist_ok=True)
            commit, tree = subprocess.check_output(
                ["git", "rev-parse", "HEAD", "HEAD^{tree}"], cwd=REPOSITORY, text=True,
            ).splitlines()
            identity = {"candidate": commit, "tree": tree, "supplemental": True}
            with (base / f"foreground-before-teardown-{self.pid}.json").open("x", encoding="utf-8") as receipt:
                json.dump({
                    **identity,
                    "foreground_exit_observed": self.exited_at,
                    "signal_or_quit_at": self.stimulus_at,
                    "restoration_observed": self.restored_at,
                    "returncode": self.returncode,
                    "raw": repr(self.raw_after),
                    "settled": repr(self.after),
                    "baseline": repr(self.baseline),
                    "settled_exact": self.after == self.baseline,
                    "output_reader_withheld": True,
                    "transcript_bytes": len(self.output),
                }, receipt)
        start = time.monotonic()
        teardown = {
            **identity, "drain_started_at": start, "discarded_bytes": 0,
            "master_closure": "retained-for-fixture-cleanup",
            "supervisor_reaped_at": None, "supervisor_status": None,
        }
        try:
            while self.master is not None and self.process.returncode is None and time.monotonic() - start < .5:
                try:
                    data = os.read(self.master, 65536)
                    if not data:
                        break
                    teardown["discarded_bytes"] += len(data)
                except BlockingIOError:
                    pass
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    break
                await asyncio.sleep(.005)
            teardown["drain_finished_at"] = time.monotonic()
            if self.process.returncode is None and self.master is not None:
                teardown["master_close_started_at"] = time.monotonic()
                teardown["master_closure"] = "close-attempt-failed"
                self.close_master()
                teardown["master_close_finished_at"] = time.monotonic()
                teardown["master_closure"] = "closed-for-reap"
            elif self.master is None:
                teardown["master_closure"] = "already-closed"
            result = await asyncio.wait_for(self.process.wait(), max(0, start + 2 - time.monotonic()))
            teardown.update(supervisor_reaped_at=time.monotonic(), supervisor_status=result)
            if result != self.returncode:
                raise AssertionError("PTY session owner exited differently from its foreground receipt")
        except BaseException as error:
            teardown["error"] = type(error).__name__
            raise
        finally:
            teardown.setdefault("drain_finished_at", time.monotonic())
            teardown["drain_elapsed_seconds"] = teardown["drain_finished_at"] - start
            if base is not None:
                with (base / f"supervisor-teardown-{self.pid}.json").open("x", encoding="utf-8") as receipt:
                    json.dump(teardown, receipt)

    async def finish(self, read=True, timeout=WAIT):
        if self.returncode is not None:
            return self.returncode
        deadline = time.monotonic() + timeout
        reported = asyncio.create_task(self.reports.readline())
        try:
            while not reported.done():
                if read:
                    self.drain()
                if self.stimulus_at is not None and self.restored_at is None:
                    with suppress(termios.error):
                        if self.attrs() == self.baseline:
                            self.restored_at = time.monotonic()
                if time.monotonic() >= deadline:
                    raise TimeoutError("foreground PTY command exceeded its exit deadline")
                await asyncio.sleep(.005)
            report = json.loads(reported.result())
            self.exited_at = time.monotonic()
            self.returncode = report["returncode"]
            self.raw_after = ast.literal_eval(report["raw_modes"])
            self.after = ast.literal_eval(report["modes"])
            if self.stimulus_at is not None and self.restored_at is None and self.after == self.baseline:
                self.restored_at = self.exited_at
            if sys.platform == "darwin" and not read:
                await self.reap_darwin_pressure_owner()
            else:
                if read:
                    self.drain()
                await asyncio.wait_for(self.process.wait(), max(.01, deadline - time.monotonic()))
            return self.returncode
        finally:
            if not reported.done():
                reported.cancel()
                with suppress(asyncio.CancelledError):
                    await reported

    def evidence(self, name, peer=None, **extra):
        directory = os.getenv("KLIP_WORKBENCH_SHELL_EVIDENCE")
        if not directory:
            return
        base = Path(directory)
        base.mkdir(parents=True, exist_ok=True)
        elapsed = lambda measured: (None if measured is None or self.stimulus_at is None
                                    else round(measured - self.stimulus_at, 6))
        head, tree = subprocess.check_output(["git", "rev-parse", "HEAD", "HEAD^{tree}"],
                                             cwd=REPOSITORY, text=True).splitlines()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain=v1"], cwd=REPOSITORY))
        data = {
            "candidate": head, "tree": tree, "checkout_dirty": dirty,
            "python": platform.python_version(), "python_implementation": platform.python_implementation(),
            "platform": platform.system(),
            "architecture": platform.machine(), "term": self.term,
            "dimensions": [self.width, self.height], "baseline_modes": repr(self.baseline),
            "active_modes": repr(self.active), "actual_modes_before_cleanup": repr(self.raw_after),
            "post_exit_exact": self.raw_after == self.baseline, "exit_status": self.returncode,
            "signal_to_restore_s": elapsed(self.restored_at), "signal_to_exit_s": elapsed(self.exited_at),
            "alternate_screen_entered": ENTER_SCREEN in self.output,
            "alternate_screen_departure_observed": EXIT_SCREEN in self.output,
            "fallback_used": self.fallback, "timeline": self.timeline,
        }
        if peer is not None:
            data.update(method_receipts=peer.receipts, tcp_upgrades=peer.upgrades,
                        connections=peer.connections, socket_closed=peer.closed.is_set())
        data.update(extra)
        (base / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n")
        (base / f"{name}.pty").write_bytes(self.output)


def set_size(fd, width, height):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", height, width, 0, 0))


@asynccontextmanager
async def terminal(url, *, width=80, height=24, mode="normal", term="xterm-256color",
                   stdin_tty=True, stdout_tty=True, command=None, evidence_name=None, peer=None):
    env = os.environ.copy()
    for name in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "TERM", "COLUMNS", "LINES"):
        env.pop(name, None)
    if term is not None:
        env["TERM"] = term
    # Honor the caller's import environment. Installed qualification starts
    # with PYTHONPATH unset and must exercise the installed runtime in children.
    env["PYTHONUNBUFFERED"] = "1"
    master = slave = reader_fd = writer_fd = read_pipe = None
    process = session = report_transport = None
    try:
        master, slave = pty.openpty()
        reader_fd, writer_fd = os.pipe()
        read_pipe = os.fdopen(reader_fd, "rb", buffering=0)
        reader_fd = None
        os.set_blocking(master, False)
        set_size(slave, width, height)
        baseline = termios.tcgetattr(slave)
        baseline[0] |= termios.IXON
        baseline[3] |= termios.ICANON | termios.ISIG | termios.ECHO
        baseline[6][termios.VINTR] = b"\x03"
        baseline[6][termios.VQUIT] = b"\x1c"
        baseline[6][termios.VSUSP] = b"\x1a"
        baseline[6][termios.VSTART] = b"\x11"
        baseline[6][termios.VSTOP] = b"\x13"
        baseline[6][termios.VERASE] = b"\x08"
        termios.tcsetattr(slave, termios.TCSANOW, baseline)
        reports = asyncio.StreamReader()
        report_transport, _ = await asyncio.get_running_loop().connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(reports), read_pipe,
        )
        launch = command or (sys.executable, "-c", PROGRAM, url, mode,
                             "tty" if stdin_tty else "pipe", "tty" if stdout_tty else "pipe")
        process = await asyncio.create_subprocess_exec(sys.executable, SUPERVISOR, str(writer_fd), *launch,
                                                        stdin=slave, stdout=slave, stderr=slave,
                                                        start_new_session=True, env=env, pass_fds=(writer_fd,))
        os.close(writer_fd)
        writer_fd = None
        first = json.loads(await asyncio.wait_for(reports.readline(), WAIT))
        session = ShellPty(process, master, slave, reports, first, term, width, height)
        master = None  # ShellPty now owns the master descriptor.
        yield session
    finally:
        try:
            if writer_fd is not None:
                os.close(writer_fd)
            if process is not None and process.returncode is None:
                if session is not None:
                    session.fallback = True
                    with suppress(termios.error):
                        session.sample("before_fixture_kill")
                    with suppress(ProcessLookupError):
                        os.killpg(session.pid, signal.SIGKILL)
                    if session.returncode is None:
                        with suppress(TimeoutError, ValueError):
                            await session.finish(timeout=2)
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
                    await asyncio.wait_for(process.wait(), 2)
            if session is not None and evidence_name:
                session.evidence(evidence_name, peer=peer)
        finally:
            try:
                if report_transport is not None:
                    report_transport.close()
                elif read_pipe is not None:
                    read_pipe.close()
                elif reader_fd is not None:
                    os.close(reader_fd)
            finally:
                try:
                    if session is not None:
                        session.close_master()
                    elif master is not None:
                        os.close(master)
                finally:
                    if slave is not None:
                        os.close(slave)
