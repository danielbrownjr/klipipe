"""Synthetic checks for the fingerprint-gated NEON-G01 compatibility entry."""

from contextlib import ExitStack
from hashlib import sha256
import importlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from klipipe.workbench import _terminal, _terminfo, app


TERM = "xterm-ghostty"
REP = b"%p1%c\x1b[%p2%{1}%-%db"
CUP = b"\x1b[%i%p1%d;%p2%dH"
CLEAR = b"\x1b[H\x1b[2J"
ENTRY = Path("78") / TERM
CURSES_VERSION = (6, 0, 20150808)


def compiled_entry(rep=REP):
    """Construct classic little-endian terminfo with unrelated active capabilities."""
    names = b"xterm-ghostty|Ghostty test fixture\0"
    # Use a distinctive max_colors value to reject lookups from the host database.
    flags = b"\0\1"
    numbers = [-1] * 14
    numbers[13] = 17
    table = CLEAR + b"\0" + CUP + b"\0" + rep + b"\0"
    offsets = [-1] * 122
    offsets[5] = 0
    offsets[10] = len(CLEAR) + 1
    offsets[121] = len(CLEAR) + len(CUP) + 2
    header = struct.pack("<6H", 0x011A, len(names), len(flags), len(numbers),
                         len(offsets), len(table))
    prefix = header + names + flags
    if len(prefix) % 2:
        prefix += b"\0"
    prefix += struct.pack(f"<{len(numbers)}h", *numbers)
    slot = len(prefix) + 2 * 121
    return prefix + struct.pack(f"<{len(offsets)}h", *offsets) + table, slot


def acknowledged(data):
    return patch.object(_terminfo, "_AFFECTED_SHA256", sha256(data).hexdigest())


class RuntimeGuardTests(unittest.TestCase):
    def test_only_known_runtime_and_unicode_ghostty_activate_guard(self):
        cases = (
            ("darwin", "arm64", CURSES_VERSION, TERM, False, True),
            ("linux", "arm64", CURSES_VERSION, TERM, False, False),
            ("darwin", "x86_64", CURSES_VERSION, TERM, False, False),
            ("darwin", "arm64", (6, 0, 20150807), TERM, False, False),
            ("darwin", "arm64", (6, 6, 20251231), TERM, False, False),
            ("darwin", "arm64", None, TERM, False, False),
            ("darwin", "arm64", CURSES_VERSION, "xterm-256color", False, False),
            ("darwin", "arm64", CURSES_VERSION, TERM, True, False),
        )
        for platform, machine, version, name, ascii_mode, expected in cases:
            with self.subTest(platform=platform, machine=machine, version=version,
                              name=name, ascii_mode=ascii_mode), ExitStack() as resources:
                resources.enter_context(patch.object(_terminfo.sys, "platform", platform))
                resources.enter_context(patch.object(_terminfo.os, "uname",
                                                     return_value=SimpleNamespace(machine=machine)))
                curses = SimpleNamespace() if version is None else SimpleNamespace(ncurses_version=version)
                self.assertIs(_terminfo.affected_rep_runtime(curses, name, ascii_mode=ascii_mode), expected)


