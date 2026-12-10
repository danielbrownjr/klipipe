import asyncio
import json
import os
import unittest
from contextlib import suppress
from pathlib import Path
from unittest.mock import AsyncMock, patch

from websockets.exceptions import ConnectionClosed

from klipipe.client import Moonraker
from klipipe.errors import ClientError

from . import test_interactive_editor as terminal_suite
from .mock_moonraker import receive, reject, respond
from .test_terminal import WAIT


QUERY = "printer.objects.query"


class Peer:
    def __init__(self):
        self.arrivals = asyncio.Queue()
        self.requests = []

    async def handle(self, socket):
        self.socket = socket
        with suppress(ConnectionClosed):
            await respond(socket, await receive(socket), {"websocket_id": 7})
            while True:
                request = await receive(socket)
                self.requests.append(request)
                self.arrivals.put_nowait(request)

    async def next(self):
        return await asyncio.wait_for(self.arrivals.get(), WAIT)


class CompletionSchedulingTests(unittest.IsolatedAsyncioTestCase):
    session = terminal_suite.InteractiveEditorTests.session
    finish = terminal_suite.InteractiveEditorTests.finish

    def evidence(self, name, transcript, peer):
        directory = os.getenv("KLIP_COMPLETION_EVIDENCE")
        if directory:
            path = Path(directory)
            path.mkdir(exist_ok=True, parents=True)
            (path / f"{name}.pty").write_bytes(transcript.data)
            (path / f"{name}.json").write_text(
                json.dumps({"requests": peer.requests}, indent=2) + "\n"
            )

    async def test_absolute_deadline_rejects_a_reply_after_original_budget(self):
        loop = asyncio.get_running_loop()
        client = Moonraker("ws://127.0.0.1:1", {}, 1, None)
        client.reader = loop.create_future()
        client.socket = AsyncMock()
        time = 10.25

        async def late_reply(tasks, *, timeout):
            nonlocal time
            self.assertEqual(timeout, .75)
            time = 11.0
            client.pending[1].set_result({"result": {}})
            return set(), set(tasks)

        with patch.object(loop, "time", lambda: time), patch("asyncio.wait", late_reply):
            with self.assertRaisesRegex(ClientError, "timed out") as late:
                await client.call(1, QUERY, {}, None, read_deadline=11.0)
            self.assertFalse(late.exception.may_have_sent)
            self.assertIsNone(client.pending)
            with self.assertRaisesRegex(ClientError, "timed out"):
                await client.call(2, QUERY, {}, None, read_deadline=11.0)
            client.socket.send.assert_not_awaited()
        client.reader.cancel()

    async def test_missing_reply_leaves_draft_and_never_retries(self):
        peer = Peer()
        async with self.session(peer) as (child, tty, state):
            tty.send(b"WAIT\t")
            query = await peer.next()
            self.assertEqual(query["method"], QUERY)
            await tty.wait(b"Completion timed out", b"klip> WAIT")
            self.assertEqual(len(peer.requests), 1)
            mark = tty.mark()
            tty.send(b"\x06\x15\x04")
            display = await self.finish(child, tty, state, 0)
            self.assertNotIn(b"Ctrl-F inserts", display[mark:])
            self.assertEqual(len(peer.requests), 1)
            self.evidence("missing-discovery", tty, peer)

    async def test_missing_malformed_and_unauthorized_catalog_leave_draft(self):
        for reason in ("missing", "malformed", "unauthorized"):
            with self.subTest(reason=reason):
                peer = Peer()
                async with self.session(peer) as (child, tty, state):
                    tty.send(b"GET\t")
                    query = await peer.next()
                    self.assertEqual(query["method"], QUERY)
                    if reason == "unauthorized":
                        await reject(peer.socket, query, 403, "PRIVATE_PEER_ERROR\x1b[31m")
                    else:
                        result = {"status": {"gcode": {"commands": []}}} if reason == "malformed" else {}
                        await respond(peer.socket, query, result)
                    await tty.wait(b"Completion unavailable", b"klip> GET")
                    tty.send(b"\x06\x15\x04")
                    display = await self.finish(child, tty, state, 0)
                    self.assertNotIn(b"PRIVATE_PEER_ERROR", display)
                    self.assertEqual(len(peer.requests), 1)
                    self.evidence(f"catalog-{reason}", tty, peer)

    async def test_bad_or_oversized_frame_cannot_submit_draft(self):
        for name, frame in (("invalid-json", "{"), ("oversized", "x" * (2**20 + 1))):
            with self.subTest(name=name):
                peer = Peer()
                async with self.session(peer) as (child, tty, state):
                    tty.send(b"GO\t")
                    query = await peer.next()
                    self.assertEqual(query["method"], QUERY)
                    start = tty.mark()
                    tty.send(b"\r")
                    await tty.wait(b"klip> GO\n", after=start)
                    await peer.socket.send(frame)
                    display = await self.finish(child, tty, state, 3)
                    self.assertNotIn(b"execution outcome unknown", display)
                    self.assertEqual(len(peer.requests), 1)
                    self.evidence(name, tty, peer)
