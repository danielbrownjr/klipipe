"""Installed PHASEGLASS profile behavior through an actual controlling PTY."""

import asyncio
from contextlib import asynccontextmanager
import fcntl
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from .mock_moonraker import moonraker
from .test_workbench_shell_pressure import until
from .workbench_shell_pty import ENTER_SCREEN, EXIT_SCREEN, WAIT, terminal
from .workbench_views_peer import SECRET, ViewsPeer


# ncurses may retain the common "Deck " prefix and the final "d" when
# updating this line from the previous status.
_UNSAVED_CHANGE = b"changes unsave"
_SAVED = b"Deck preferences saved"
_FIXTURE_CONFIG = "private-profile-config-fixture"
_CONNECTION_METHODS = [
    "server.websocket.id",
    "server.info",
    "printer.objects.list",
    "printer.info",
    "printer.objects.subscribe",
]


def _profiles(root):
    return root / "klipipe" / "phaseglass"


def _profile(root, name):
    return _profiles(root) / f"named-{name}.json"


def _fingerprint(path):
    info = path.stat()
    return info.st_ino, info.st_mtime_ns, info.st_ctime_ns, path.read_bytes()


@unittest.skipUnless(sys.platform == "linux", "requires the Linux controlling PTY fixture")
class WorkbenchProfilePtyTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def production(self, root, peer, url, alias, name, *, width=77, height=30,
                         use_klip=False, expected_connections=1):
        # Re-use the same real endpoint between child launches, with fresh
        # authority receipts for each session.
        peer.subscribed.clear()
        peer.closed.clear()
        peer.receipts.clear()
        peer.connections = peer.upgrades = 0
        program = Path(sys.executable).with_name("klip" if use_klip else "phaseglass")
        invocation = (program, "--pg") if use_klip else (program,)
        command = ("env", f"XDG_CONFIG_HOME={root}", f"MOONRAKER_API_KEY={SECRET}", *invocation,
                   "--url", url, "--profile", alias, "--fps", "10", "--ascii")
        async with terminal(url, width=width, height=height, command=command,
                            evidence_name=name, peer=peer) as session:
            await session.wait_output(b"PHASEGLASS")
            await peer.ready()
            await session.wait_output(b"ready")
            self.assertTrue(peer.auth_seen)
            session.active = session.sample("active")
            self.assertNotEqual(session.active, session.baseline)
            yield session
            if session.returncode is None:
                session.mark("q: quit")
                session.send(b"q")
            self.assertEqual(await session.finish(timeout=2.5), 0)
            self.assertEqual(session.raw_after, session.baseline)
            self.assertFalse(session.fallback)
            self.assertIn(ENTER_SCREEN, session.output)
            self.assertIn(EXIT_SCREEN, session.output)
            await asyncio.wait_for(peer.closed.wait(), WAIT)
            self.assertEqual(peer.connections, expected_connections)
            peer.assert_read_only(self)
            self.assertEqual([row["method"] for row in peer.receipts
                              if row["method"] != "server.gcode_store"],
                             _CONNECTION_METHODS * expected_connections)
            self.assertNotIn(SECRET.encode(), session.output)
            self.assertNotIn(_FIXTURE_CONFIG.encode(), session.output)

    async def press(self, session, keys, marker):
        before = len(session.drain())
        session.mark(keys.decode("ascii"))
        session.send(keys)
        return await session.wait_output(marker, start=before)

    async def save(self, session, keys, path, *, grid, pinned=(), hidden=()):
        previous = _fingerprint(path) if path.exists() else None

        def durable_profile():
            session.drain()
            if not path.exists() or _fingerprint(path) == previous:
                return None
            document = json.loads(path.read_bytes())
            return document if (document["grid"], document["pinned"], document["hidden"]) == (
                grid, list(pinned), list(hidden),
            ) else None

        session.mark(keys.decode("ascii"))
        session.send(keys)
        return await until(durable_profile, timeout=WAIT)

    async def test_profile_relaunch_and_alias_isolation_through_public_entry_points(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / _FIXTURE_CONFIG
            shockwave = _profile(root, "shockwave")
            vader = _profile(root, "vader")
            peer = ViewsPeer(count=3)
            async with moonraker(peer, process_request=peer.upgrade) as url:
                async with self.production(root, peer, url, "shockwave", "u1d-shockwave-save") as session:
                    self.assertFalse(shockwave.exists())
                    await self.save(session, b"l2r\r", shockwave, grid=[2, 1])
                    await session.wait_output(_SAVED)
                    document = await self.save(session, b"ipx\r", shockwave, grid=[2, 1],
                                               pinned=("extruder",), hidden=("extruder",))
                    self.assertEqual(set(document), {"version", "profile", "grid", "order", "pinned", "hidden"})
                    self.assertEqual(document["profile"], "named-shockwave")
                    self.assertNotIn(SECRET.encode(), shockwave.read_bytes())
                    self.assertNotIn(url.encode(), shockwave.read_bytes())
                saved = _fingerprint(shockwave)
                async with self.production(root, peer, url, "vader", "u1d-vader-save", use_klip=True) as session:
                    await session.wait_output(b"Auto 3x2")
                    self.assertFalse(vader.exists())
                    await self.save(session, b"l1\r", vader, grid=[1, 2])
                self.assertEqual(_fingerprint(shockwave), saved)
                vader_saved = _fingerprint(vader)
                async with self.production(root, peer, url, "shockwave", "u1d-shockwave-relaunch",
                                           use_klip=True) as session:
                    await session.wait_output(b"Layout 2x1")
                    await self.press(session, b"l", b"Preferred 2x1")
                    await self.press(session, b"a\r", b"Auto 3x2")
                    await until(lambda: shockwave.exists() and json.loads(shockwave.read_bytes())["grid"] is None)
                    restored = json.loads(shockwave.read_bytes())
                    self.assertEqual(restored["hidden"], ["extruder"])
                    self.assertEqual(restored["pinned"], ["extruder"])
                    reset = await self.save(session, b"ir\r", shockwave, grid=None)
                    self.assertEqual(reset["order"], [])
                self.assertEqual(_fingerprint(vader), vader_saved)

    async def test_cancel_unchanged_resize_and_reconnect_leave_profile_bytes_and_version_intact(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / _FIXTURE_CONFIG
            path = _profile(root, "quiet")
            peer = ViewsPeer(count=3)
            async with moonraker(peer, process_request=peer.upgrade) as url, self.production(
                root, peer, url, "quiet", "u1d-quiet-reconnect", expected_connections=2,
            ) as session:
                await self.press(session, b"l", b"DECK LAYOUT")
                await self.press(session, b"\r", b"i Instruments")
                self.assertFalse(path.exists())
                await self.save(session, b"l2\r", path, grid=[2, 2])
                await session.wait_output(_SAVED)
                saved = _fingerprint(path)

                await self.press(session, b"l", b"DECK LAYOUT")
                await self.press(session, b"1\x1b", b"i Instruments")
                await self.press(session, b"l", b"Preferred 2x2")
                await self.press(session, b"\r", b"i Instruments")
                await self.press(session, b"i", b"Enter Apply")
                await self.press(session, b"px\x1b", b"i Instruments")
                await self.press(session, b"i", b"Enter Apply")
                await self.press(session, b"\r", b"i Instruments")

                before = len(session.drain())
                session.resize(30, 14)
                await session.wait_output(b"Resize to 31 x 15", start=before)
                session.resize(31, 15)
                await session.wait_output(b"Layout 2x2 > 1x1 (compact)", start=before)

                peer.subscribed.clear()
                peer.objects.reverse()
                session.mark("close synthetic socket and reverse discovery order")
                await peer.socket.close()
                await peer.ready()
                await peer.update({"extruder": {"temperature": 57.6}})

                before = len(session.drain())
                session.resize(77, 30)
                await session.wait_output(b"57.6", start=before)
                await self.press(session, b"l", b"Preferred 2x2")
                await self.press(session, b"\x1b", b"i Instruments")
                session.mark("q: quit after no-write actions")
                session.send(b"q")
                await session.finish(timeout=2.5)
                self.assertEqual(_fingerprint(path), saved)

    async def test_busy_profile_keeps_session_changes_and_restores_minimum_terminal(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / _FIXTURE_CONFIG
            path = _profile(root, "busy")
            peer = ViewsPeer(count=3)
            async with moonraker(peer, process_request=peer.upgrade) as url, self.production(
                root, peer, url, "busy", "u1d-save-contention", width=31, height=15,
            ) as session:
                await self.save(session, b"l2r\r", path, grid=[2, 1])
                await session.wait_output(_SAVED)
                saved = _fingerprint(path)
                with path.with_suffix(".lock").open("r+b") as lock_file:
                    fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    await self.press(session, b"l1\r", _UNSAVED_CHANGE)
                    self.assertEqual(_fingerprint(path), saved)
                    await self.press(session, b"?", b"Profile is busy")
                    await self.press(session, b"?", b"i Instruments")
                    await self.press(session, b"l", b"Preferred 1x1")
                    session.mark("q: quit while another writer owns the profile lock")
                    session.send(b"q")
                    await session.finish(timeout=2.5)
                    self.assertEqual(_fingerprint(path), saved)

    async def test_invalid_profile_preserved_while_session_remains_editable(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / _FIXTURE_CONFIG
            root.mkdir(mode=0o700)
            _profiles(root).parent.mkdir(mode=0o700)
            _profiles(root).mkdir(mode=0o700)
            path = _profile(root, "invalid")
            path.write_bytes(b"{unsupported profile fixture")
            path.chmod(0o600)
            saved = _fingerprint(path)
            peer = ViewsPeer(count=1)
            async with moonraker(peer, process_request=peer.upgrade) as url, self.production(
                root, peer, url, "invalid", "u1d-invalid-session", width=31, height=15,
            ) as session:
                await session.wait_output(b"Profile data invalid")
                await self.press(session, b"l2\r", _UNSAVED_CHANGE)
                await self.press(session, b"l", b"Preferred 2x2")
                await self.press(session, b"\x1b", b"i Instruments")
                self.assertEqual(_fingerprint(path), saved)
                self.assertNotIn(b"unsupported profile fixture", session.output)
            self.assertEqual(_fingerprint(path), saved)
