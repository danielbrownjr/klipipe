import asyncio
import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch
from urllib.parse import urlsplit

from klipipe.terminal import compact_authority, connection_label

from . import test_terminal as fixture
from .mock_moonraker import moonraker, notify, receive, respond


LONG_HOST = "workshop-printer-control-station-a1b2c3d4e5.rack-4.example"
LOOPBACK_TTY = """
import fcntl
import os
import socket
import termios
from klipipe.cli import main

fcntl.ioctl(0, termios.TIOCSCTTY, 0)
resolve = socket.getaddrinfo

def loopback(host, *args, **kwargs):
    if host != os.environ["KLIPIPE_TEST_HOST"]:
        raise OSError("unexpected lookup in loopback-only fixture")
    return resolve("127.0.0.1", *args, **kwargs)

socket.getaddrinfo = loopback
raise SystemExit(main())
"""


@asynccontextmanager
async def mapped_terminal(host, port, *args, width, env=None):
    url = f"ws://{host}:{port}/test-proxy/websocket"
    environment = {"KLIPIPE_TEST_HOST": host, "NO_COLOR": "1", **(env or {})}
    with patch.object(fixture, "ACQUIRE_TTY", LOOPBACK_TTY):
        async with fixture.terminal("--url", url, *args, width=width, env=environment) as session:
            yield session


class CompactAuthorityTests(unittest.TestCase):
    def test_dns_keeps_full_authority_and_only_retains_port_with_a_useful_prefix(self):
        authority = "workshop-printer.example:7125"
        self.assertEqual(compact_authority(authority, len(authority)), authority)
        self.assertEqual(compact_authority(authority, 8), "wo~:7125")
        self.assertEqual(compact_authority(authority, 7), "worksh~")
        self.assertEqual(compact_authority("rig:7125", 5), "rig")
        self.assertEqual(compact_authority("123456789012345", 8), "1234567~")

    def test_ipv6_abbreviates_inside_brackets_and_preserves_a_fitting_port(self):
        host = "1234:abcd:4567:bcde:789a:cdef:1011:def0"
        authority = f"[{host}]:7125"
        url = f"wss://{authority}/proxy/websocket"
        label = connection_label(url)
        self.assertEqual(label, f"wss://{authority}")
        self.assertEqual(compact_authority(label.partition("://")[2], len(authority)), authority)
        for width, port in ((19, ":7125"), (10, ":7125"), (9, "")):
            with self.subTest(width=width):
                text = compact_authority(authority, width)
                self.assertLessEqual(len(text), width)
                suffix = f"~]{port}"
                self.assertTrue(text.startswith("[") and text.endswith(suffix), text)
                prefix = text[1:-len(suffix)]
                self.assertGreaterEqual(len(prefix), 2)
                self.assertTrue(host.startswith(prefix), text)

    def test_redaction_marker_is_never_cut(self):
        authority = "edge.[redacted].printer.example:7125"
        self.assertEqual(compact_authority(authority, len(authority)), authority)
        self.assertEqual(compact_authority(authority, 10), "[redacted]")
        self.assertEqual(compact_authority(authority, 9), "")

    def test_connection_label_drops_nonprintable_authorities_and_omits_the_path(self):
        for host in ("pri\x1bnter", "pri\x7fnter", "pér"):
            with self.subTest(host=host):
                self.assertEqual(connection_label(f"ws://{host}:7125/proxy/websocket"), "")
        self.assertEqual(
            connection_label("wss://printer:7125/proxy/websocket"), "wss://printer:7125",
        )


