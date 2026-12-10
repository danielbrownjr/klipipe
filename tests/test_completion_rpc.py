import asyncio
import json
import os
import shutil
import ssl
import subprocess
import tempfile
import unittest
from http import HTTPStatus
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from klipipe.client import MAX_MESSAGE_BYTES, Moonraker
from klipipe.completion import Catalog, Completion, MAX_ROWS
from klipipe.editor import LineEditor
from klipipe.errors import ClientError

from .mock_moonraker import moonraker, notify, receive, reject, respond


QUERY = "printer.objects.query"
PROJECTION = {"objects": {"gcode": ["commands"]}}
SECRET = "fixture_private_key"


def result(commands):
    return {"eventtime": 0.0, "status": {"gcode": {"commands": commands}}}


def draft(prefix):
    editor = LineEditor()
    for char in prefix:
        editor.key(char)
    return editor


class CatalogTests(unittest.TestCase):
    def test_catalog_projects_only_validated_bounded_names(self):
        maximum = "LONG_" + "A" * 59
        controls = ("CSI\x1b[2J", "OSC\x1b]0;hidden", "BIDI\u202eNAME", "M\x85101")
        commands = {
            "g28": {"help": "ignored\x1b[2J"},
            "M117.1": None,
            "_LED2": 42,
            maximum: {},
            maximum + "A": {},
            "AA_FIXTURE_PRIVATE_KEY_BB": {},
            "G28": {},
            "1BAD": {},
            "A3_BAD": {},
            "A_É": {},
            "Z3.": {},
            **dict.fromkeys(controls),
        }
        self.assertEqual(
            Catalog.from_result(result(commands), SECRET),
            Catalog(("G28", maximum, "M117.1", "_LED2"), limited=True),
        )

    def test_missing_or_malformed_projected_field(self):
        for malformed in ({}, None, [], {"status": 1}, {"status": {"gcode": {}}},
                          result(None), result([["G28", {}]]), result("G28")):
            with self.subTest(malformed=malformed):
                self.assertIsNone(Catalog.from_result(malformed, ""))
        self.assertEqual(Catalog.from_result(result({}), ""), Catalog((), limited=False))


class CompletionStateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 50.0
        self.editor = draft("ST")
        self.screen = Mock()
        self.screen.completion_batch.return_value = True

    def start(self, client):
        completion = Completion(
            client, count(10), self.editor, self.screen, SECRET, clock=lambda: self.now,
        )
        self.addAsyncCleanup(completion.close)
        return completion

    def fake_client(self, replies=()):
        reader = asyncio.get_running_loop().create_future()
        self.addCleanup(reader.cancel)
        return SimpleNamespace(reader=reader, call=AsyncMock(side_effect=replies))

    async def test_catalog_expiry_refresh_and_offers(self):
        peer = self.fake_client([
            result({"STATUS": {}}), result({"STEADY": {}}), result({"STOW": {}}),
        ])
        completion = self.start(peer)
        completion.request()
        await completion.wait_for_discovery()
        peer.call.assert_awaited_once_with(10, QUERY, PROJECTION, None, read_deadline=51.0)
        self.assertEqual(completion.offer.suffix, "ATUS")

        self.now = 79.999
        completion.request()
        self.assertEqual(peer.call.await_count, 1)
        self.assertEqual(completion.offer.suffix, "ATUS")
        self.now = 80.0
        completion.accept()
        self.assertEqual((self.editor.text, self.editor.cursor), ("ST", 2))
        self.assertIsNone(completion.catalog)
        self.assertEqual(peer.call.await_count, 1, "expiry can't submit or discover")

        completion.request()
        await completion.wait_for_discovery()
        self.assertEqual(completion.offer.suffix, "EADY")
        completion.request(refresh=True)
        await completion.wait_for_discovery()
        self.assertEqual(completion.offer.suffix, "OW")
        completion.accept()
        self.assertEqual((self.editor.text, self.editor.cursor), ("STOW", 4))
        self.assertEqual([args.args[1] for args in peer.call.await_args_list], [QUERY] * 3)

    async def test_repeated_requests_keep_one_admitted_batch_and_unique_offer(self):
        client = self.fake_client([result({"STATUS": {}})])
        completion = self.start(client)
        completion.request()
        await completion.wait_for_discovery()
        for _ in range(50):
            completion.request()
        self.screen.completion_batch.assert_called_once_with(["STATUS", "Ctrl-F inserts"])
        completion.accept()
        self.assertEqual((self.editor.text, self.editor.cursor), ("STATUS", 6))
        client.call.assert_awaited_once_with(10, QUERY, PROJECTION, None, read_deadline=51.0)

    async def test_identical_batch_can_be_readmitted_after_draft_or_generation_change(self):
        expected = result({"STATUS": {}})
        client = self.fake_client([expected] * 4)
        completion = self.start(client)
        completion.request()
        await completion.wait_for_discovery()
        self.screen.completion_batch.assert_called_once_with(["STATUS", "Ctrl-F inserts"])

        self.editor.key("X")
        self.editor.key("\x7f")
        completion.request()
        self.assertEqual(self.screen.completion_batch.call_count, 2)
        self.assertEqual(client.call.await_count, 1)

        completion.request(refresh=True)
        await completion.wait_for_discovery()
        self.assertEqual(self.screen.completion_batch.call_count, 3)
        completion.notification("notify_klippy_ready")
        completion.request()
        await completion.wait_for_discovery()
        self.assertEqual(self.screen.completion_batch.call_count, 4)
        self.now += 30.0
        completion.request()
        await completion.wait_for_discovery()
        self.assertEqual(self.screen.completion_batch.call_count, 5)
        self.assertTrue(all(call.args == (["STATUS", "Ctrl-F inserts"],)
                            for call in self.screen.completion_batch.call_args_list))
        self.assertEqual([args.args[1] for args in client.call.await_args_list], [QUERY] * 4)

    async def test_truncated_or_omitted_matches_cannot_create_unique_offer(self):
        for commands in (
            {"STATUS": {}, **{f"AA_{index:03}": {} for index in range(MAX_ROWS)}},
            {"STATUS": {}, "ST\x1b[2J": {}},
            {"STATUS": {}, "ST_FIXTURE_PRIVATE_KEY": {}},
        ):
            with self.subTest(rows=len(commands)):
                client = self.fake_client([result(commands)])
                completion = self.start(client)
                completion.request()
                await completion.wait_for_discovery()
                self.assertTrue(completion.catalog.limited)
                self.assertLessEqual(len(completion.catalog.names), MAX_ROWS)
                self.screen.completion_batch.assert_called_with(["Catalog limited", "STATUS"])
                self.assertIsNone(completion.offer)
                completion.accept()
                self.assertEqual((self.editor.text, self.editor.cursor), ("ST", 2))
                client.call.assert_awaited_once()

    async def test_size_boundary_and_eight_sorted_display_rows(self):
        commands = {f"ST_{index:03}": {} for index in reversed(range(MAX_ROWS))}
        client = self.fake_client([result(commands)])
        completion = self.start(client)
        completion.request()
        await completion.wait_for_discovery()
        self.assertEqual(len(completion.catalog.names), MAX_ROWS)
        self.assertFalse(completion.catalog.limited)
        self.screen.completion_batch.assert_called_once_with(
            [f"ST_{index:03}" for index in range(8)] + ["+504 more"],
        )
        self.assertIsNone(completion.offer)

    async def test_partial_catalog_counts_only_known_validated_matches(self):
        matches = [f"ST_{index:03}" for index in range(12)]
        commands = dict.fromkeys([
            *reversed(matches), "STEEL", "START", "ST_FIXTURE_PRIVATE_KEY", "ST\x1b[2J",
            *[f"AA_{index:03}" for index in range(MAX_ROWS - len(matches) - 4)],
            "ST_TRUNCATED",
        ])
        client = self.fake_client([result(commands)])
        completion = self.start(client)
        completion.request()
        await completion.wait_for_discovery()
        self.assertTrue(completion.catalog.limited)
        self.screen.completion_batch.assert_called_once_with(
            ["Catalog limited", "START", "STEEL", *matches[:6], "+6 more"],
        )
        self.assertIsNone(completion.offer)
        client.call.assert_awaited_once()

    async def test_no_matches_distinguishes_complete_and_partial_catalogs(self):
        for partial, lines in (
            (False, ["No matches"]),
            (True, ["Catalog limited", "No known matches"]),
        ):
            with self.subTest(partial=partial):
                commands = {"G28": {}}
                if partial:
                    commands["ST_FIXTURE_PRIVATE_KEY"] = {}
                client = self.fake_client([result(commands)])
                completion = self.start(client)
                self.screen.reset_mock()
                completion.request()
                await completion.wait_for_discovery()
                completion.request()
                self.screen.completion_batch.assert_called_once_with(lines)
                self.assertIsNone(completion.offer)
                client.call.assert_awaited_once()

    async def test_refused_terminal_batch_leaves_no_invisible_offer(self):
        self.screen.completion_batch.return_value = False
        client = self.fake_client([result({"STATUS": {}})])
        completion = self.start(client)
        completion.request()
        await completion.wait_for_discovery()
        self.assertIsNone(completion.offer)
        completion.accept()
        self.assertEqual((self.editor.text, self.editor.cursor), ("ST", 2))
        self.screen.completion_batch.return_value = True
        completion.request()
        completion.request()
        self.assertEqual(self.screen.completion_batch.call_count, 2)
        completion.accept()
        self.assertEqual((self.editor.text, self.editor.cursor), ("STATUS", 6))
        client.call.assert_awaited_once()

    async def test_older_draft_can_cache_without_paint_or_mutation(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def delayed_reply(*args, **kwargs):
            started.set()
            await release.wait()
            return result({"STATUS": {}})

        client = self.fake_client()
        client.call.side_effect = delayed_reply
        completion = self.start(client)
        completion.request()
        await asyncio.wait_for(started.wait(), 3)
        self.editor.key("A")
        completion.request()
        release.set()
        await completion.wait_for_discovery()
        self.assertEqual(completion.catalog.names, ("STATUS",))
        self.assertEqual((self.editor.text, self.editor.cursor), ("STA", 3))
        self.screen.completion_batch.assert_not_called()
        completion.request()
        self.assertEqual(completion.offer.suffix, "TUS")
        client.call.assert_awaited_once()

    async def test_obsolete_generation_rejects_late_reply_and_lifecycle_clears_cached_offer(self):
        for method in ("notify_klippy_shutdown", "notify_klippy_disconnected", "notify_klippy_ready"):
            with self.subTest(method=method):
                started, release = asyncio.Event(), asyncio.Event()
                call_count = 0

                async def mock_call(*args, **kwargs):
                    nonlocal call_count
                    call_count += 1
                    if call_count == 1:
                        started.set()
                        await release.wait()
                        return result({"STATUS": {}})
                    return result({"STEADY": {}})

                self.screen.reset_mock()
                client = self.fake_client()
                client.call.side_effect = mock_call
                completion = self.start(client)
                completion.request()
                await asyncio.wait_for(started.wait(), 3)
                completion.notification(method)
                release.set()
                await completion.wait_for_discovery()
                self.assertIsNone(completion.catalog)
                self.assertIsNone(completion.offer)
                self.screen.completion_batch.assert_not_called()

                completion.request()
                await completion.wait_for_discovery()
                self.assertEqual(completion.offer.suffix, "EADY")
                completion.notification(method)
                completion.accept()
                self.assertIsNone(completion.catalog)
                self.assertEqual((self.editor.text, self.editor.cursor), ("ST", 2))

    async def test_reader_end_invalidates_catalog_and_offer(self):
        client = self.fake_client([result({"STATUS": {}})])
        completion = self.start(client)
        completion.request()
        await completion.wait_for_discovery()
        self.assertEqual(completion.offer.suffix, "ATUS")
        client.reader.set_result(None)
        # The reader's registered done callback runs before the next scheduled callback.
        await asyncio.sleep(0)
        self.assertIsNone(completion.catalog)
        self.assertIsNone(completion.offer)

    async def test_missing_result_leaves_existing_draft_intact(self):
        client = self.fake_client([result(None)])
        completion = self.start(client)
        completion.request()
        await completion.wait_for_discovery()
        self.screen.completion_batch.assert_called_once_with(["Completion unavailable"])
        self.assertIsNone(completion.catalog)
        self.assertEqual((self.editor.text, self.editor.cursor), ("ST", 2))
        client.call.assert_awaited_once()


class CompletionWireTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_shot_query_preserves_an_existing_subscription_and_console(self):
        methods, status_deliveries, console = [], [], []
        subscriptions = {}
        subscribed = {"objects": {"toolhead": ["position"]}}

        async def handler(socket):
            async for frame in socket:
                request = json.loads(frame)
                methods.append((request["method"], request["params"]))
                if request["method"] == "printer.objects.subscribe":
                    subscriptions.update(request["params"])
                    await respond(socket, request, {"status": {}})
                elif request["method"] == QUERY:
                    update = {"toolhead": {"position": [0, 0, 0, 0]}}
                    if subscriptions == subscribed:
                        await socket.send(json.dumps({
                            "jsonrpc": "2.0", "method": "notify_status_update", "params": [update, 0.0],
                        }))
                        status_deliveries.append(update)
                    await notify(socket, "// existing synthetic console")
                    await respond(socket, request, result({"STATUS": {}}))
                else:
                    self.fail(f"Unexpected peer method {request['method']}")

        async with moonraker(handler) as url:
            async with Moonraker(url, {}, 2, console.append) as client:
                await client.call(1, "printer.objects.subscribe", subscribed, 2)
                editor = draft("ST")
                screen = Mock()
                completion = Completion(client, count(2), editor, screen, "")
                try:
                    completion.request()
                    await completion.wait_for_discovery()
                    completion.accept()
                    self.assertEqual((editor.text, editor.cursor), ("STATUS", 6))
                finally:
                    await completion.close()
        self.assertEqual(methods, [("printer.objects.subscribe", subscribed), (QUERY, PROJECTION)])
        self.assertEqual(subscriptions, subscribed)
        self.assertEqual(len(status_deliveries), 1)
        self.assertEqual(console, ["// existing synthetic console"])

    async def test_lifecycle_notification_before_reply_invalidates_that_wire_generation(self):
        requests = []

        async def handler(socket):
            first = await receive(socket)
            requests.append((first["id"], first["method"], first["params"]))
            await socket.send(json.dumps({
                "jsonrpc": "2.0", "method": "notify_klippy_ready",
            }))
            await respond(socket, first, result({"STATUS": {}}))
            second = await receive(socket)
            requests.append((second["id"], second["method"], second["params"]))
            await respond(socket, second, result({"STEADY": {}}))
            await socket.wait_closed()

        async with moonraker(handler) as url:
            async with Moonraker(url, {}, 2, None) as client:
                editor = draft("ST")
                screen = Mock()
                completion = Completion(client, count(1), editor, screen, "")
                try:
                    completion.request()
                    await completion.wait_for_discovery()
                    screen.completion_batch.assert_not_called()
                    self.assertIsNone(completion.catalog)
                    completion.request()
                    await completion.wait_for_discovery()
                    self.assertEqual(completion.catalog.names, ("STEADY",))
                    screen.completion_batch.assert_called_once_with(["STEADY", "Ctrl-F inserts"])
                    self.assertEqual((editor.text, editor.cursor), ("ST", 2))
                finally:
                    await completion.close()
        self.assertEqual(requests, [(1, QUERY, PROJECTION), (2, QUERY, PROJECTION)])

    async def test_http_rejection_never_opens_discovery_connection(self):
        upgrades = []

        async def handler(socket):
            upgrades.append(socket.request.path)

        def refuse(connection, request):
            return connection.respond(HTTPStatus.UNAUTHORIZED, SECRET)

        async with moonraker(handler, process_request=refuse) as url:
            with self.assertRaises(ClientError) as error:
                async with Moonraker(url, {"X-Api-Key": SECRET}, 2, None):
                    self.fail("Unauthorized peer reached completion transport")
        self.assertEqual(error.exception.exit_code, 4)
        self.assertNotIn(SECRET, str(error.exception))
        self.assertEqual(upgrades, [])

    async def test_oversized_result_drops_connection_without_discarding_draft(self):
        requests = []

        async def handler(socket):
            request = await receive(socket)
            requests.append((request["method"], request["params"]))
            await respond(socket, request, result({"STATUS": "x" * MAX_MESSAGE_BYTES}))
            await socket.wait_closed()

        async with moonraker(handler) as url:
            async with Moonraker(url, {}, 2, None) as client:
                editor = draft("ST")
                screen = Mock()
                completion = Completion(client, count(1), editor, screen, "")
                try:
                    completion.request()
                    await completion.wait_for_discovery()
                    with self.assertRaisesRegex(ClientError, "exceeded"):
                        await client.reader
                    self.assertIsNone(completion.catalog)
                    self.assertIsNone(completion.offer)
                    self.assertEqual((editor.text, editor.cursor), ("ST", 2))
                finally:
                    await completion.close()
        self.assertEqual(requests, [(QUERY, PROJECTION)])

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL CLI required for the local TLS fixture")
    async def test_wss_rejection_and_authenticated_rpc_error_keep_the_draft_private(self):
        requests = []

        async def handler(socket):
            request = await receive(socket)
            requests.append((socket.request.headers.get("X-Api-Key"),
                             request["method"], request["params"]))
            await reject(socket, request, 403, f"Rejected {SECRET} with \x1b[2J")

        with tempfile.TemporaryDirectory() as directory:
            cert = Path(directory, "cert.pem")
            key = Path(directory, "key.pem")
            config = Path(directory, "openssl.cnf")
            config.write_text(
                "[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=extensions\n"
                "[dn]\nCN=127.0.0.1\n[extensions]\nsubjectAltName=IP:127.0.0.1\n"
            )
            await asyncio.to_thread(
                subprocess.run,
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                 "-config", str(config), "-keyout", str(key), "-out", str(cert)],
                check=True, capture_output=True, timeout=10,
            )
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            loop = asyncio.get_running_loop()
            debug = loop.get_debug()
            # The rejected handshake can leave a connection-reset report
            # pending on the server until its context has shut down.
            loop.set_debug(False)
            try:
                async with moonraker(handler, ssl=context) as url:
                    url = url.replace("ws:", "wss:", 1)
                    headers = {"X-Api-Key": SECRET}
                    with self.assertRaisesRegex(ClientError, "could not open"):
                        async with Moonraker(url, headers, 2, None):
                            self.fail("Untrusted TLS peer reached completion transport")
                    self.assertEqual(requests, [])
                    with patch.dict(os.environ, {"SSL_CERT_FILE": str(cert)}):
                        async with Moonraker(url, headers, 2, None) as client:
                            editor = draft("ST")
                            screen = Mock()
                            completion = Completion(client, count(1), editor, screen, SECRET)
                            try:
                                completion.request()
                                await completion.wait_for_discovery()
                                screen.completion_batch.assert_called_once_with(["Completion unavailable"])
                                self.assertEqual((editor.text, editor.cursor), ("ST", 2))
                                self.assertIsNone(completion.catalog)
                            finally:
                                await completion.close()
            finally:
                loop.set_debug(debug)
        self.assertEqual(requests, [(SECRET, QUERY, PROJECTION)])
