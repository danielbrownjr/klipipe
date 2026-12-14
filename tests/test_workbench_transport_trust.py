"""Synthetic peer receipts for the PHASEGLASS observer's trust boundary."""

import asyncio
from http import HTTPStatus
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from klipipe.errors import ClientError
from klipipe.observation import HISTORY_LIMIT
from klipipe.workbench._model import ConnectionState, KlippyState
from klipipe.workbench._rpc import require_read_request
from klipipe.workbench.events import EventKind
from klipipe.workbench.state import StateStore
from klipipe.workbench.transport import ObserverTransport, TransportOutcome

from .mock_moonraker import moonraker, notify, receive, reject, respond


_KEY = "synthetic-phaseglass-trust-fixture-key"
_AUTH = {"MOONRAKER_API_KEY": _KEY, "MOONRAKER_ACCESS_TOKEN": ""}


class WorkbenchTransportTrustTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, _AUTH)
        env.start()
        self.addCleanup(env.stop)
        self.store = StateStore()
        self.backoff = AsyncMock(side_effect=AssertionError("terminal failure retried"))

    async def run_observer(self, observer):
        try:
            return await asyncio.wait_for(observer.run(), 5)
        finally:
            observer.stop()

    def assert_rejected(self, state):
        view = self.store.snapshot()
        self.assertIs(view.connection, state)
        self.assertIs(view.klippy, KlippyState.UNKNOWN)
        self.assertIsNone(view.capabilities)
        self.assertFalse(view.baseline_received)
        self.assertFalse(any(event.kind in (EventKind.CONSOLE, EventKind.HISTORY) for event in view.events))
        self.assertNotIn(_KEY, repr(view))
        self.backoff.assert_not_awaited()

    async def test_http_auth_rejection_terminates_without_open_or_retry(self):
        for status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
            with self.subTest(status=status):
                upgrades, streams = [], []
                self.store = StateStore()

                async def handler(socket):
                    streams.append(socket)

                def deny(connection, request):
                    upgrades.append((request.path, request.headers.get("X-Api-Key")))
                    return connection.respond(status, "private-peer-response " + _KEY)

                async with moonraker(handler, process_request=deny) as url:
                    outcome = await self.run_observer(ObserverTransport(url, self.store, sleep=self.backoff))
                self.assertIs(outcome, TransportOutcome.AUTH_REJECTED)
                self.assertEqual(upgrades, [("/websocket", _KEY)])
                self.assertEqual(streams, [])
                self.assert_rejected(ConnectionState.AUTH_REJECTED)
                self.assertNotIn("private-peer-response", repr(self.store.snapshot()))

    async def test_probe_auth_rejection_discards_pre_authorization_notifications(self):
        requests = []

        async def handler(socket):
            await notify(socket, "untrusted-before-auth " + _KEY)
            await socket.send(json.dumps({"jsonrpc": "2.0", "method": "notify_klippy_ready"}))
            request = await receive(socket)
            requests.append((request["method"], request["params"]))
            await reject(socket, request, -32602, "Unauthorized")
            async for frame in socket:
                request = json.loads(frame)
                requests.append((request["method"], request["params"]))

        async with moonraker(handler) as url:
            outcome = await self.run_observer(ObserverTransport(url, self.store, sleep=self.backoff,
                                                               show_observation_text=True))
        self.assertIs(outcome, TransportOutcome.AUTH_REJECTED)
        self.assertEqual(requests, [("server.websocket.id", {})])
        self.assert_rejected(ConnectionState.AUTH_REJECTED)
        self.assertNotIn("untrusted-before-auth", repr(self.store.snapshot()))

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL CLI required for the local TLS fixture")
    async def test_untrusted_loopback_tls_certificate_terminates_without_retry(self):
        application_requests = []

        async def handler(socket):
            application_requests.append(socket)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            cert, key, config = (path / name for name in ("cert.pem", "key.pem", "openssl.cnf"))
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
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            loop = asyncio.get_running_loop()
            previous_handler = loop.get_exception_handler()
            handshake_rejections = []
            unexpected_errors = []

            def handle_fixture_error(active_loop, context):
                exc = context.get("exception")
                certificate_alert = (isinstance(exc, ssl.SSLError)
                                     and exc.reason in ("TLSV1_ALERT_UNKNOWN_CA",
                                                        "SSLV3_ALERT_BAD_CERTIFICATE"))
                if (context.get("message") == "Error on transport creation for incoming connection"
                        and (isinstance(exc, ConnectionResetError) or certificate_alert)):
                    handshake_rejections.append(type(exc).__name__)
                    return
                unexpected_errors.append(context.get("message"))
                if previous_handler is None:
                    active_loop.default_exception_handler(context)
                else:
                    previous_handler(active_loop, context)

            loop.set_exception_handler(handle_fixture_error)
            try:
                async with moonraker(handler, ssl=tls) as url:
                    observer = ObserverTransport(url.replace("ws:", "wss:", 1), self.store, sleep=self.backoff)
                    outcome = await self.run_observer(observer)
            finally:
                loop.set_exception_handler(previous_handler)
        self.assertIs(outcome, TransportOutcome.TLS_FAILED)
        self.assertEqual(unexpected_errors, [])
        self.assertLessEqual(len(handshake_rejections), 1)
        self.assertEqual(application_requests, [])
        self.assert_rejected(ConnectionState.TLS_FAILED)

    async def test_upgrade_redirect_never_dials_destination_or_forwards_credentials(self):
        first_requests, redirected_connections = [], []

        async def handler(socket):
            first_requests.append(("unexpected upgrade", None))

        async def target(_reader, writer):
            redirected_connections.append(True)
            writer.close()
            await writer.wait_closed()

        def redirect(connection, request):
            first_requests.append((request.path, request.headers.get("X-Api-Key")))
            response = connection.respond(HTTPStatus.FOUND, "test redirect")
            response.headers["Location"] = destination
            return response

        async def stop_at_retry(_delay):
            observer.stop()

        target_server = await asyncio.start_server(target, "127.0.0.1", 0)
        async with target_server:
            port = target_server.sockets[0].getsockname()[1]
            destination = f"ws://127.0.0.1:{port}/websocket"
            async with moonraker(handler, process_request=redirect) as url:
                observer = ObserverTransport(url, self.store, sleep=stop_at_retry)
                outcome = await self.run_observer(observer)
        self.assertIs(outcome, TransportOutcome.STOPPED)
        self.assertEqual(first_requests, [("/websocket", _KEY)])
        self.assertEqual(redirected_connections, [])
        self.assertEqual(self.store.snapshot().generation.connection, 1)

    async def test_remote_cleartext_with_credentials_is_rejected_before_constructing_transport(self):
        # Test-Net address remains offline. Constructing Moonraker would fail the test.
        with patch("klipipe.workbench.transport.Moonraker") as client:
            with self.assertRaises(ClientError) as rejected:
                observer = ObserverTransport("ws://192.0.2.1:7125/websocket", self.store)
                await self.run_observer(observer)
            client.assert_not_called()
        self.assertEqual(rejected.exception.exit_code, 4)
        self.assertEqual(self.store.snapshot().generation.connection, 0)

    def test_private_rpc_policy_has_no_dispatch_for_mutations_or_overbroad_reads(self):
        blocked = [
            ("printer.gcode.script", {"script": "INERT_TEST"}),
            ("printer.emergency_stop", {}),
            ("server.files.list", {}),
            ("machine.services.restart", {"service": "fixture"}),
            ("server.exception.clear", {}),
            ("server.exception.raise", {}),
            ("printer.objects.subscribe", {"objects": {"extruder": ["temperature"]}}),
            ("printer.objects.query", {"objects": {"configfile": ["settings"]}}),
            ("printer.objects.query", {"objects": {"gcode_macro FIXTURE": None}}),
            ("printer.objects.query", {"objects": {"heaters": None}}),
            ("printer.objects.query", {"objects": {"heaters": ["available_heaters", "available_monitors"]}}),
            ("printer.objects.query", {"objects": {"heaters": ["available_heaters", "available_sensors"],
                                                   "configfile": ["settings"]}}),
            ("server.gcode_store", {"count": HISTORY_LIMIT + 1}),
            ("server.gcode_store", {"count": float(HISTORY_LIMIT)}),
            ("server.info", {"raw": True}),
            ("printer.info", {"client_info": {"name": "synthetic-fixture"}}),
            ("server.websocket.id", {"token": "synthetic-fixture"}),
        ]
        for method, params in blocked:
            with self.subTest(method=method, params=params), self.assertRaises(ValueError):
                require_read_request(method, params)

        for method, params in (
            ("server.websocket.id", {}),
            ("server.info", {}),
            ("printer.info", {}),
            ("printer.objects.list", {}),
            ("printer.objects.query", {"objects": {"heaters": ["available_heaters", "available_sensors"]}}),
            ("server.gcode_store", {"count": HISTORY_LIMIT}),
        ):
            require_read_request(method, params)

    async def test_healthy_peer_receives_only_expected_read_only_projection(self):
        requests = []
        seen = asyncio.Event()
        projection = {"extruder": ["temperature", "target", "power"],
                      "virtual_sdcard": ["progress", "is_active"]}
        expected = {
            "server.websocket.id": ({}, {"websocket_id": 1}),
            "server.info": ({}, {"klippy_state": "ready", "klippy_connected": True}),
            "printer.info": ({}, {"software_version": "test-fixture"}),
            "printer.objects.list": ({}, {"objects": ["heaters", "extruder", "virtual_sdcard", "configfile",
                                                      "gcode_macro HIDDEN"]}),
            "printer.objects.query": (
                {"objects": {"heaters": ["available_heaters", "available_sensors"]}},
                {"status": {"heaters": {"available_heaters": ["extruder"], "available_sensors": []}}},
            ),
            "printer.objects.subscribe": ({"objects": projection}, {"eventtime": 1.0, "status": {}}),
            "server.gcode_store": ({"count": HISTORY_LIMIT}, {"gcode_store": []}),
        }

        async def handler(socket):
            async for frame in socket:
                request = json.loads(frame)
                method = request["method"]
                requests.append((method, request["params"]))
                if method not in expected:
                    await reject(socket, request, -32601, "unexpected synthetic fixture request")
                    break
                await respond(socket, request, expected[method][1])
                methods = {name for name, _ in requests}
                if {"printer.objects.subscribe", "server.gcode_store"} <= methods:
                    seen.set()

        async with moonraker(handler) as url:
            observer = ObserverTransport(url, self.store, sleep=self.backoff)
            running = asyncio.create_task(observer.run())
            try:
                await asyncio.wait_for(seen.wait(), 5)
            finally:
                observer.stop()
                await asyncio.wait_for(running, 5)
        self.assertEqual(requests[0], ("server.websocket.id", {}))
        self.assertEqual(len(requests), len({method for method, _ in requests}))
        for method, params in requests:
            self.assertIn(method, expected)
            self.assertEqual(params, expected[method][0])
        self.assertLessEqual(set(expected) - {name for name, _ in requests}, {"printer.info"})
