"""Loopback checks for the workbench's scheduled read-only catalog."""

import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from klipipe.completion import MAX_ROWS
from klipipe.observation import HISTORY_LIMIT
from klipipe.workbench._catalog import CatalogStatus
from klipipe.workbench._model import ConnectionState, KlippyState
from klipipe.workbench._rpc import require_read_request

from .mock_moonraker import reject, respond
from .test_workbench_transport import Peer, message, run_peer, status, until


_CATALOG = "printer.objects.query"
_CATALOG_PARAMS = {"objects": {"gcode": ["commands"]}}
_SUBSCRIBE = "printer.objects.subscribe"
_HISTORY = "server.gcode_store"
_SECRET = "FIXTURE_CATALOG_SECRET"


def result(commands):
    return {"status": {"gcode": {"commands": commands}}}


class CatalogPeer(Peer):
    def __init__(self, commands=None, *, hold=()):
        super().__init__(hold=hold)
        self.commands = commands if commands is not None else {"M105": "Remote help"}
        self.catalog_times = []

    async def reply(self, connection, request, value=None):
        if request["method"] == _CATALOG and value is None:
            self.catalog_times.append(asyncio.get_running_loop().time())
            value = result(self.commands)
        await super().reply(connection, request, value)

    async def refuse(self, connection, request, code):
        self.pending.discard((connection, request["id"]))
        await reject(self.sockets[connection - 1], request, code,
                     "private raw RPC rejection " + _SECRET)


class WorkbenchCatalogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"MOONRAKER_API_KEY": _SECRET, "MOONRAKER_ACCESS_TOKEN": ""})
        env.start()
        self.addCleanup(env.stop)

    def record(self, peer, **measures):
        methods = Counter(peer.methods())
        self.assertTrue(set(methods) <= {
            "server.websocket.id", "server.info", "printer.objects.list", "printer.info",
            _SUBSCRIBE, _HISTORY, _CATALOG,
        })
        self.assertEqual(peer.peak_pending, 1)
        for _, req in peer.receipts:
            if req["method"] == _CATALOG:
                self.assertEqual(req["params"], _CATALOG_PARAMS)
        folder = os.getenv("KLIP_WORKBENCH_EVIDENCE")
        if folder:
            path = Path(folder)
            path.mkdir(parents=True, exist_ok=True)
            (path / f"{self._testMethodName}.json").write_text(json.dumps({
                "requests": peer.receipts, "max_in_flight": peer.peak_pending,
                "method_counts": methods, **measures,
            }, indent=2) + "\n")

    async def test_accepted_query_is_on_demand_bounded_and_cached(self):
        commands = {
            "m105": "private command description " + _SECRET,
            "M105": "duplicate",
            "EXPOSE_" + _SECRET: "hidden",
            "SET_COLOR\x1b]2;unexpected\x07": "invalid",
            "A" * 70: "invalid",
            "Café": "invalid",
        }
        commands.update({f"DEMO_{n}": None for n in range(MAX_ROWS * 2)})
        peer = CatalogPeer(commands, hold=(_CATALOG,))
        async with run_peer(peer) as (store, observer, _):
            await until(lambda: store.snapshot().baseline_received)
            self.assertEqual(store.snapshot().catalog.status, CatalogStatus.IDLE)
            self.assertNotIn(_CATALOG, peer.methods())
            self.assertTrue(await asyncio.to_thread(observer.request_catalog))
            number, request = (await until(lambda: peer.waiting))[0]
            self.assertEqual(store.snapshot().catalog.status, CatalogStatus.LOADING)
            for _ in range(25):
                observer.request_catalog(refresh=True)
                await asyncio.sleep(0)
            self.assertEqual(peer.methods().count(_CATALOG), 1)
            await peer.reply(number, request)
            await until(lambda: store.snapshot().catalog.status is CatalogStatus.READY)
            view = store.snapshot().catalog
            self.assertTrue(view.limited)
            self.assertEqual(len(view.names), MAX_ROWS - 5)
            self.assertIn("M105", view.names)
            self.assertNotIn(_SECRET, repr(view))
            self.assertNotIn("private command description", repr(view))
            self.assertNotIn("unexpected", repr(view))
            self.assertIsNotNone(view.expires_at)
            for _ in range(5):
                observer.request_catalog()
                await asyncio.sleep(0)
            self.assertEqual(peer.methods().count(_CATALOG), 1)
            self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)
            self.assertEqual(len(peer.sockets), 1)
            self.record(peer, names=len(view.names), limited=view.limited)
        self.assertFalse(observer.request_catalog())

    async def test_queued_catalog_expires_without_dispatch_during_pending_history(self):
        peer = CatalogPeer(hold=(_HISTORY,))
        async with run_peer(peer) as (store, observer, _):
            number, request = (await until(lambda: peer.waiting))[0]
            self.assertTrue(store.snapshot().baseline_received)
            begin = asyncio.get_running_loop().time()
            self.assertTrue(observer.request_catalog())
            await until(lambda: store.snapshot().catalog.status is CatalogStatus.LOADING)
            await until(lambda: store.snapshot().catalog.status is CatalogStatus.TIMED_OUT)
            elapsed = asyncio.get_running_loop().time() - begin
            self.assertGreaterEqual(elapsed, .95)
            self.assertLess(elapsed, 1.35)
            self.assertEqual(peer.methods().count(_CATALOG), 0)
            await peer.reply(number, request)
            await until(lambda: peer.methods().count(_HISTORY) >= 2)
            self.assertEqual(peer.methods().count(_CATALOG), 0)
            self.assertTrue(store.snapshot().baseline_received)
            self.record(peer, queued_timeout_seconds=elapsed, dispatches=0)

    async def test_absolute_deadline_includes_queue_and_late_response_is_ignored(self):
        peer = CatalogPeer(hold=(_HISTORY, _CATALOG))
        # Keep the next history tick outside this race so the mock's wire
        # counter measures overlap before the request expires, independent
        # of the peer retaining a reply that the client has already retired.
        with patch("klipipe.workbench.transport.POLL_INTERVAL", 2):
            async with run_peer(peer) as (store, observer, _):
                number, history = (await until(lambda: peer.waiting))[0]
                start = asyncio.get_running_loop().time()
                observer.request_catalog()
                await until(lambda: store.snapshot().catalog.status is CatalogStatus.LOADING)
                await asyncio.sleep(.6)
                await peer.reply(number, history)
                await until(lambda: len(peer.waiting) == 2)
                _, catalog = peer.waiting[1]
                sent = asyncio.get_running_loop().time() - start
                await until(lambda: store.snapshot().catalog.status is CatalogStatus.TIMED_OUT)
                elapsed = asyncio.get_running_loop().time() - start
                self.assertGreaterEqual(elapsed, .95)
                self.assertLess(elapsed, 1.35)
                self.assertGreater(sent, .58)
                await peer.reply(number, catalog, result({"REPLY_AFTER_DEADLINE": None}))
                await status(peer.sockets[0], {"extruder": {"temperature": 61}}, 4)
                await until(lambda: store.snapshot().field("extruder", "temperature").value == 61)
                self.assertEqual(store.snapshot().catalog.status, CatalogStatus.TIMED_OUT)
                self.assertEqual(store.snapshot().catalog.names, ())
                self.assertNotIn("REPLY_AFTER_DEADLINE", repr(store.snapshot()))
                self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)
                self.record(peer, elapsed_seconds=elapsed, sent_seconds=sent)

    async def test_lifecycle_resets_loading_and_a_late_reply_cannot_cross_generation(self):
        peer = CatalogPeer(hold=(_CATALOG,))
        async with run_peer(peer) as (store, observer, _):
            await until(lambda: store.snapshot().baseline_received)
            before = store.snapshot().generation
            observer.request_catalog()
            number, request = (await until(lambda: peer.waiting))[0]
            await message(peer.sockets[0], "notify_klippy_shutdown", None)
            await until(lambda: store.snapshot().klippy is KlippyState.SHUTDOWN)
            self.assertEqual(store.snapshot().catalog.status, CatalogStatus.IDLE)
            await message(peer.sockets[0], "notify_klippy_ready", None)
            await until(lambda: store.snapshot().klippy is KlippyState.READY)
            after = store.snapshot().generation
            self.assertNotEqual(before, after)
            await peer.reply(number, request, result({"OLD_GENERATION_NAME": None}))
            await until(lambda: store.snapshot().baseline_received)
            self.assertEqual(store.snapshot().catalog.status, CatalogStatus.IDLE)
            self.assertNotIn("OLD_GENERATION_NAME", repr(store.snapshot()))
            observer.request_catalog()
            await until(lambda: store.snapshot().catalog.status is CatalogStatus.READY)
            self.assertEqual(store.snapshot().catalog.names, ("M105",))
            self.assertEqual(peer.methods().count(_SUBSCRIBE), 2)
            self.assertEqual(peer.methods().count(_CATALOG), 2)
            self.record(peer, klippy_generation_before=before.klippy, klippy_generation_after=after.klippy)

    async def test_optional_catalog_rejection_preserves_subscription(self):
        peer = CatalogPeer(hold=(_CATALOG, _CATALOG))
        async with run_peer(peer) as (store, observer, _):
            await until(lambda: store.snapshot().baseline_received)
            observer.request_catalog()
            number, first = (await until(lambda: peer.waiting))[0]
            await peer.refuse(number, first, -32601)
            await until(lambda: store.snapshot().catalog.status is CatalogStatus.UNAVAILABLE)
            self.assertNotIn("private raw RPC rejection", repr(store.snapshot()))
            self.assertTrue(store.snapshot().baseline_received)
            observer.request_catalog(refresh=True)
            await until(lambda: len(peer.waiting) == 2)
            _, second = peer.waiting[1]
            await peer.reply(number, second, {"status": {"gcode": {"commands": []}}})
            await until(lambda: store.snapshot().catalog.status is CatalogStatus.UNAVAILABLE)
            self.assertEqual(store.snapshot().connection, ConnectionState.CONNECTED)
            self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)
            self.assertEqual(len(peer.sockets), 1)
            self.record(peer, catalog_status="unavailable", telemetry_baseline=True)

    async def test_catalog_cache_expires_without_querying_again(self):
        peer = CatalogPeer()
        with patch("klipipe.workbench.transport.CATALOG_SECONDS", .1):
            async with run_peer(peer) as (store, observer, _):
                await until(lambda: store.snapshot().baseline_received)
                observer.request_catalog()
                await until(lambda: store.snapshot().catalog.status is CatalogStatus.READY)
                await until(lambda: store.snapshot().catalog.status is CatalogStatus.EXPIRED)
                self.assertEqual(store.snapshot().catalog.names, ())
                self.assertEqual(peer.methods().count(_CATALOG), 1)
                self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)

    async def test_observation_disclosure_changes_future_events_and_clears_excerpts(self):
        peer = Peer()
        async with run_peer(peer) as (store, observer, _):
            await until(lambda: store.snapshot().baseline_received)
            sock = peer.sockets[0]
            await message(sock, "notify_gcode_response", ["metadata fixture"])
            await until(lambda: any(e.observation is not None and
                                    e.observation.event_type == "response_observed"
                                    for e in store.snapshot().events))
            await asyncio.to_thread(observer.set_observation_text, True)
            raw = "x" * 499 + _SECRET + "\x1b]2;synthetic\x07"
            await message(sock, "notify_gcode_response", [raw])
            await until(lambda: any(e.observation and e.observation.excerpt
                                    for e in store.snapshot().events))
            texts = [e.observation.excerpt for e in store.snapshot().events if
                     e.observation and e.observation.excerpt is not None]
            self.assertEqual(len(texts), 1)
            self.assertIn("[redacted]", texts[0])
            self.assertNotIn("\x1b", texts[0])
            self.assertNotIn("FIXTURE_", texts[0])
            observer.set_observation_text(False)
            await until(lambda: not any(e.observation and e.observation.excerpt
                                        for e in store.snapshot().events))
            self.assertEqual(len([e for e in store.snapshot().events if
                                  e.observation and e.observation.event_type == "response_observed"]), 2)
            self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)
            self.assertNotIn(_CATALOG, peer.methods())

    def test_catalog_allowlist_does_not_accept_rpc_or_query_variants(self):
        require_read_request(_CATALOG, _CATALOG_PARAMS)
        require_read_request(_CATALOG, {"objects": {"heaters": ["available_heaters", "available_sensors"]}})
        require_read_request(_HISTORY, {"count": HISTORY_LIMIT})
        for method, params in (
            (_CATALOG, {"objects": {"gcode": None}}),
            (_CATALOG, {"objects": {"gcode": ["commands", "other"]}}),
            (_CATALOG, {"objects": {"gcode": ["commands"], "toolhead": ["position"]}}),
            (_CATALOG, {"objects": {"gcode": ["commands"]}, "respond": True}),
            ("printer.gcode.script", {"script": "HELP"}),
            ("printer.emergency_stop", {}),
        ):
            with self.subTest(method=method, params=params), self.assertRaises(ValueError):
                require_read_request(method, params)
