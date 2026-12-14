"""Exercise ordinary full-screen shutdown using a real controlling PTY."""

import asyncio
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest

from websockets.asyncio.server import ServerConnection

from .mock_moonraker import moonraker
from .pty_session_owner import restored_terminal_modes
from .test_workbench_shell_pressure import event, until
from .workbench_shell_pty import EXIT_SCREEN, ShellPeer, terminal


_CEILING = 2.5
_INSTRUMENT = """
from concurrent.futures import ThreadPoolExecutor
import json
import sys
import threading
import time
from klipipe.workbench._terminal import Terminal
from klipipe.workbench._worker import ObserverWorker
from klipipe.workbench.launcher import main

url, trace, stall = sys.argv[1:]

def record(event, **fields):
    with open(trace, "a", encoding="utf-8") as log:
        log.write(json.dumps({"event": event, "monotonic": time.monotonic(), **fields}) + "\\n")

original = ObserverWorker._run
def block_executor():
    record("executor-stalled")
    threading.Event().wait()

def run(worker):
    record("worker-start")
    try:
        original(worker)
        if stall == "stall":
            record("worker-stalled", outcome=getattr(worker.outcome, "value", None))
            # CPython interpreter shutdown joins registered executor threads.
            # Returning status 3 alone can't bound this process.
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(block_executor).result()
    finally:
        record("worker-return", done=worker.done, outcome=getattr(worker.outcome, "value", None),
               failure=worker.failure)

restore = Terminal.restore
def observe_restore(terminal):
    record("terminal-restore", owns_modes=terminal.owns_modes)
    return restore(terminal)

release = Terminal.release
def observe_release(terminal):
    result = release(terminal)
    record("terminal-release", owns_modes=terminal.owns_modes, result=result)
    return result

ObserverWorker._run = run
Terminal.restore = observe_restore
Terminal.release = observe_release
status = main(["--url", url])
record("launcher-return", status=status, observer_threads=[
    th.name for th in threading.enumerate() if th.name == "workbench-observer"])
raise SystemExit(status)
"""