class EntryTests(unittest.TestCase):
    def test_known_entry_cancels_only_standard_repeat_offset(self):
        data, slot = compiled_entry()
        with acknowledged(data):
            cancelled = _terminfo._cancel_rep(data)
        self.assertEqual(cancelled, data[:slot] + struct.pack("<h", -2) + data[slot + 2:])

    def test_matching_format_with_wrong_fingerprint_is_rejected(self):
        data, _ = compiled_entry()
        self.assertIsNone(_terminfo._cancel_rep(data))

    def test_bad_headers_offsets_and_repeat_strings_are_rejected(self):
        data, slot = compiled_entry()
        wrong_rep, _ = compiled_entry(b"incorrect template")
        wrong_offset = data[:slot] + struct.pack("<h", 32767) + data[slot + 2:]
        number_of_strings_too_small = data[:8] + struct.pack("<H", 121) + data[10:]
        cases = [b"", data[:11], b"\x00\x00" + data[2:], wrong_rep,
                 wrong_offset, number_of_strings_too_small, data[:-1]]
        for index, invalid in enumerate(cases):
            with self.subTest(index=index), acknowledged(invalid):
                self.assertIsNone(_terminfo._cancel_rep(invalid))

    def test_private_overlay_scoped_to_context_including_failure(self):
        stock, slot = compiled_entry()
        with TemporaryDirectory() as root:
            source = Path(root) / ENTRY
            source.parent.mkdir()
            source.write_bytes(stock)
            with patch.dict(os.environ, {"TERMINFO": root, "TERM": TERM,
                                         "TERMINFO_DIRS": "/usr/share/terminfo"}), acknowledged(stock):
                with self.assertRaisesRegex(RuntimeError, "simulated setup failure"):
                    with _terminfo.private_rep_entry() as private:
                        self.assertTrue(private)
                        overlay = Path(os.environ["TERMINFO"])
                        self.assertNotEqual(overlay, Path(root))
                        self.assertEqual(overlay.stat().st_mode & 0o077, 0)
                        self.assertEqual(os.environ["TERM"], TERM)
                        self.assertEqual(os.environ["TERMINFO_DIRS"], "/usr/share/terminfo")
                        self.assertEqual((overlay / ENTRY).read_bytes(),
                                         stock[:slot] + struct.pack("<h", -2) + stock[slot + 2:])
                        raise RuntimeError("simulated setup failure")
                self.assertEqual(os.environ["TERMINFO"], root)
            self.assertFalse(overlay.exists())
            self.assertEqual(source.read_bytes(), stock)

    def test_missing_and_unapproved_source_does_not_replace_terminfo(self):
        with TemporaryDirectory() as root, patch.dict(os.environ, {"TERMINFO": root, "TERM": TERM}):
            with _terminfo.private_rep_entry() as private:
                self.assertFalse(private)
                self.assertEqual(os.environ["TERMINFO"], root)
            data, _ = compiled_entry()
            candidate = Path(root) / ENTRY
            candidate.parent.mkdir()
            candidate.write_bytes(data)
            with _terminfo.private_rep_entry() as private:
                self.assertFalse(private)
                self.assertEqual(os.environ["TERMINFO"], root)
            self.assertEqual(candidate.read_bytes(), data)

    def test_real_curses_reads_only_one_changed_capability_from_overlay(self):
        try:
            importlib.import_module("curses")
        except ImportError:
            self.skipTest("the interpreter has no curses module")
        stock, _ = compiled_entry()
        inspect_entry = """
import curses
import os
import json

curses.setupterm(os.environ["TERM"])
names = ("rep", "cup", "clear")
result = {name: (value.hex() if (value := curses.tigetstr(name)) is not None else None)
          for name in names}
result.update(colors=curses.tigetnum("colors"), am=curses.tigetflag("am"))
print(json.dumps(result))
"""

        def capabilities():
            if sys.platform != "darwin":
                # The Linux loader can require the literal first-letter directory.
                # Mirror the test entry there so this still exercises our exact bytes.
                database = Path(os.environ["TERMINFO"])
                alias = database / "x" / TERM
                alias.parent.mkdir()
                alias.write_bytes((database / ENTRY).read_bytes())
            probe = subprocess.run([sys.executable, "-I", "-c", inspect_entry], capture_output=True,
                                   text=True, check=True, timeout=5, env=os.environ.copy())
            return json.loads(probe.stdout)

        with TemporaryDirectory() as root:
            entry = Path(root) / ENTRY
            entry.parent.mkdir()
            entry.write_bytes(stock)
            with patch.dict(os.environ, {"TERMINFO": root, "TERM": TERM}), acknowledged(stock):
                stock_caps = capabilities()
                with _terminfo.private_rep_entry() as private:
                    self.assertTrue(private)
                    overlay_caps = capabilities()
        self.assertEqual(stock_caps, {"rep": REP.hex(), "cup": CUP.hex(), "clear": CLEAR.hex(),
                                      "colors": 17, "am": 1})
        self.assertEqual(overlay_caps, stock_caps | {"rep": None})


class FakeCursesError(Exception):
    pass


def curses_module(rep):
    curses = Mock(ncurses_version=CURSES_VERSION, error=FakeCursesError)
    curses.tigetstr.side_effect = {"rep": rep, "cup": CUP, "clear": CLEAR}.get
    return curses


