"""Loopback protocol, lifecycle and scheduling checks for PHASEGLASS Stage 2."""

import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from http import HTTPStatus
import json
import os
from pathlib import Path
from time import monotonic
import unittest
from unittest.mock import patch

from websockets.exceptions import ConnectionClosedError

from klipipe.client import MAX_MESSAGE_BYTES
from klipipe.workbench._model import ConnectionState, FieldState, KlippyState
from klipipe.workbench._rpc import ReadRPC
from klipipe.workbench.provider import GenericMoonrakerProvider
from klipipe.workbench.state import StateStore
from klipipe.workbench.transport import ObserverTransport, TransportOutcome

from .mock_moonraker import moonraker, notify, reject, respond


_KEY = "fixture-phaseglass-secret"
_SUBSCRIBE = "printer.objects.subscribe"
_HISTORY = "server.gcode_store"
_LIST = "printer.objects.list"
_BASE = {"extruder": {"temperature": 45.0, "target": 0.0, "power": 0.0},
         "heater_bed": {"temperature": 30.0},
         "webhooks": {"state": "ready"}}


async def until(check, *, timeout=5):
    async def wait():
        while not (result := check()):
            await asyncio.sleep(.005)
        return result

    return await asyncio.wait_for(wait(), timeout)


async def message(socket, method, params):
    await socket.send(json.dumps({"jsonrpc": "2.0", "method": method, "params": params}))


async def status(socket, values, eventtime):
    await message(socket, "notify_status_update", [values, eventtime])


class Peer:
    """A stock-shaped peer with independently receivable held requests."""

    def __init__(self, *, hold=()):
        self.hold = list(hold)
        self.sockets = []
        self.pending = set()
        self.peak_pending = 0
        self.receipts = []
        self.waiting = []
        self.closed = []
        self.subscriptions = {}

    async def __call__(self, socket):
        connection = len(self.sockets) + 1
        self.sockets.append(socket)
        try:
            async for frame in socket:
                request = json.loads(frame)
                method = request["method"]
                self.receipts.append((connection, request))
                self.pending.add((connection, request["id"]))
                self.peak_pending = max(self.peak_pending, len(self.pending))
                if method in self.hold:
                    self.hold.remove(method)
                    self.waiting.append((connection, request))
                    continue
                await self.reply(connection, request)
        except ConnectionClosedError as exc:
            # The oversized-frame case deliberately causes a WebSocket 1009.
            if exc.rcvd is None or exc.rcvd.code != 1009:
                raise
        finally:
            self.closed.append(connection)
            self.pending = {item for item in self.pending if item[0] != connection}

    async def reply(self, connection, request, value=None):
        method = request["method"]
        if method == _SUBSCRIBE:
            # A new subscription replaces all earlier registrations for this socket.
            self.subscriptions[connection] = request["params"]["objects"]
            if value is None:
                value = self.projected(_BASE, self.subscriptions[connection])
                value = {"status": value, "eventtime": 1.0}
        elif value is None:
            value = {
                "server.websocket.id": {"websocket_id": connection},
                "server.info": {"klippy_state": "ready"},
                "printer.info": {"software_version": f"test-klippy-{connection}"},
                _LIST: {"objects": ["extruder", "heater_bed", "webhooks", "u1_vendor_object"]},
                _HISTORY: {"gcode_store": []},
            }[method]
        self.pending.discard((connection, request["id"]))
        await respond(self.sockets[connection - 1], request, value)

    def methods(self):
        return [request["method"] for _, request in self.receipts]

    @staticmethod
    def projected(values, projection):
        return {name: {field: value for field, value in values[name].items() if field in fields}
                for name, fields in projection.items() if name in values}


@asynccontextmanager
async def run_peer(peer, *, clock=monotonic, **options):
    store = StateStore(clock=clock)
    async with moonraker(peer) as url:
        observer = ObserverTransport(url, store, clock=clock, **options)
        task = asyncio.create_task(observer.run())
        try:
            yield store, observer, task
        finally:
            observer.stop()
            await asyncio.wait_for(task, 5)


class WorkbenchTransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"MOONRAKER_API_KEY": _KEY, "MOONRAKER_ACCESS_TOKEN": ""})
        environment.start()
        self.addCleanup(environment.stop)
        self.evidence = {}

    def tearDown(self):
        out = os.getenv("KLIP_WORKBENCH_EVIDENCE")
        if out and self.evidence:
            path = Path(out)
            path.mkdir(exist_ok=True, parents=True)
            (path / f"{self._testMethodName}.json").write_text(
                json.dumps(self.evidence, indent=2, allow_nan=False) + "\n",
            )

    def record(self, peer, **values):
        self.evidence.update(receipts=peer.receipts, peak_pending=peer.peak_pending, **values)
        self.assertEqual(peer.peak_pending, 1)
        self.assertNotIn("printer.gcode.script", peer.methods())
        self.assertNotIn("printer.emergency_stop", peer.methods())

    async def test_replacement_fences_delayed_replies_and_preserves_post_reply_delta(self):
        peer = Peer(hold=(_SUBSCRIBE, _SUBSCRIBE))
        async with run_peer(peer) as (store, observer, _):
            await until(lambda: len(peer.waiting) == 1)
            first_connection, first = peer.waiting[0]
            socket = peer.sockets[0]
            observer.select_objects(frozenset({"extruder"}))
            await status(socket, {"extruder": {"temperature": 445}}, 1.8)
            await peer.reply(first_connection, first)
            await until(lambda: len(peer.waiting) == 2)
            self.assertFalse(store.snapshot().baseline_received)
            self.assertIsNot(store.snapshot().field("extruder", "temperature").state, FieldState.REPORTED)
            self.assertEqual(set(peer.subscriptions[1]), {"extruder", "heater_bed", "webhooks"})
            _, second = peer.waiting[1]
            await status(socket, {"extruder": {"temperature": 470}}, 2.1)
            await peer.reply(1, second, {"status": {"extruder": {"temperature": 201.5}}, "eventtime": 2.0})
            await respond(socket, first, {"status": {"extruder": {"temperature": 480}}, "eventtime": 3.0})
            await status(socket, {"extruder": {"temperature": 460}}, 1.9)
            await status(socket, {"extruder": {"temperature": 490}, "heater_bed": {"temperature": 9}}, 2.1)
            await status(socket, {"extruder": {"target": 220}}, 2.2)
            await until(lambda: store.snapshot().field("extruder", "target").value == 220)
            view = store.snapshot()
            field = view.field("extruder", "temperature")
            self.assertEqual(field.value, 201.5)
            self.assertIs(field.state, FieldState.REPORTED)
            self.assertGreaterEqual(view.last_message_monotonic, field.received_monotonic)
            self.assertIs(view.field("heater_bed", "temperature").state, FieldState.UNSUPPORTED)
            self.assertEqual(set(peer.subscriptions[1]), {"extruder", "webhooks"})
            self.assertEqual([s.temperature for s in view.histories["extruder"]], [201.5, 201.5])

            # Requests for already covered or unknown objects don't replace the wire projection.
            observer.select_objects(frozenset({"extruder", "u1_vendor_object"}))
            await until(lambda: _HISTORY in peer.methods())
            self.assertEqual(Counter(peer.methods())[_SUBSCRIBE], 2)
            old = view.last_message_monotonic
            await message(socket, "console", {"private": "hidden by the unknown-method counter"})
            await until(lambda: store.snapshot().unknown_events == 1)
            view = store.snapshot()
            self.assertGreater(view.last_message_monotonic, old)
            self.assertEqual(view.field("extruder", "temperature"), field)
            self.assertNotIn("hidden by the unknown-method counter", repr(view))
            self.record(peer, generation=[view.generation.connection, view.generation.klippy],
                        baseline_temperature=field.value, target=view.field("extruder", "target").value,
                        unknown_events=view.unknown_events)

    async def test_obsolete_projection_rejection_keeps_current_generation_unless_auth_fails(self):
        for code in (-32601, 403):
            with self.subTest(code=code):
                peer = Peer(hold=(_SUBSCRIBE,))
                async with run_peer(peer, jitter=lambda: 0) as (store, observer, task):
                    await until(lambda: peer.waiting)
                    connection, request = peer.waiting[0]
                    observer.select_objects(frozenset({"extruder"}))
                    peer.pending.remove((connection, request["id"]))
                    await reject(peer.sockets[0], request, code, "synthetic rejection")
                    if code == 403:
                        self.assertIs(await asyncio.wait_for(task, 5), TransportOutcome.AUTH_REJECTED)
                        self.assertIs(store.snapshot().connection, ConnectionState.AUTH_REJECTED)
                        self.assertEqual(Counter(peer.methods())[_SUBSCRIBE], 1)
                    else:
                        await until(lambda: store.snapshot().baseline_received)
                        self.assertIs(store.snapshot().connection, ConnectionState.CONNECTED)
                        self.assertEqual(Counter(peer.methods())[_SUBSCRIBE], 2)
                    self.assertEqual(store.snapshot().generation.connection, 1)
                    self.assertEqual(peer.peak_pending, 1)

    async def test_klippy_transitions_invalidate_baselines_on_same_socket(self):
        peer = Peer()
        async with run_peer(peer) as (store, observer, _):
            await until(lambda: store.snapshot().baseline_received)
            view = store.snapshot()
            socket = peer.sockets[0]
            peer.hold.append(_SUBSCRIBE)
            observer.select_objects(frozenset({"extruder"}))
            await until(lambda: peer.waiting)
            _, obsolete = peer.waiting[0]
            await message(socket, "notify_klippy_shutdown", None)
            out = await until(lambda: store.snapshot() if store.snapshot().klippy is KlippyState.SHUTDOWN else None)
            self.assertIs(out.connection, ConnectionState.CONNECTED)
            self.assertIs(out.field("extruder", "temperature").state, FieldState.STALE)
            self.assertEqual(out.field("extruder", "temperature").generation, view.generation)
            await status(socket, {"extruder": {"temperature": 999}}, 500.0)
            await message(socket, "notify_klippy_ready", [])
            await message(socket, "notify_klippy_ready", [])
            await peer.reply(1, obsolete, {"status": {"extruder": {"temperature": 991}}, "eventtime": 501.0})
            final = await until(lambda: store.snapshot() if (
                store.snapshot().baseline_received and store.snapshot().generation.klippy > out.generation.klippy
            ) else None)
            self.assertEqual(final.generation.connection, view.generation.connection)
            self.assertEqual(final.generation.klippy, view.generation.klippy + 2)
            self.assertEqual(final.field("extruder", "temperature").value, 45.0)
            self.assertEqual(Counter(peer.methods())[_LIST], 2)
            self.assertEqual(Counter(peer.methods())[_SUBSCRIBE], 3)
            self.assertNotIn(991, [s.temperature for s in final.histories["extruder"]])
            self.record(peer, generations=[view.generation.klippy, out.generation.klippy, final.generation.klippy],
                        states=[view.klippy.value, out.klippy.value, final.klippy.value])

    async def test_webhooks_transition_does_not_publish_telemetry_for_the_old_state(self):
        peer = Peer()
        async with run_peer(peer) as (store, _, _):
            await until(lambda: store.snapshot().baseline_received)
            initial = store.snapshot()
            socket = peer.sockets[0]
            await status(socket, {"extruder": {"temperature": 999}, "webhooks": {"state": "shutdown"}}, 2.0)
            await until(lambda: store.snapshot().klippy is KlippyState.SHUTDOWN)
            view = store.snapshot()
            old_value = view.field("extruder", "temperature")
            self.assertEqual((old_value.value, old_value.state), (45.0, FieldState.STALE))
            self.assertEqual(old_value.generation, initial.generation)
            self.assertEqual([s.temperature for s in view.histories["extruder"]], [45.0])

    async def test_socket_loss_fresh_connection_generation_and_no_subscription_replay(self):
        peer = Peer()
        resume = asyncio.Event()
        delays = []

        async def sleep(delay):
            delays.append(delay)
            await resume.wait()

        async with run_peer(peer, sleep=sleep, jitter=lambda: 0) as (store, _, _):
            await until(lambda: store.snapshot().baseline_received)
            first = store.snapshot()
            await peer.sockets[0].close()
            await until(lambda: delays)
            down = store.snapshot()
            self.assertIs(down.connection, ConnectionState.DISCONNECTED)
            self.assertIs(down.klippy, KlippyState.UNKNOWN)
            self.assertEqual(down.retry_attempt, 1)
            self.assertIsNotNone(down.retry_at_monotonic)
            self.assertIs(down.field("extruder", "temperature").state, FieldState.STALE)
            resume.set()
            second = await until(lambda: store.snapshot() if (
                store.snapshot().generation.connection == 2 and store.snapshot().baseline_received
                and Counter(peer.methods())[_SUBSCRIBE] == 2
            ) else None)
            self.assertEqual(first.software_version.value, "test-klippy-1")
            self.assertEqual(second.software_version.value, "test-klippy-2")
            self.assertTrue(any(event.kind.value == "identity_change" for event in second.events))
            self.assertTrue(any(event.observation and event.observation.reason == "transport_lost"
                                for event in second.events))
            self.assertEqual([connection for connection, request in peer.receipts if request["id"] == 1], [1, 2])
            self.assertEqual(delays, [1.0])
            self.record(peer, delays=delays, connections=[first.generation.connection, second.generation.connection])

    async def test_protocol_failure_closes_the_socket_and_defers_reconnect(self):
        for body in ('{"jsonrpc":"2.0","id":1,"id":2}', "x" * (MAX_MESSAGE_BYTES + 1)):
            with self.subTest(bytes=len(body)):
                peer = Peer()
                entered = asyncio.Event()

                async def sleep(delay):
                    self.assertGreaterEqual(delay, 1)
                    entered.set()
                    await asyncio.Future()

                async with run_peer(peer, sleep=sleep, jitter=lambda: 0) as (store, _, _):
                    await until(lambda: store.snapshot().baseline_received)
                    await peer.sockets[0].send(body)
                    await asyncio.wait_for(entered.wait(), 5)
                    snap = store.snapshot()
                    self.assertIs(snap.connection, ConnectionState.DISCONNECTED)
                    self.assertEqual(snap.generation.connection, 1)
                    self.assertIs(snap.field("extruder", "temperature").state, FieldState.STALE)
                    await until(lambda: peer.closed == [1])
                    self.assertEqual(peer.peak_pending, 1)
                    self.assertNotIn("printer.gcode.script", peer.methods())

    async def test_backoff_is_bounded_and_stop_prevents_a_new_open(self):
        delays, upgrades, deadlines = [], [], []

        async def no_session(socket):
            self.fail("failed Upgrade opened a session")

        def reject_upgrade(connection, request):
            upgrades.append(request.path)
            return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, "synthetic failure")

        async def step(delay):
            delays.append(delay)
            deadlines.append(store.snapshot().retry_at_monotonic)
            self.assertEqual(store.snapshot().retry_attempt, len(delays))
            if len(delays) == 7:
                observer.stop()

        store = StateStore(clock=lambda: 12.0)
        async with moonraker(no_session, process_request=reject_upgrade) as url:
            observer = ObserverTransport(url, store, clock=lambda: 12.0, sleep=step, jitter=lambda: 1.0)
            self.assertIs(await asyncio.wait_for(observer.run(), 5), TransportOutcome.STOPPED)
        self.assertEqual(delays, [1.25, 2.5, 5.0, 10.0, 20.0, 30.0, 30.0])
        self.assertEqual(deadlines, [12.0 + delay for delay in delays])
        self.assertEqual(upgrades, ["/websocket"] * len(delays))
        self.assertIsNone(store.snapshot().retry_at_monotonic)
        self.assertEqual(store.snapshot().generation.connection, 7)
        self.evidence.update(delays=delays, synthetic_attempt_base=12.0, next_attempt=deadlines,
                             upgrades=len(upgrades))

    async def test_stop_interrupts_held_rpc_without_waiting_for_read_deadline(self):
        peer = Peer(hold=(_SUBSCRIBE,))
        async with run_peer(peer) as (store, observer, task):
            await until(lambda: peer.waiting)
            started = monotonic()
            await asyncio.to_thread(observer.stop)
            self.assertIs(await asyncio.wait_for(task, 2), TransportOutcome.STOPPED)
            elapsed = monotonic() - started
            self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)
            self.assertNotIn(_HISTORY, peer.methods())
            self.assertIs(store.snapshot().connection, ConnectionState.DISCONNECTED)
            self.record(peer, stop_seconds=elapsed, pending_method=_SUBSCRIBE)

    async def test_rpc_timeout_still_processes_lifecycle_and_never_catches_up(self):
        peer = Peer(hold=(_SUBSCRIBE,))
        backing_off = asyncio.Event()

        async def sleep(delay):
            backing_off.set()
            await asyncio.Future()

        async with run_peer(peer, sleep=sleep, jitter=lambda: 0, rpc_timeout=.2) as (store, _, _):
            await until(lambda: peer.waiting)
            started = monotonic()
            await message(peer.sockets[0], "notify_klippy_disconnected", None)
            await until(lambda: store.snapshot().klippy is KlippyState.DISCONNECTED)
            await asyncio.wait_for(backing_off.wait(), 2)
            self.assertIs(store.snapshot().connection, ConnectionState.DISCONNECTED)
            self.assertEqual(peer.methods().count(_SUBSCRIBE), 1)
            self.assertNotIn(_HISTORY, peer.methods())
            self.assertEqual(store.snapshot().retry_attempt, 1)
            self.record(peer, timeout_seconds=monotonic() - started, configured_timeout=.2)

    async def test_exact_history_and_independent_live_frames_share_one_read_slot(self):
        peer = Peer(hold=(_HISTORY, _HISTORY))
        async with run_peer(peer) as (store, _, _):
            await until(lambda: len(peer.waiting) == 1)
            connection, first = peer.waiting[0]
            socket = peer.sockets[0]
            row = {"type": "command", "time": 1, "message": "private fixture baseline"}
            await peer.reply(connection, first, {"gcode_store": [row]})
            await until(lambda: len(peer.waiting) == 2)
            _, second = peer.waiting[1]
            await notify(socket, "private fixture response")
            body = (
                '{"jsonrpc":"2.0","id":' + str(second["id"])
                + ',"result":{"gcode_store":[' + json.dumps(row)
                + ',{"type":"command","time":1.00000000000000000000000001,'
                + '"message":"private fixture history"}]}}'
            )
            peer.pending.remove((connection, second["id"]))
            await socket.send(body)
            await until(lambda: any(event.observation and event.observation.event_type == "command_observed"
                                    for event in store.snapshot().events))
            observations = [event.observation for event in store.snapshot().events if event.observation]
            self.assertEqual([item.event_type for item in observations],
                             ["observation_start", "response_observed", "command_observed"])
            self.assertEqual(observations[-1].continuity, "inferred")
            self.assertEqual(observations[-1].server_time, "1.00000000000000000000000001")
            self.assertTrue(all(event.excerpt is None for event in observations))
            self.assertNotIn("private fixture", repr(store.snapshot()))
            self.assertEqual(Counter(peer.methods())[_SUBSCRIBE], 1)
            self.record(peer, observations=[item.event_type for item in observations],
                        exact_server_time=observations[-1].server_time)

    async def test_stop_cancels_backoff_and_clears_next_attempt(self):
        peer = Peer()
        entered, canceled = asyncio.Event(), asyncio.Event()

        async def sleep(delay):
            try:
                entered.set()
                await asyncio.Future()
            finally:
                canceled.set()

        async with run_peer(peer, sleep=sleep, jitter=lambda: 0) as (store, observer, task):
            await until(lambda: store.snapshot().baseline_received)
            await peer.sockets[0].close()
            await asyncio.wait_for(entered.wait(), 5)
            self.assertIsNotNone(store.snapshot().retry_at_monotonic)
            started = monotonic()
            observer.stop()
            self.assertIs(await asyncio.wait_for(task, 2), TransportOutcome.STOPPED)
            self.assertTrue(canceled.is_set())
            self.assertIsNone(store.snapshot().retry_at_monotonic)
            self.assertEqual(store.snapshot().generation.connection, 1)
            self.record(peer, stop_seconds=monotonic() - started, retry_attempt=store.snapshot().retry_attempt)

    async def test_worker_on_its_own_event_loop_publishes_to_a_passive_reader(self):
        peer = Peer()
        store = StateStore()
        async with moonraker(peer) as url:
            observer = ObserverTransport(url, store)
            task = asyncio.create_task(asyncio.to_thread(asyncio.run, observer.run()))
            try:
                await until(lambda: store.snapshot().baseline_received)
                old = store.snapshot()
                socket = peer.sockets[0]
                for version in range(2, 26):
                    await status(socket, {"extruder": {"temperature": 50 + version}}, version)
                await until(lambda: store.snapshot().field("extruder", "temperature").value == 75)
                new = store.snapshot()
                self.assertEqual(old.field("extruder", "temperature").value, 45.0)
                self.assertEqual(new.field("extruder", "temperature").value, 75)
                self.assertEqual(new.generation, old.generation)
            finally:
                observer.stop()
                self.assertIs(await asyncio.wait_for(task, 5), TransportOutcome.STOPPED)
        self.record(peer, starting_temperature=45.0, ending_temperature=75, separate_worker_thread=True)

    def test_subscription_writer_is_single_claim(self):
        rpc = ReadRPC(None, GenericMoonrakerProvider(), 5.0)
        self.assertTrue(callable(rpc.claim_subscription()))
        with self.assertRaisesRegex(RuntimeError, "already has an owner"):
            rpc.claim_subscription()

    async def test_transport_masks_and_normalizes_an_active_peer(self):
        peer = Peer()
        async with run_peer(peer, show_observation_text=True) as (store, _, _):
            await until(lambda: store.snapshot().baseline_received)
            socket = peer.sockets[0]
            await status(socket, {"extruder": {"temperature": float("nan"), "target": float("inf"),
                                               "power": True},
                                  "webhooks": {"state_message": _KEY + "\x1b[2J", "state": []},
                                  "u1_vendor_object": {"temperatures": [-12, 24]}}, 2)
            await notify(socket, _KEY + "\x1b[2J")
            await until(lambda: any(event.observation and event.observation.excerpt
                                    for event in store.snapshot().events))
            snapshot = store.snapshot()
            for field in ("temperature", "target", "power"):
                self.assertIs(snapshot.field("extruder", field).state, FieldState.MALFORMED)
            self.assertIs(snapshot.field("u1_vendor_object", "temperatures").state, FieldState.UNSUPPORTED)
            self.assertIs(snapshot.klippy, KlippyState.READY)
            self.assertNotIn(_KEY, repr(snapshot))
            self.assertIn(r"\x1b[2J", snapshot.field("webhooks", "state_message").value)
            live = [event for event in snapshot.events if event.kind.value == "console"]
            self.assertEqual(len(live), 1)
            self.assertEqual(live[0].observation.excerpt, r"[redacted]\x1b[2J")
            self.record(peer, malformed_fields=3, live_events=len(live))