class TerminalIdentityTests(unittest.IsolatedAsyncioTestCase):
    def assert_compact_long_heading(self, heading, width, port, *, following=False):
        label = b"KliPipe live  " if following else b"KliPipe  "
        self.assertTrue(heading.startswith(label), heading)
        self.assertLessEqual(len(heading), width)
        self.assertTrue(heading.isascii() and all(32 <= byte <= 126 for byte in heading), heading)
        prefix, marker, tail = heading[len(label):].partition(b"~")
        self.assertEqual((marker, tail), (b"~", f":{port}".encode()))
        self.assertGreaterEqual(len(prefix), 2)
        self.assertTrue(LONG_HOST.encode().startswith(prefix), heading)

    async def test_long_interactive_identity_stays_visible_in_mobile_and_full_on_desktop(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await socket.wait_closed()

        async with moonraker(handler) as url:
            port = urlsplit(url).port
            for width, forced in ((24, False), (32, False), (40, False), (60, True), (80, False)):
                with self.subTest(width=width, forced=forced):
                    flags = ("--mobile",) if forced else ()
                    prompt = fixture.MOBILE_PROMPT if width <= 40 or forced else fixture.PROMPT
                    async with mapped_terminal(
                        LONG_HOST, port, "--interactive", *flags, width=width,
                    ) as (process, tty):
                        startup = await fixture.read_until(tty, prompt)
                        heading = fixture.plain(startup).splitlines()[0]
                        if width == 80:
                            self.assertEqual(heading, f"KliPipe | ws://{LONG_HOST}:{port}".encode())
                        else:
                            self.assert_compact_long_heading(heading, width, port)
                        self.assertNotIn(b"test-proxy", startup)
                        os.write(tty, b"\x04")
                        out, _ = await asyncio.wait_for(process.communicate(), fixture.WAIT)
                    self.assertEqual((process.returncode, out), (0, b""))

    async def test_short_interactive_authority_remains_unchanged_at_24_columns(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await socket.wait_closed()

        async with moonraker(handler) as url:
            port = urlsplit(url).port
            async with mapped_terminal("rig", port, "--interactive", width=24) as (process, tty):
                startup = await fixture.read_until(tty, fixture.MOBILE_PROMPT)
                self.assertEqual(fixture.plain(startup).splitlines()[0], f"KliPipe  rig:{port}".encode())
                os.write(tty, b"\x04")
                out, _ = await asyncio.wait_for(process.communicate(), fixture.WAIT)
        self.assertEqual((process.returncode, out), (0, b""))

    async def test_follow_preserves_target_and_broadcast_on_separate_streams(self):
        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await notify(socket, "// mock follow")
            await socket.wait_closed()

        async with moonraker(handler) as url:
            port = urlsplit(url).port
            for width in (24, 32, 40):
                with self.subTest(width=width):
                    async with mapped_terminal(LONG_HOST, port, "--follow", width=width) as (process, tty):
                        startup = await fixture.read_until(tty, b"\n")
                        self.assert_compact_long_heading(
                            fixture.plain(startup).rstrip(b"\n"), width, port, following=True,
                        )
                        line = await asyncio.wait_for(process.stdout.readline(), fixture.WAIT)
                        os.write(tty, b"\x03")
                        out, _ = await asyncio.wait_for(process.communicate(), fixture.WAIT)
                    self.assertEqual((process.returncode, line + out), (130, b"// mock follow\n"))

    async def test_credential_match_is_redacted_before_mobile_fit(self):
        secret = "embedding-demo-token"
        host = f"{secret}.printer-control-station.example"

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 1})
            await socket.wait_closed()

        async with moonraker(handler) as url:
            port = urlsplit(url).port
            for width, heading in ((18, b"KliPipe"), (24, b"KliPipe  [redacted]")):
                with self.subTest(width=width):
                    async with mapped_terminal(
                        host, port, "--interactive", "--allow-insecure-auth", width=width,
                        env={"MOONRAKER_API_KEY": secret},
                    ) as (process, tty):
                        startup = await fixture.read_until(tty, fixture.MOBILE_PROMPT)
                        self.assertNotIn(b"embedding", startup)
                        titles = [line for line in fixture.plain(startup).splitlines()
                                  if line.startswith(b"KliPipe")]
                        self.assertEqual(titles, [heading])
                        os.write(tty, b"\x04")
                        out, _ = await asyncio.wait_for(process.communicate(), fixture.WAIT)
                    self.assertEqual((process.returncode, out), (0, b""))
