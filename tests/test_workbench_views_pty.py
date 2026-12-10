"""Curses-write trust and unread-terminal qualification of the integrated views."""

import asyncio
import os
from pathlib import Path
import platform
import random
import signal
import string
import sys
import tempfile
import termios
from time import monotonic
import unicodedata
import unittest

from .mock_moonraker import moonraker
from .test_workbench_shell_pressure import blocking_write, event, receipts, until
from .workbench_shell_pty import EXIT_SCREEN, terminal
from .workbench_views_peer import CONTROLS, SECRET, ViewsPeer


def launch(url, trace, fps, mode):
    return (sys.executable, "-m", "tests.workbench_views_child", url, str(trace), str(fps), mode)


def keep_trace(path, name):
    directory = os.environ.get("KLIP_WORKBENCH_SHELL_EVIDENCE")
    if directory and path.exists():
        destination = Path(directory)
        destination.mkdir(exist_ok=True, parents=True)
        (destination / f"{name}.jsonl").write_bytes(path.read_bytes())


@unittest.skipUnless(sys.platform == "linux", "requires the Linux controlling PTY fixture")
class WorkbenchViewsPtyTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_renderer_masks_and_escapes_peer_values_at_curses(self):
        name = "production-renderer-trust"
        peer = ViewsPeer(count=7, extra=True, hostile=True)
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "trusted-writes"
            try:
                async with moonraker(peer, process_request=peer.upgrade) as url:
                    async with terminal(url, width=160, height=48, command=launch(url, trace, 5, "trust"),
                                        evidence_name=name, peer=peer) as session:
                        await session.wait_output(b"PHASEGLASS")
                        await peer.ready()
                        self.assertTrue(peer.auth_seen)
                        session.active = session.sample("active")
                        self.assertFalse(session.active[0] & termios.IXON)
                        await session.wait_output(b"connected")
                        session.send(b"j")
                        await session.wait_output(b"JOB")
                        await session.wait_output(rb"\x1b[6n")
                        for width, height in ((120, 36), (80, 24), (40, 20), (32, 16), (31, 15), (23, 9), (160, 48)):
                            session.resize(width, height)
                            await peer.update({"print_stats": {"info": ["malformed"]}})
                            await asyncio.sleep(.22)
                            session.drain()
                            session.send(b"t")
                        session.send(b"o")
                        await session.wait_output(b"METADATA ONLY")
                        session.send(b"v")
                        await session.wait_output(b"TEXT DISCLOSED")
                        for _ in range(2):
                            await peer.traffic("event-fixture " + CONTROLS + " " + SECRET)
                            await asyncio.sleep(.22)
                        await session.wait_output(b"event-fixture")
                        await session.wait_output(br"[redacted]")
                        session.mark("q")
                        session.send(b"q")
                        self.assertEqual(await session.finish(), 0)
                        self.assertEqual(session.raw_after, session.baseline)
                        self.assertIn(EXIT_SCREEN, session.output)
                        await asyncio.wait_for(peer.closed.wait(), 3)
                        peer.assert_read_only(self)
                        writes = [row["text"] for row in receipts(trace) if row["event"] == "addstr"]
                        self.assertGreater(len(writes), 100)
                        self.assertTrue(any(r"\x1b[6n" in line for line in writes))
                        self.assertTrue(any(r"\u202e" in line for line in writes))
                        self.assertTrue(any("fixture界e\u0301" in line for line in writes))
                        self.assertTrue(any("[redacted]" in line for line in writes))
                        self.assertFalse(any(SECRET[:12] in line for line in writes))
                        self.assertFalse(any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
                                             for line in writes for c in line))
                        for fragment in (b"\x1b]71;SYNTHETIC", b"\x1bPSYNTHETIC", SECRET[:12].encode()):
                            self.assertNotIn(fragment, session.output)
                        frames = [row["monotonic"] for row in receipts(trace) if row["event"] == "refresh-start"]
                        self.assertTrue(all(after - before >= .194 for before, after in zip(frames, frames[1:])))
            finally:
                keep_trace(trace, name)

    @unittest.skipUnless(platform.machine() == "x86_64",
                         "requires Linux x86-64 syscall accounting")
    async def test_production_curses_refresh_stall_restores_with_independent_observer(self):
        name = "production-renderer-permanent-pressure"
        peer = ViewsPeer(count=33, extra=True)
        rng = random.Random(12737)
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / "pressure"
            try:
                async with moonraker(peer, process_request=peer.upgrade) as url:
                    async with terminal(url, width=160, height=48,
                                        command=launch(url, trace, 60, "rates")) as session:
                        await session.wait_output(b"PHASEGLASS")
                        await peer.ready()
                        session.active = session.sample("active")
                        session.send(b"o")
                        await session.wait_output(b"METADATA ONLY")
                        session.send(b"v")
                        await session.wait_output(b"TEXT DISCLOSED")
                        blocked = None
                        try:
                            for _ in range(50):
                                for _ in range(34):
                                    await peer.traffic("".join(rng.choices(string.ascii_letters + string.digits,
                                                                        k=136)))
                                await asyncio.sleep(.11)
                                blocked = blocking_write(session.pid)
                                if blocked:
                                    break
                            self.assertIsNotNone(blocked, "production curses refresh did not block")
                            starts = [row for row in receipts(trace) if row["event"] == "refresh-start"]
                            self.assertGreater(len(starts), 1)
                            self.assertEqual(receipts(trace)[-1], starts[-1])
                            self.assertTrue(all(after["monotonic"] - before["monotonic"] >= .095
                                                for before, after in zip(starts, starts[1:])))
                            blocked_time = monotonic()
                            for number in range(3):
                                await peer.update({"extruder": {"temperature": 90 + number}})
                                await until(lambda: event(trace, "applied", eventtime=peer.time), timeout=2)
                            self.assertIsNotNone(blocking_write(session.pid))
                            session.kill(signal.SIGTERM)
                            self.assertEqual(await session.finish(read=False, timeout=2.5), 143)
                            self.assertEqual(session.raw_after, session.baseline)
                            self.assertFalse(session.fallback)
                            self.assertNotIn(EXIT_SCREEN, session.output)
                            elapsed = session.exited_at - session.stimulus_at
                            self.assertGreaterEqual(elapsed, .75)
                            self.assertLessEqual(elapsed, 2.5)
                            await asyncio.wait_for(peer.closed.wait(), 3)
                            self.assertEqual(peer.closure, 1006)
                            peer.assert_read_only(self)
                        finally:
                            session.evidence(name, peer=peer, blocked_syscall=blocked,
                                             visible_departure_during_block="unobservable with reader paused",
                                             blocked_monotonic=locals().get("blocked_time"),
                                             last_eventtime=peer.time, socket_close_code=peer.closure)
            finally:
                keep_trace(trace, name)
