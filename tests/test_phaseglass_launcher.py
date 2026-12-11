"""Public command, argument, and color contracts on disposable terminals."""

import asyncio
import json
import os
import re
import sys
import termios
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from .mock_moonraker import moonraker, respond
from .workbench_shell_pty import ENTER_SCREEN, EXIT_SCREEN, ShellPeer, terminal


_BIN = Path(sys.executable).parent
_FORMS = (("klip", "-pg"), ("klip", "--pg"), ("phaseglass",))
_EN_DASH_TOKEN = "\u2013pg"
_COLOR = re.compile(rb"\x1b\[(?:38;5;[0-9]+|3[1-6]|9[0-7])m")
_INDEXED_COLOR = re.compile(rb"\x1b\[38;5;[0-9]+m")
_CLASSIC_WITHOUT_WORKBENCH = """
import sys

class ImportBoundary:
    def find_spec(self, fullname, *unused):
        if fullname.startswith('klipipe.workbench'):
            raise AssertionError(f'classic loaded {fullname}')
        if fullname in ('curses', '_curses'):
            raise ModuleNotFoundError(fullname)

sys.meta_path.insert(0, ImportBoundary())
from klipipe.cli import main
raise SystemExit(main())
"""
_NO_CURSES = """
import sys

class MissingCurses:
    def find_spec(self, fullname, *unused):
        if fullname in ('curses', '_curses'):
            raise ModuleNotFoundError(fullname)

sys.meta_path.insert(0, MissingCurses())
from klipipe.workbench.launcher import main
raise SystemExit(main())
"""
_BACKGROUND = """
import os
import sys

reader, writer = os.pipe()
if not os.fork():
    os.close(reader)
    os.setpgid(0, 0)
    os.dup2(writer, 2)
    os.close(writer)
    os.execv(sys.argv[1], sys.argv[1:])
os.close(writer)
with os.fdopen(reader, 'rb') as diagnostics:
    os.write(2, diagnostics.read())
_, status = os.wait()
raise SystemExit(os.waitstatus_to_exitcode(status))
"""


def _entry(form, *args):
    executable, *selector = form
    return str(_BIN / executable), *selector, *args


def _color_env(**overrides):
    env = os.environ.copy()
    for name in ("NO_COLOR", "FORCE_COLOR", "PYTHON_COLORS", "PYTHON_COLOR",
                 "MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN"):
        env.pop(name, None)
    return env | overrides