class PreflightTests(unittest.TestCase):
    def enter_terminal_environment(self, resources, curses, directory):
        resources.enter_context(patch.dict(os.environ, {"TERMINFO": directory, "TERM": TERM}))
        resources.enter_context(patch.object(_terminal.importlib, "import_module", return_value=curses))
        resources.enter_context(patch.object(_terminal.os, "isatty", return_value=True))
        resources.enter_context(patch.object(_terminal.os, "get_terminal_size", return_value=os.terminal_size((80, 24))))
        resources.enter_context(patch.object(_terminfo.sys, "platform", "darwin"))
        resources.enter_context(patch.object(_terminfo.os, "uname",
                                             return_value=SimpleNamespace(machine="arm64")))

    def test_unavailable_overlay_with_exposed_repeat_has_explicit_ascii_remedy(self):
        curses = curses_module(REP)
        with TemporaryDirectory() as root, ExitStack() as environment, ExitStack() as resources:
            self.enter_terminal_environment(environment, curses, root)
            with self.assertRaisesRegex(_terminal.TerminalError, "--ascii"):
                _terminal.preflight(resources)
            self.assertEqual(os.environ["TERMINFO"], root)
            module, private = _terminal.preflight(resources, ascii_mode=True)
            self.assertIs(module, curses)
            self.assertFalse(private)
            self.assertEqual(os.environ["TERMINFO"], root)
        curses.initscr.assert_not_called()

    def test_unaffected_capability_still_validates_other_full_screen_controls(self):
        curses = curses_module(None)
        with TemporaryDirectory() as root, ExitStack() as environment, ExitStack() as resources:
            self.enter_terminal_environment(environment, curses, root)
            module, private = _terminal.preflight(resources)
            self.assertIs(module, curses)
            self.assertFalse(private)
            curses.tigetstr.side_effect = {"clear": CLEAR}.get
            with self.assertRaisesRegex(_terminal.TerminalError, "full-screen controls"):
                _terminal.preflight(resources)

    def test_ineffective_overlay_is_rejected_before_acquiring_modes(self):
        curses = curses_module(REP)
        data, _ = compiled_entry()
        with TemporaryDirectory() as root:
            entry = Path(root) / ENTRY
            entry.parent.mkdir()
            entry.write_bytes(data)
            with ExitStack() as environment, acknowledged(data):
                self.enter_terminal_environment(environment, curses, root)

                def setupterm(_name, *, fd):
                    self.assertEqual(fd, 1)
                    self.assertNotEqual(os.environ["TERMINFO"], root)
                    self.assertTrue((Path(os.environ["TERMINFO"]) / ENTRY).is_file())

                curses.setupterm.side_effect = setupterm
                with self.assertRaisesRegex(_terminal.TerminalError, "--ascii"), ExitStack() as resources:
                    _terminal.preflight(resources)
                self.assertEqual(os.environ["TERMINFO"], root)
        curses.initscr.assert_not_called()

    def test_app_releases_overlay_before_render_and_observer_start_or_after_init_failure(self):
        data, _ = compiled_entry()
        before = [_terminal.termios.IXON, 0, 0, _terminal.termios.ICANON, 9600, 9600, []]
        for fail_init in (False, True):
            with self.subTest(fail_init=fail_init), TemporaryDirectory() as root, ExitStack() as env:
                curses = curses_module(None)
                entry = Path(root) / ENTRY
                entry.parent.mkdir()
                entry.write_bytes(data)
                self.enter_terminal_environment(env, curses, root)
                env.enter_context(acknowledged(data))
                screen = Mock()
                screen.getch.return_value = ord("q")
                worker = Mock(done=False, failure=None, outcome=None)
                worker.join.return_value = True
                shutdown = MagicMock(signum=None, suspend_requested=False)
                overlays = []
                events = []

                def expect_overlay(label):
                    overlay = Path(os.environ["TERMINFO"])
                    self.assertNotEqual(overlay, Path(root))
                    self.assertTrue((overlay / ENTRY).is_file())
                    overlays.append(overlay)
                    events.append(label)

                def initscr():
                    expect_overlay("initscr")
                    if fail_init:
                        raise FakeCursesError
                    return screen

                def expect_cleanup(label):
                    self.assertEqual(os.environ["TERMINFO"], root)
                    self.assertTrue(overlays)
                    self.assertFalse(overlays[0].exists())
                    events.append(label)

                curses.setupterm.side_effect = lambda *_args, **_kwargs: expect_overlay("setupterm")
                curses.initscr.side_effect = initscr
                worker.start.side_effect = lambda: expect_cleanup("observer")
                env.enter_context(patch.object(app, "Shutdown", return_value=shutdown))
                env.enter_context(patch.object(app, "ObserverTransport"))
                env.enter_context(patch.object(app, "ObserverWorker", return_value=worker))
                env.enter_context(patch.object(app, "_diagnostic"))
                env.enter_context(patch.object(_terminal.Terminal, "foreground", return_value=True))
                env.enter_context(patch.object(_terminal.Terminal, "dimensions", return_value=(80, 24)))
                release = env.enter_context(patch.object(_terminal.Terminal, "release", return_value=True))
                env.enter_context(patch.object(_terminal.termios, "tcgetattr",
                                               side_effect=lambda _fd: before.copy()))
                env.enter_context(patch.object(_terminal.termios, "tcsetattr"))

                self.assertEqual(app.run("ws://127.0.0.1:9/websocket",
                                         draw=lambda *_: expect_cleanup("draw")),
                                 2 if fail_init else 0)
                expect_cleanup("exit")
                self.assertEqual(overlays, [overlays[0], overlays[0]])
                expected = ["setupterm", "initscr"]
                if fail_init:
                    worker.start.assert_not_called()
                else:
                    expected += ["observer", "draw"]
                self.assertEqual(events, expected + ["exit"])
                release.assert_called_once()

    def test_repeat_returning_during_initscr_fails_with_terminal_lease_saved(self):
        curses = curses_module(REP)
        term = _terminal.Terminal(curses, private_terminfo=True)
        before = [_terminal.termios.IXON, 0, 0, _terminal.termios.ICANON, 9600, 9600, []]
        with patch.object(term, "foreground", return_value=True), patch.object(
            _terminal.termios, "tcgetattr", return_value=before
        ), patch.object(_terminal.termios, "tcsetattr") as set_attrs:
            with self.assertRaisesRegex(_terminal.TerminalError, "--ascii"):
                term.acquire()
            self.assertTrue(term.owns_modes)
            self.assertTrue(term.restore())
        set_attrs.assert_called_once_with(0, _terminal.termios.TCSANOW, before)
        curses.initscr.assert_called_once()
        curses.cbreak.assert_not_called()
