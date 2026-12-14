"""Profile I/O is bounded independently from the workbench terminal lease."""

import asyncio
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import unittest
from unittest.mock import patch

from klipipe.workbench._profile_session import ProfileSession
from klipipe.workbench._profile_store import PreferenceError
from klipipe.workbench.ui.deck_layout import Grid, LayoutPreferences

from .mock_moonraker import moonraker
from .test_workbench_shell_pressure import until
from .workbench_shell_pty import EXIT_SCREEN, WAIT, terminal
from .workbench_views_peer import ViewsPeer


class RecordingStore:
    def __init__(self):
        self.started = Event()
        self.release = Event()
        self.saved = []

    def load(self):
        return LayoutPreferences(grid=Grid(1, 2)), "initial"

    def save(self, preferences, expected):
        if not self.saved:
            self.started.set()
            if not self.release.wait(3):
                raise AssertionError("test writer never released")
        self.saved.append((preferences, expected))
        return len(self.saved)


class ProfileSessionTests(unittest.TestCase):
    def test_busy_writer_keeps_only_latest_queued_apply_and_rebases_its_own_revision(self):
        store = RecordingStore()
        profile = ProfileSession(store)
        self.addCleanup(store.release.set)
        first = LayoutPreferences(grid=Grid(1, 1))
        middle = LayoutPreferences(grid=Grid(2, 1))
        latest = LayoutPreferences(grid=Grid(3, 1))
        self.assertEqual(profile.initial, LayoutPreferences(grid=Grid(1, 2)))
        profile.submit(first)
        self.assertTrue(store.started.wait(1))
        profile.submit(middle)
        profile.submit(latest)
        self.assertEqual(profile.status, ("Saving Deck preferences", ""))
        profile.stop()
        store.release.set()
        profile.join(1)
        self.assertEqual(store.saved, [(first, "initial"), (latest, 1)])
        self.assertEqual(profile.status, ("Deck preferences saved", ""))

    def test_late_load_cannot_replace_defaults_or_authorize_a_save(self):
        store = RecordingStore()
        loaded = store.load
        entered = Event()

        def stalled_load():
            entered.set()
            store.release.wait(3)
            return loaded()

        store.load = stalled_load
        self.addCleanup(store.release.set)
        with patch("klipipe.workbench._profile_session.PROFILE_LOAD_WAIT", 0.03):
            profile = ProfileSession(store)
        self.assertTrue(entered.wait(1))
        profile.submit(LayoutPreferences(grid=Grid(3, 1)))
        self.assertEqual(profile.status, ("Deck changes unsaved", "Profile load timed out"))
        store.release.set()
        profile.join(1)
        self.assertEqual(profile.initial, LayoutPreferences())
        self.assertEqual(store.saved, [])

    def test_invalid_predecessor_allows_session_edits_without_save_attempt(self):
        store = RecordingStore()
        with patch.object(store, "load", side_effect=PreferenceError("Profile data invalid")):
            profile = ProfileSession(store)
        self.assertEqual(profile.status, ("Profile data invalid", ""))
        profile.submit(LayoutPreferences(grid=Grid(1, 2)))
        profile.stop()
        profile.join(1)
        self.assertEqual(profile.status, ("Deck changes unsaved", "Profile data invalid"))
        self.assertEqual(store.saved, [])


_BLOCK_SAVE = """
from pathlib import Path
import sys
from threading import Event
from unittest.mock import patch
from klipipe.workbench._profile_store import ProfileStore
from klipipe.workbench.launcher import main

def block(*_):
    Path(sys.argv[1]).touch()
    Event().wait()

with patch.object(ProfileStore, 'save', block):
    raise SystemExit(main(sys.argv[2:]))
"""


@unittest.skipUnless(sys.platform == "linux", "requires the Linux controlling PTY fixture")
class ProfileSessionPtyTests(unittest.IsolatedAsyncioTestCase):
    async def test_quit_and_term_restore_while_profile_save_cannot_complete(self):
        for signum in (None, signal.SIGTERM):
            with self.subTest(signum=signum), TemporaryDirectory() as directory:
                marker = Path(directory) / "writer-started"
                peer = ViewsPeer()
                async with moonraker(peer, process_request=peer.upgrade) as url:
                    command = ("env", f"XDG_CONFIG_HOME={directory}", sys.executable,
                               "-c", _BLOCK_SAVE, str(marker), "--url", url, "--profile", "blocked")
                    mode = "term" if signum else "quit"
                    async with terminal(url, width=31, height=15, command=command,
                                        evidence_name=f"u1d-stalled-save-{mode}", peer=peer) as session:
                        await session.wait_output(b"PHASEGLASS")
                        await peer.ready()
                        session.active = session.sample("profile PTY active")
                        session.send(b"l2\r")
                        await until(marker.is_file)
                        await session.wait_output(b"Saving Deck preferences")
                        start = monotonic()
                        if signum:
                            session.kill(signum)
                        else:
                            session.mark("q while profile writer remains blocked")
                            session.send(b"q")
                        self.assertEqual(await session.finish(timeout=2.5), 128 + signum if signum else 0)
                        self.assertLess(session.exited_at - start, 2.5)
                        self.assertEqual(session.raw_after, session.baseline)
                        self.assertFalse(session.fallback)
                        self.assertIn(EXIT_SCREEN, session.output)
                        await asyncio.wait_for(peer.closed.wait(), WAIT)
                        self.assertEqual(peer.connections, 1)
                        peer.assert_read_only(self)
                        self.assertEqual(list(Path(directory).glob("**/*.json")), [])