class _HoldCloseReply(ServerConnection):
    """Receive the client's actual close frame without delivering an acknowledgement."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.close_reply_held = asyncio.Event()
        self.held_reply_bytes = 0
        self.close_received_at = None

    def send_data(self):
        if self.protocol.close_rcvd is None:
            super().send_data()
            return
        # Hold both the close acknowledgement and queued half-close output.
        # The client must resolve unresponsive closure on its own deadline.
        output = self.protocol.data_to_send()
        if output:
            self.held_reply_bytes += sum(map(len, output))
            if self.close_received_at is None:
                self.close_received_at = self.loop.time()
            self.close_reply_held.set()


def _worker_receipts(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


class WorkbenchShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def quit_case(self, name, *, hold_close=False, during_signal=None, stall_worker=False,
                        expected_status=0):
        peer = ShellPeer()
        connection = _HoldCloseReply if hold_close else ServerConnection
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "worker.jsonl"
            async with moonraker(peer, process_request=peer.upgrade, create_connection=connection) as url:
                command = (sys.executable, "-c", _INSTRUMENT, url, str(trace),
                           "stall" if stall_worker else "run")
                async with terminal(url, width=120, height=36, command=command,
                                    evidence_name=name + "-fixture", peer=peer) as session:
                    await session.wait_output(b"Klippy: ready")
                    await asyncio.wait_for(peer.subscribed.wait(), 2.5)
                    session.active = session.sample("foreground")
                    start = len(session.drain())
                    session.mark("ordinary-q")
                    session.send(b"q")
                    signalled_at = None
                    before_signal = None
                    release_output_size = None
                    if hold_close:
                        loop = asyncio.get_running_loop()
                        drain = sys.platform == "darwin"
                        if drain:
                            # A full output queue can block curses before it reads q.
                            loop.add_reader(session.master, session.drain)
                        try:
                            await asyncio.wait_for(peer.socket.close_reply_held.wait(), .75)
                        finally:
                            if drain:
                                loop.remove_reader(session.master)
                    if stall_worker:
                        await session.wait_output(EXIT_SCREEN, timeout=.75, start=start)
                        await until(lambda: event(trace, "terminal-release"), timeout=.75)
                        release_output_size = len(session.drain())
                    if during_signal is not None:
                        await session.wait_output(EXIT_SCREEN, timeout=.75, start=start)
                        await until(lambda: event(trace, "terminal-release"), timeout=.75)
                        before_signal = restored_terminal_modes(session.slave, session.baseline)
                        signalled_at = asyncio.get_running_loop().time()
                        os.kill(session.pid, during_signal)
                    status = await session.finish(timeout=_CEILING)
                    await asyncio.wait_for(peer.closed.wait(), 1.0)
                    records = _worker_receipts(trace)
                    session.evidence(
                        name, peer, worker_events=records, close_reply_held=hold_close,
                        held_reply_bytes=getattr(peer.socket, "held_reply_bytes", 0),
                        close_frame_received_at=getattr(peer.socket, "close_received_at", None),
                        close_frame_code=getattr(peer.socket.protocol.close_rcvd, "code", None),
                        exact_modes_after_exit=session.after == session.baseline,
                        pre_signal_modes=(None if before_signal is None else repr(before_signal)),
                        post_release_output_bytes=(None if release_output_size is None
                                                   else len(session.output) - release_output_size),
                        signal_during_join=getattr(during_signal, "name", None),
                        signal_during_join_to_exit_s=(None if signalled_at is None
                                                     else session.exited_at - signalled_at),
                    )
                    self.assertEqual(status, expected_status)
                    # The session owner records raw modes and, on Darwin
                    # only, settles a lone PENDIN using a read-only ioctl.
                    self.assertEqual(session.after, session.baseline)
                    self.assertFalse(session.fallback)
                    self.assertIn(EXIT_SCREEN, session.output[start:])
                    self.assertNotEqual(session.active, session.baseline)
                    self.assertIsNotNone(session.restored_at)
                    self.assertLess(session.exited_at - session.stimulus_at, _CEILING)
                    self.assertLess(session.restored_at - session.stimulus_at, .75)
                    self.assertEqual(peer.connections, 1)
                    self.assertEqual(peer.socket.protocol.close_rcvd.code, 1000)
                    peer.assert_read_only(self)
                    if hold_close:
                        self.assertGreater(peer.socket.held_reply_bytes, 0)
                    releases = [row for row in records if row["event"] == "terminal-release"]
                    self.assertEqual(len(releases), 1)
                    self.assertFalse(releases[0]["owns_modes"])
                    self.assertTrue(releases[0]["result"])
                    restores = [row for row in records if row["event"] == "terminal-restore"]
                    self.assertTrue(restores)
                    for observation in restores:
                        self.assertTrue(observation["owns_modes"])
                        self.assertLess(observation["monotonic"], releases[0]["monotonic"])
                    self.assertEqual(sum(row["event"] == "worker-start" for row in records), 1)
                    finished = event(trace, "worker-return")
                    returned = event(trace, "launcher-return")
                    if stall_worker:
                        self.assertIsNone(finished)
                        self.assertEqual(event(trace, "worker-stalled")["outcome"], "stopped")
                        self.assertIsNotNone(event(trace, "executor-stalled"))
                        self.assertIsNone(returned)
                        self.assertEqual(len(session.output), release_output_size)
                    elif during_signal is None:
                        self.assertEqual(finished["outcome"], "stopped")
                        self.assertTrue(finished["done"])
                        self.assertIsNone(finished["failure"])
                        self.assertEqual(returned["observer_threads"], [])
                        if hold_close:
                            self.assertLess(releases[0]["monotonic"], finished["monotonic"])
                    if during_signal is not None:
                        self.assertEqual(before_signal[1], session.baseline)
                        self.assertLess(session.exited_at - signalled_at, 1.25)

    async def test_responsive_peer_quit_restores_terminal_and_joins_worker(self):
        await self.quit_case("f001-responsive-q")

    async def test_held_close_reply_quit_succeeds_with_joined_worker(self):
        await self.quit_case("f001-held-close-q", hold_close=True)

    async def test_signal_during_ordinary_shutdown_preserves_exit_status(self):
        await self.quit_case("f001-sigterm-during-q", hold_close=True,
                             during_signal=signal.SIGTERM, expected_status=143)

    async def test_noncooperative_worker_times_out_after_terminal_release(self):
        await self.quit_case("f001-stalled-worker", stall_worker=True, expected_status=3)
