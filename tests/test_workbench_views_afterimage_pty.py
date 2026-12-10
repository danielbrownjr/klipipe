"""Afterimage output from the production curses application on a controlling PTY."""

import asyncio
import re
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from .mock_moonraker import moonraker
from .workbench_shell_pty import ENTER_SCREEN, EXIT_SCREEN, WAIT, ShellPeer, terminal


_EXAMPLES = Path(__file__).resolve().parents[1] / "docs/examples/afterimage"
_PROGRAM = Path(sys.executable).with_name("phaseglass")


class AfterimagePtyTests(unittest.IsolatedAsyncioTestCase):
    async def open_afterimage(self, session, peer):
        await asyncio.wait_for(peer.subscribed.wait(), WAIT)
        await session.wait_output(b"ready")
        session.active = session.sample("active")
        self.assertNotEqual(session.active, session.baseline)
        session.mark("a: open Afterimage")
        session.send(b"a")

    async def assert_restored_and_read_only(self, session, peer):
        session.mark("q: quit")
        session.send(b"q")
        self.assertEqual(await session.finish(), 0)
        await asyncio.wait_for(peer.closed.wait(), WAIT)
        self.assertEqual(session.raw_after, session.baseline)
        self.assertFalse(session.fallback)
        self.assertIn(ENTER_SCREEN, session.output)
        self.assertIn(EXIT_SCREEN, session.output)
        self.assertEqual(peer.connections, 1)
        peer.assert_read_only(self)

    def assert_exact_values(self, output):
        # xterm terminfo permits ncurses to encode repeated digits as CSI b.
        # Expand only that operation. Keep raw PTY receipts and preserve
        # exact numeric boundaries, positions and repeat counts.
        output = re.sub(rb"([0-9])\x1b\[([0-9]{1,3})b",
                        lambda match: match[1] * (max(1, int(match[2])) + 1), output)
        self.assertRegex(output, rb"(?<![\d.])0\.55(?![\d.])")
        self.assertRegex(output, rb"(?<![\d.])0\.5500000000000002(?![\d.])")

    def test_exact_value_check_rejects_incorrect_terminal_repeat_count(self):
        self.assert_exact_values(b"0.55 0.550\x1b[12b2")
        with self.assertRaises(AssertionError):
            self.assert_exact_values(b"0.55 0.550\x1b[11b2")

    async def test_afterimage_preserves_exact_values_at_desktop_and_minimum(self):
        before = _EXAMPLES / "rounding-before.json"
        after = _EXAMPLES / "rounding-after.json"
        peer = ShellPeer()
        async with moonraker(peer, process_request=peer.upgrade) as url, terminal(
            url, width=120, height=36,
            command=(_PROGRAM, "--url", url, "--afterimage", str(before), str(after)),
            evidence_name="views-afterimage-exact", peer=peer,
        ) as session:
            await self.open_afterimage(session, peer)
            wide = await session.wait_output(b"floating-point rounding.")
            self.assertIn(b"AFTERIMAGE / LAB RECORD", wide)
            self.assertIn(b"~ CHANGED", wide)
            self.assert_exact_values(wide)

            start = len(session.drain())
            session.resize(31, 15)
            await session.wait_output(b"Absolute coordinates", start=start)
            start = len(session.drain())
            session.mark("]]: inspect the speed factor row at minimum dimensions")
            session.send(b"]]")
            narrow = (await session.wait_output(b"rounding", start=start))[start:]
            self.assertIn(b"Speed factor", narrow)
            self.assert_exact_values(narrow)

            await self.assert_restored_and_read_only(session, peer)
            self.assertNotIn(before.name.encode(), session.output)
            self.assertNotIn(after.name.encode(), session.output)

    async def test_afterimage_invalid_snapshot_shows_bounded_path_free_diagnostic(self):
        with TemporaryDirectory() as directory:
            before = _EXAMPLES / "rounding-before.json"
            malformed = Path(directory) / "PRIVATE-SNAPSHOT-PATH.json"
            malformed.write_bytes(b"\x1b]0;PRIVATE-SNAPSHOT-CONTENT\x07")
            peer = ShellPeer()
            async with moonraker(peer, process_request=peer.upgrade) as url, terminal(
                url, command=(_PROGRAM, "--url", url, "--afterimage", str(before), str(malformed)),
                evidence_name="views-afterimage-invalid", peer=peer,
            ) as session:
                await self.open_afterimage(session, peer)
                output = await session.wait_output(b"After snapshot: invalid snapshot JSON")
                self.assertIn(b"AFTERIMAGE / LAB RECORD", output)
                await self.assert_restored_and_read_only(session, peer)
                self.assertNotIn(b"PRIVATE-SNAPSHOT", session.output)
                self.assertNotIn(str(directory).encode(), session.output)
