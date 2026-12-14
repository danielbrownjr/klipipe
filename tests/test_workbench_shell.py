"""Synthetic startup and terminal-ownership tests for the PHASEGLASS shell."""

import ast
import asyncio
import re
import signal
import sys
import termios
import unittest

from .mock_moonraker import moonraker
from .workbench_shell_pty import ENTER_SCREEN, EXIT_SCREEN, WAIT, ShellPeer, terminal


def shell_peer():
    peer = ShellPeer()
    return peer, moonraker(peer, process_request=peer.upgrade)


class WorkbenchShellTests(unittest.IsolatedAsyncioTestCase):
    def assert_restored(self, session, code):
        self.assertEqual(session.returncode, code)
        self.assertEqual(session.raw_after, session.baseline, "kernel modes differ from baseline")
        self.assertFalse(session.fallback)

    async def assert_connected(self, session, peer):
        await session.wait_output(b"Link: ")
        await session.wait_output(b"Klippy: ")
        await asyncio.wait_for(peer.subscribed.wait(), WAIT)
        # Curses can write only the changed text on a refresh.
        await session.wait_output(b"ready")
        self.assertEqual(peer.connections, 1)
        active = session.active = session.sample("active")
        self.assertFalse(active[0] & termios.IXON)
        self.assertFalse(active[3] & termios.ICANON)
        self.assertTrue(active[3] & termios.ISIG)

    async def assert_clean_disconnect(self, peer, session):
        await asyncio.wait_for(peer.closed.wait(), WAIT)
        self.assertIn(ENTER_SCREEN, session.output)
        self.assertIn(EXIT_SCREEN, session.output)
        self.assertNotIn(b"\x1b[?2004h", session.output)
        self.assertNotIn(b"\x1b[?2004l", session.output)
        peer.assert_read_only(self)

    async def exercise_startup_failure(self, name, diagnostic, **options):
        peer, server = shell_peer()
        async with server as url, terminal(url, evidence_name=name, peer=peer, **options) as session:
            await session.finish()
            self.assert_restored(session, 2)
            self.assertIn(diagnostic, session.output.lower())
            self.assertNotIn(b"synthetic private", session.output)
            self.assertNotIn(b"Traceback", session.output)
            self.assertEqual(peer.upgrades, 0)
            self.assertEqual(peer.receipts, [])
            if options.get("mode") == "partial_init":
                receipt = re.search(rb"FIXTURE_PARTIAL (\[[^\r\n]+\])", session.output)
                self.assertIsNotNone(receipt, "fixture did not change terminal modes during initialization")
                session.active = ast.literal_eval(receipt.group(1).decode())
                self.assertNotEqual(session.active, session.baseline)
                self.assertFalse(session.active[0] & termios.IXON)

    async def test_non_tty_stdin(self):
        await self.exercise_startup_failure("startup-non-tty-stdin", b"standard input", stdin_tty=False)

    async def test_non_tty_stdout(self):
        await self.exercise_startup_failure("startup-non-tty-stdout", b"standard output", stdout_tty=False)

    async def test_term_unset(self):
        await self.exercise_startup_failure("startup-term-unset", b"term", term=None)

    async def test_dumb_term(self):
        await self.exercise_startup_failure("startup-term-dumb", b"dumb", term="dumb")

    async def test_missing_curses(self):
        await self.exercise_startup_failure("startup-missing-curses", b"curses", mode="missing_curses")

    async def test_missing_terminfo(self):
        await self.exercise_startup_failure("startup-missing-terminfo", b"terminfo", term="klipipe-fixture-absent")

    async def test_partial_initialization_failure_restores_exact_modes(self):
        await self.exercise_startup_failure("startup-partial-initialization", b"initializ", mode="partial_init")

    async def test_undersized_cover_waits_for_resize_before_opening_peer(self):
        peer, server = shell_peer()
        async with server as url, terminal(url, width=30, height=14, evidence_name="startup-cover",
                                            peer=peer) as session:
            await session.wait_output(b"Resize to 31 x 15")
            self.assertEqual(peer.upgrades, 0)
            self.assertEqual(peer.receipts, [])
            session.resize(31, 15)
            await self.assert_connected(session, peer)
            session.mark("q")
            session.send(b"q")
            await session.finish()
            self.assert_restored(session, 0)
            await self.assert_clean_disconnect(peer, session)

    async def test_quit_restores_exact_modes_and_closes_worker_socket(self):
        peer, server = shell_peer()
        async with server as url, terminal(url, evidence_name="ordinary-quit", peer=peer) as session:
            await self.assert_connected(session, peer)
            session.mark("q")
            session.send(b"q")
            await session.finish()
            self.assert_restored(session, 0)
            await self.assert_clean_disconnect(peer, session)

    async def signal_case(self, name, signum, keys=None):
        peer, server = shell_peer()
        async with server as url, terminal(url, evidence_name=name, peer=peer) as session:
            await self.assert_connected(session, peer)
            if keys is None:
                session.kill(signum)
            else:
                session.mark(f"keyboard {keys.hex()} -> {signal.Signals(signum).name}")
                session.send(keys)
            await session.finish()
            self.assert_restored(session, 128 + signum)
            await self.assert_clean_disconnect(peer, session)

    async def test_sigint(self):
        await self.signal_case("ordinary-sigint", signal.SIGINT)

    async def test_keyboard_ctrl_c(self):
        await self.signal_case("ordinary-ctrl-c", signal.SIGINT, b"\x03")

    async def test_sigterm(self):
        await self.signal_case("ordinary-sigterm", signal.SIGTERM)

    async def test_sighup(self):
        await self.signal_case("ordinary-sighup", signal.SIGHUP)

    async def test_sigquit(self):
        await self.signal_case("ordinary-sigquit", signal.SIGQUIT)

    async def test_keyboard_ctrl_backslash(self):
        await self.signal_case("ordinary-ctrl-backslash", signal.SIGQUIT, b"\x1c")

    async def test_worker_failure_restores_exact_modes(self):
        peer, server = shell_peer()
        async with server as url, terminal(url, mode="worker_failure", evidence_name="worker-failure",
                                            peer=peer) as session:
            await session.finish()
            self.assert_restored(session, 3)
            self.assertIn(b"worker", session.output.lower())
            self.assertNotIn(b"synthetic private", session.output)
            self.assertEqual(peer.upgrades, 0)

    async def test_presentation_exception_closes_socket_and_restores_modes(self):
        peer, server = shell_peer()
        async with server as url, terminal(url, mode="draw_failure", evidence_name="presentation-failure",
                                            peer=peer) as session:
            await session.wait_output(b"SYNTHETIC DRAW")
            await session.finish()
            self.assert_restored(session, 3)
            self.assertIn(b"presentation", session.output.lower())
            self.assertNotIn(b"synthetic private", session.output)
            await self.assert_clean_disconnect(peer, session)

    async def test_resize_tiers_keep_same_read_only_connection(self):
        peer, server = shell_peer()
        sizes = ((160, 48), (120, 36), (80, 24), (40, 20), (32, 16), (31, 15), (28, 14), (80, 24))
        async with server as url, terminal(url, width=160, height=48, mode="resize", peer=peer,
                                            evidence_name="resize-matrix") as session:
            for index, (width, height) in enumerate(sizes):
                with self.subTest(width=width, height=height):
                    start = len(session.drain()) if index else 0
                    if index:
                        session.resize(width, height)
                    marker = (f"Fixture size {width} x {height}" if width >= 31 and height >= 15
                              else "Resize to 31 x 15")
                    await session.wait_output(marker.encode(), start=start)
                    self.assertFalse(session.attrs()[0] & termios.IXON)
            self.assertEqual(peer.connections, 1)
            self.assertEqual(sum(row["method"] == "printer.objects.subscribe" for row in peer.receipts), 1)
            session.mark("q after resize matrix")
            session.send(b"q")
            await session.finish()
            self.assert_restored(session, 0)
            await self.assert_clean_disconnect(peer, session)

    async def test_ctrl_s_and_ctrl_q_are_inert_and_read_only(self):
        peer, server = shell_peer()
        async with server as url, terminal(url, mode="resize", peer=peer,
                                            evidence_name="flow-controls-and-paste") as session:
            await session.wait_output(b"Fixture size 80 x 24")
            await asyncio.wait_for(peer.subscribed.wait(), WAIT)
            session.active = session.sample("active")
            self.assertFalse(session.active[0] & termios.IXON)
            session.send(b"\x13")
            session.resize(120, 36)
            await session.wait_output(b"Fixture size 120 x 36")
            session.send(b"\x11")
            session.send(b"\x1b[200~SYNTHETIC\r\x1b[201~\x07\r")
            session.resize(40, 20)
            await session.wait_output(b"Fixture size 40 x 20")
            session.mark("q after Ctrl-S, Ctrl-Q, paste, Ctrl-G and Enter")
            session.send(b"q")
            await session.finish()
            self.assert_restored(session, 0)
            await self.assert_clean_disconnect(peer, session)

    async def test_harness_negative_wrong_terminal_attributes(self):
        script = """import termios
attrs = termios.tcgetattr(0)
attrs[0] &= ~termios.IXON
termios.tcsetattr(0, termios.TCSANOW, attrs)
"""
        async with terminal("", command=(sys.executable, "-c", script),
                            evidence_name="negative-wrong-terminal-attributes") as session:
            await session.finish()
            self.assertEqual(session.returncode, 0)
            with self.assertRaisesRegex(AssertionError, "kernel modes differ"):
                self.assert_restored(session, 0)

    async def test_harness_negative_missing_signal_handler(self):
        script = """import time, termios
attrs = termios.tcgetattr(0)
attrs[0] &= ~termios.IXON
termios.tcsetattr(0, termios.TCSANOW, attrs)
print('NEGATIVE READY', flush=True)
time.sleep(60)
"""
        async with terminal("", command=(sys.executable, "-c", script),
                            evidence_name="negative-missing-signal-handler") as session:
            await session.wait_output(b"NEGATIVE READY")
            session.kill(signal.SIGTERM)
            await session.finish()
            self.assertEqual(session.returncode, -signal.SIGTERM)
            self.assertNotEqual(session.raw_after, session.baseline)
            with self.assertRaises(AssertionError):
                self.assert_restored(session, 128 + signal.SIGTERM)