class PublicLauncherTests(unittest.IsolatedAsyncioTestCase):
    async def command_result(self, command, *, data=None, env=None):
        process = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=env or _color_env(),
        )
        try:
            output, diagnostics = await asyncio.wait_for(process.communicate(data), 6)
            return process.returncode, output, diagnostics
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    def assert_restored(self, session, exit_status):
        self.assertEqual(session.returncode, exit_status)
        self.assertEqual(session.after, session.baseline)
        if sys.platform != "darwin":
            self.assertEqual(session.raw_after, session.baseline)
        self.assertFalse(session.fallback)

    def test_selector_spellings_use_ascii_hyphen_minus(self):
        selectors = tuple(form[1] for form in _FORMS if form[0] == "klip")
        self.assertEqual(tuple(tuple(map(ord, selector)) for selector in selectors),
                         ((0x2D, 0x70, 0x67), (0x2D, 0x2D, 0x70, 0x67)))
        self.assertEqual(tuple(map(ord, _EN_DASH_TOKEN)), (0x2013, 0x70, 0x67))

    async def test_all_installed_entry_forms_open_same_read_only_application(self):
        for index, form in enumerate(_FORMS):
            with self.subTest(form=form):
                rc, out, err = await self.command_result(_entry(form, "--help"))
                self.assertEqual((rc, err), (0, b""))
                self.assertIn(b"read-only Klipipe workbench", out)
                peer = ShellPeer()
                async with moonraker(peer, process_request=peer.upgrade) as url, terminal(
                    url, command=_entry(form, "--url", url, "--theme", "instrument"),
                    evidence_name=f"public-entry-{index}", peer=peer,
                ) as session:
                    await session.wait_output(b"PHASEGLASS")
                    await session.wait_output(b"INSTRUMENT")
                    await asyncio.wait_for(peer.subscribed.wait(), 5)
                    session.active = session.sample("public ownership")
                    self.assertFalse(session.active[0] & termios.IXON)
                    session.mark("q")
                    session.send(b"q")
                    await session.finish()
                    self.assert_restored(session, 0)
                    self.assertIn(ENTER_SCREEN, session.output)
                    self.assertIn(EXIT_SCREEN, session.output)
                    await asyncio.wait_for(peer.closed.wait(), 5)
                    peer.assert_read_only(self)
                    self.assertEqual(peer.connections, 1)

    async def test_argument_errors_never_open_a_peer_and_escape_diagnostic_input(self):
        peer = ShellPeer()
        async with moonraker(peer, process_request=peer.upgrade) as url:
            for args, expected in (
                (("--interactive",), b"unrecognized arguments"),
                (("--f", "4"), b"unrecognized arguments"),
                (("--fps", "11"), b"invalid choice"),
                (("--theme", "unsupported"), b"invalid choice"),
                (("--afterimage", "only-one.json"), b"expected 2 arguments"),
                (("--host", "127.0.0.1"), b"--url cannot be combined with"),
                (("G28",), b"unrecognized arguments"),
            ):
                for form in _FORMS:
                    with self.subTest(form=form, args=args):
                        rc, out, err = await self.command_result(_entry(form, "--url", url, *args))
                        self.assertEqual((rc, out), (2, b""))
                        self.assertIn(expected, err)
            secret = "synthetic-only-ephemeral"
            data = ("\x1b[2J" + secret).encode()
            rc, out, err = await self.command_result(
                _entry(("phaseglass",), "--url", url, os.fsdecode(data)),
                env=_color_env(MOONRAKER_API_KEY=secret, PYTHON_COLORS="1"),
            )
            self.assertEqual((rc, out), (2, b""))
            self.assertIn(rb"\x1b[2J[redacted]", err)
            self.assertNotIn(b"\x1b", err)
            self.assertNotIn(secret.encode(), err)
        self.assertEqual((peer.upgrades, peer.receipts), (0, []))

    async def test_standalone_credential_validation_preserves_transport_policy(self):
        options = (
            ((_entry(("phaseglass",), "--url", "ws://non-loopback.invalid/websocket")),
             _color_env(MOONRAKER_API_KEY="synthetic"), b"use wss:// for credentials"),
            ((_entry(("phaseglass",), "--url", "ws://127.0.0.1:1/websocket")),
             _color_env(MOONRAKER_API_KEY="first-key", MOONRAKER_ACCESS_TOKEN="second-key"),
             b"set only one"),
            ((_entry(("phaseglass",), "--url", "wss://user:secret@127.0.0.1/websocket")),
             _color_env(), b"without credentials"),
        )
        for command, env, expected in options:
            with self.subTest(error=expected):
                rc, out, err = await self.command_result(command, env=env)
                self.assertEqual((rc, out), (2, b""))
                self.assertIn(expected, err)
                self.assertNotIn(b"user:secret", err)

    async def test_startup_guards_for_installed_launcher(self):
        peer = ShellPeer()
        async with moonraker(peer, process_request=peer.upgrade) as url:
            rc, out, err = await self.command_result(_entry(("klip", "-pg"), "--url", url))
            self.assertEqual((rc, out), (2, b""))
            self.assertIn(b"standard input must be a terminal", err)
            for term, expected in (
                (None, b"TERM is unset"),
                ("dumb", b"TERM=dumb"),
                ("missing-phaseglass-terminfo", b"missing or invalid terminfo"),
            ):
                with self.subTest(term=term):
                    async with terminal(
                        url, term=term, command=_entry(("phaseglass",), "--url", url),
                        evidence_name=f"public-startup-{term}", peer=peer,
                    ) as session:
                        await session.finish()
                        self.assert_restored(session, 2)
                        self.assertIn(expected, session.output)
                        self.assertNotIn(ENTER_SCREEN, session.output)
            self.assertEqual((peer.upgrades, peer.receipts), (0, []))

    async def test_missing_curses_stdout_and_foreground_are_effect_free(self):
        peer = ShellPeer()
        async with moonraker(peer, process_request=peer.upgrade) as url:
            redirected = """
import os, sys
with open(os.devnull, 'wb') as stream:
    os.dup2(stream.fileno(), 1)
    os.execv(sys.argv[1], sys.argv[1:])
"""
            command = _entry(("phaseglass",), "--url", url)
            cases = (
                ("missing-curses", (sys.executable, "-c", _NO_CURSES, "--url", url),
                 b"curses support is unavailable"),
                ("non-tty-stdout", (sys.executable, "-c", redirected, *command),
                 b"standard output must be a terminal"),
                ("background", (sys.executable, "-c", _BACKGROUND, *command),
                 b"requires the foreground terminal"),
            )
            for name, arguments, diagnostic in cases:
                with self.subTest(case=name):
                    async with terminal(url, command=arguments,
                                        evidence_name=f"public-{name}", peer=peer) as session:
                        await session.finish()
                        self.assert_restored(session, 2)
                        self.assertIn(diagnostic, session.output)
                        self.assertNotIn(ENTER_SCREEN, session.output)
            self.assertEqual((peer.upgrades, peer.receipts), (0, []))

    async def test_classic_path_still_works_with_curses_and_workbench_unavailable(self):
        scripts = []

        async def handler(socket):
            async for frame in socket:
                request = json.loads(frame)
                method = request["method"]
                if method == "server.websocket.id":
                    await respond(socket, request, {"websocket_id": 1})
                elif method == "printer.gcode.script":
                    scripts.append(request["params"]["script"])
                    await respond(socket, request)
                else:
                    raise AssertionError(f"unexpected classic fixture method {method}")

        launch = (sys.executable, "-c", _CLASSIC_WITHOUT_WORKBENCH)
        async with moonraker(handler) as url:
            port = str(urlsplit(url).port)
            for args in (("--url", url, "--", "-pg"), ("--url", url, "--", "--pg"),
                         ("--p", port, _EN_DASH_TOKEN), (_EN_DASH_TOKEN, "--url", url),
                         ("--url", url, "STATUS --pg")):
                rc, out, err = await self.command_result((*launch, *args))
                self.assertEqual((rc, out, err), (0, b"", b""))
            rc, out, err = await self.command_result(
                (*launch, "--url", url, "--interactive"), data=b"-pg\n--pg\n",
            )
            self.assertEqual((rc, out, err), (0, b"", b""))
            for args in (("--url", url, "-pg"), ("--url", url, "--pg"),
                         ("-pgx",), ("--pgx",), ("--interactive", _EN_DASH_TOKEN)):
                rc, out, err = await self.command_result((*launch, *args))
                self.assertEqual((rc, out), (2, b""))
                self.assertTrue(err.startswith(b"usage: klip [OPTIONS]"))
                self.assertNotIn(b"PHASEGLASS", err)
        self.assertEqual(scripts, ["-pg", "--pg", _EN_DASH_TOKEN, _EN_DASH_TOKEN, "STATUS --pg",
                                   "-pg", "--pg"])

    async def test_help_and_errors_stay_plain_with_real_terminal_descriptors(self):
        for profile in ({}, {"NO_COLOR": "1"}, {"PYTHON_COLORS": "0"},
                        {"PYTHON_COLORS": "1"}, {"FORCE_COLOR": "1"},
                        {"NO_COLOR": "1", "PYTHON_COLORS": "1"}):
            with self.subTest(profile=profile), patch.dict(os.environ, _color_env(**profile), clear=True):
                for flags, code, message in (
                    (("--help",), 0, b"read-only Klipipe workbench"),
                    (("--version",), 0, b"phaseglass "),
                    (("--theme", "invalid"), 2, b"invalid choice"),
                ):
                    async with terminal("", command=_entry(("phaseglass",), *flags)) as session:
                        await session.finish()
                        self.assert_restored(session, code)
                        self.assertIn(message, session.output)
                        self.assertNotIn(b"\x1b", session.output)

    async def test_curses_palette_uses_term_and_no_color_not_python_diagnostics(self):
        # Native terminfo installations may omit the exact xterm-16color
        # entry. Still exercise their ANSI palette when plain xterm has it.
        probe = "import curses; curses.setupterm('xterm-16color'); print(curses.tigetnum('colors'))"
        code, colors, _ = await self.command_result((sys.executable, "-c", probe))
        ansi_term = "xterm-16color" if code == 0 and colors.strip() == b"16" else "xterm"
        for term, theme, env, color, indexed in (
            ("xterm-256color", "neon", {"PYTHON_COLORS": "0"}, True, True),
            (ansi_term, "instrument", {}, True, False),
            ("xterm-256color", "neon", {"NO_COLOR": "1", "FORCE_COLOR": "1"}, False, False),
            ("vt100", "instrument", {"PYTHON_COLORS": "1"}, False, False),
            ("xterm-256color", "mono", {}, False, False),
        ):
            with self.subTest(term=term, theme=theme, env=env):
                peer = ShellPeer()
                with patch.dict(os.environ, _color_env(**env), clear=True):
                    async with moonraker(peer, process_request=peer.upgrade) as url, terminal(
                        url, term=term, command=_entry(("phaseglass",), "--url", url, "--theme", theme),
                        evidence_name=f"public-palette-{term}-{theme}-{int(color)}", peer=peer,
                    ) as session:
                        await session.wait_output(b"PHASEGLASS")
                        await session.wait_output(theme.upper().encode())
                        await asyncio.wait_for(peer.subscribed.wait(), 5)
                        session.mark("q")
                        session.send(b"q")
                        await session.finish()
                        self.assert_restored(session, 0)
                        actual = bytes(session.output)
                        self.assertEqual(bool(_COLOR.search(actual)), color, actual[-500:])
                        self.assertEqual(bool(_INDEXED_COLOR.search(actual)), indexed)
                        await asyncio.wait_for(peer.closed.wait(), 5)
                        peer.assert_read_only(self)
