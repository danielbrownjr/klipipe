"""Exercise the read-only catalog and disclosure through the production PTY."""

from contextlib import asynccontextmanager
import sys
import unittest

from .mock_moonraker import moonraker, notify
from .test_workbench_catalog import CatalogPeer
from .test_workbench_transport import until
from .workbench_shell_pty import ENTER_SCREEN, EXIT_SCREEN, terminal


_QUERY = "printer.objects.query"
_SUBSCRIBE = "printer.objects.subscribe"
_SECRET = "SYNTHETIC_CATALOG_CREDENTIAL"
_PROGRAM = """
import os, sys
from klipipe.workbench.app import run

os.environ["MOONRAKER_API_KEY"] = sys.argv[2]
raise SystemExit(run(sys.argv[1]))
"""


class CatalogAndObservationPtyTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def production(self, peer, name):
        session = None
        async with moonraker(peer) as url:
            try:
                async with terminal(url, width=120, height=36,
                                    command=(sys.executable, "-c", _PROGRAM, url, _SECRET)) as session:
                    await session.wait_output(b"ready")
                    session.active = session.sample("active")
                    self.assertNotEqual(session.active, session.baseline)
                    self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)
                    yield session
                    session.mark("q: quit")
                    session.send(b"q")
                    self.assertEqual(await session.finish(), 0)
                    await until(lambda: peer.closed == [1])
                    self.assertEqual(session.raw_after, session.baseline)
                    self.assertFalse(session.fallback)
                    self.assertIn(ENTER_SCREEN, session.output)
                    self.assertIn(EXIT_SCREEN, session.output)
                    self.assertNotIn(b"\x1b[?2004h", session.output)
                    self.assertNotIn(b"\x1b[?2004l", session.output)
                    self.assertEqual(len(peer.sockets), 1)
                    self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)
                    self.assertEqual(peer.peak_pending, 1)
                    self.assertTrue(set(peer.methods()) <= {
                        "server.websocket.id", "server.info", "printer.info", "printer.objects.list",
                        _SUBSCRIBE, "server.gcode_store", _QUERY,
                    })
            finally:
                if session is not None:
                    session.evidence(name, method_receipts=peer.receipts,
                                     socket_closed=peer.closed == [1],
                                     peak_outstanding_requests=peer.peak_pending)

    async def test_catalog_filter_navigation_and_refresh_only_send_approved_reads(self):
        peer = CatalogPeer({
            "G28": None, "M104": None, "M105": "PRIVATE_HELP_TEXT", "C_" + _SECRET: None,
            "INVALID\x1b]2;INJECTED_TITLE\x07": "invalid",
        })
        async with self.production(peer, "views-catalog-input") as session:
            self.assertNotIn(_QUERY, peer.methods())
            session.mark("p: open catalog")
            session.send(b"p")
            output = await session.wait_output(b"M105")
            self.assertIn(b"COMMAND CATALOG / READ ONLY", output)
            self.assertIn(b"G28", output)
            self.assertIn(b"LIMITED", output)
            self.assertEqual(peer.methods().count(_QUERY), 1)

            session.mark("filter M10; select next; Enter, Ctrl-G and synthetic multiline paste")
            session.send(b"/m10\r]")
            # ncurses may update only the changed text on the navigation frame.
            await session.wait_output(b"2/2")
            session.send(b"\r\x07\x1b[200~FIRST\nSECOND\x1b[201~")
            self.assertEqual(peer.methods().count(_QUERY), 1)

            peer.commands = {"M109": None}
            session.mark("r: refresh catalog")
            session.send(b"r")
            await session.wait_output(b"M109")
            requests = [request for _, request in peer.receipts if request["method"] == _QUERY]
            self.assertEqual(len(requests), 2)
            for request in requests:
                self.assertEqual(request["params"], {"objects": {"gcode": ["commands"]}})
            self.assertNotEqual(requests[0]["id"], requests[1]["id"])
            for hidden in (b"PRIVATE_HELP_TEXT", _SECRET.encode(), b"INJECTED_TITLE"):
                self.assertNotIn(hidden, session.output)

    async def test_observation_disclosure_masks_escapes_and_does_not_reveal_prior_text(self):
        peer = CatalogPeer()
        async with self.production(peer, "views-observation-disclosure") as session:
            session.mark("c: open metadata-only live response view")
            session.send(b"c")
            await session.wait_output(b"METADATA ONLY")
            socket = peer.sockets[0]
            await notify(socket, "HIDDEN_BEFORE_DISCLOSURE")
            await session.wait_output(b"live response")
            self.assertNotIn(b"HIDDEN_BEFORE_DISCLOSURE", session.output)

            session.mark("v: enable disclosure; send peer response with credential and OSC")
            session.send(b"v")
            await session.wait_output(b"TEXT DISCLOSED")
            await notify(socket, f"EXPOSE_ONLY_THIS {_SECRET} \x1b]2;TITLE\x07")
            await session.wait_output(rb"\x1b]2;TITLE\x07")
            self.assertIn(b"EXPOSE_ONLY_THIS [redacted]", session.output)
            self.assertNotIn(_SECRET.encode(), session.output)
            self.assertNotIn(b"\x1b]2;TITLE\x07", session.output)

            session.mark("v: disable disclosure; send a new private response")
            start = len(session.drain())
            session.send(b"v")
            await session.wait_output(b"METADATA ONLY", start=start)
            start = len(session.drain())
            await notify(socket, "HIDDEN_AFTER_REVOKE")
            await session.wait_output(b"live response", start=start)
            # Reopening the mode must not reveal either private history or
            # the excerpt that was discarded when disclosure was disabled.
            session.mark("v: reopen disclosure; send new response and redraw after resize")
            start = len(session.drain())
            session.send(b"v")
            await session.wait_output(b"TEXT DISCLOSED", start=start)
            await notify(socket, "NEW_DISCLOSED_RESPONSE")
            await session.wait_output(b"NEW_DISCLOSED_RESPONSE")
            start = len(session.drain())
            session.resize(80, 24)
            resized_output = (await session.wait_output(b"NEW_DISCLOSED_RESPONSE", start=start))[start:]
            self.assertNotIn(b"EXPOSE_ONLY_THIS", resized_output)
            self.assertNotIn(b"HIDDEN_BEFORE_DISCLOSURE", session.output)
            self.assertNotIn(b"HIDDEN_AFTER_REVOKE", session.output)
            self.assertNotIn(_QUERY, peer.methods())
