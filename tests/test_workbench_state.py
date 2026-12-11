from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import subprocess
import sys
from threading import Barrier
import unittest

from klipipe.workbench._model import ConnectionState, FieldState, FieldValue, KlippyState
from klipipe.workbench.events import EventKind, MAX_EVENTS
from klipipe.workbench.provider import GenericMoonrakerProvider
from klipipe.workbench.state import MAX_SAMPLES, StateStore


class WorkbenchStateTests(unittest.TestCase):
    def setUp(self):
        self.now = -4
        self.store = StateStore(clock=lambda: self.now)
        self.provider = GenericMoonrakerProvider()
        self.connection = self.store.begin_connection()
        self.assertTrue(self.store.set_connection(self.connection, ConnectionState.CONNECTED))
        self.generation = self.store.set_klippy(self.connection, KlippyState.READY)
        self.capabilities = self.provider.discover(("extruder", "heater_bed", "print_stats", "toolhead"))
        self.assertTrue(self.store.set_capabilities(self.generation, self.capabilities))

    def update(self, status, *, baseline=False, eventtime=None):
        return self.provider.apply(self.capabilities, self.generation, status, baseline=baseline,
                                   received_monotonic=self.now, eventtime=eventtime)

    def test_baseline_status_and_compound_delta(self):
        store = self.store
        self.assertIs(store.snapshot().field("extruder", "temperature").state, FieldState.UNKNOWN)
        self.assertIs(store.snapshot().field("virtual_sdcard", "progress").state, FieldState.UNSUPPORTED)
        self.assertFalse(store.apply(self.update({"extruder": {"temperature": 10}})))
        self.assertTrue(store.apply(self.update({
            "extruder": {"temperature": -2, "target": 30},
            "heater_bed": {"temperature": 28},
            "print_stats": {"info": {"current_layer": 2, "total_layer": 144}},
        }, baseline=True)))
        first = store.snapshot()
        self.assertIs(first.field("heater_bed", "target").state, FieldState.ABSENT)
        self.assertIs(first.field("toolhead", "position").state, FieldState.UNKNOWN)
        self.now += 1
        self.assertTrue(store.apply(self.update({
            "extruder": {"target": 31},
            "print_stats": {"info": {"current_layer": 3}},
        })))
        result = store.snapshot()
        self.assertIs(result.field("extruder", "temperature"), first.field("extruder", "temperature"))
        self.assertEqual(result.field("extruder", "temperature").age(self.now), 1)
        self.assertEqual(result.field("extruder", "target").value, 31)
        self.assertEqual(result.field("print_stats", "info.current_layer").value, 3)
        self.assertEqual(result.field("print_stats", "info.total_layer").value, 144)
        self.assertEqual(result.histories["extruder"][-1].temperature, -2)

    def test_generation_boundaries_keep_stale_and_reject_prior_frames(self):
        store, original = self.store, self.generation
        baseline = self.update({"extruder": {"temperature": 42}}, baseline=True, eventtime=200)
        self.assertTrue(store.apply(baseline))
        self.now = 120
        current = store.set_klippy(original, KlippyState.SHUTDOWN)
        self.assertEqual(current.connection, original.connection)
        self.assertEqual(current.klippy, original.klippy + 1)
        self.assertEqual(store.set_klippy(current, KlippyState.SHUTDOWN), current)
        old = store.snapshot().field("extruder", "temperature")
        self.assertEqual((old.state, old.value, old.generation, old.age(self.now)),
                         (FieldState.STALE, 42, original, 124))
        self.assertEqual(store.snapshot().connection, ConnectionState.CONNECTED)
        self.assertFalse(store.apply(baseline))
        self.generation = store.set_klippy(current, KlippyState.READY)
        self.assertTrue(store.set_capabilities(self.generation, self.capabilities))
        self.assertFalse(store.apply(self.update({"extruder": {"temperature": 55}}, eventtime=3)))
        self.assertTrue(store.apply(self.update({"extruder": {"temperature": 55}},
                                                baseline=True, eventtime=3)))
        final = store.snapshot()
        self.assertEqual(final.field("extruder", "temperature").value, 55)
        self.assertEqual([x.generation for x in final.histories["extruder"]],
                         [original, self.generation])
        self.assertTrue(store.set_connection(self.generation, ConnectionState.DISCONNECTED))
        self.assertIs(store.snapshot().klippy, KlippyState.UNKNOWN)
        self.assertFalse(store.set_connection(self.generation, ConnectionState.CONNECTED))
        self.assertFalse(store.apply(self.update({}, baseline=True)))
        next_socket = store.begin_connection()
        self.assertEqual(next_socket.connection, self.generation.connection + 1)
        self.assertIsNone(store.snapshot().last_message_monotonic)

    def test_explicit_connection_health_governs_freshness(self):
        store, gen = self.store, self.generation
        self.assertTrue(store.apply(self.update({"extruder": {"temperature": 42}}, baseline=True)))
        self.now = 300
        self.assertTrue(store.note_message(gen))
        snap = store.snapshot()
        self.assertEqual(snap.connection_age(self.now), 0)
        old = snap.field("extruder", "temperature")
        self.assertIs(old.state, FieldState.REPORTED)
        self.assertEqual(old.age(self.now), 304)
        self.assertTrue(store.set_connection(gen, ConnectionState.LINK_UNHEALTHY))
        self.assertEqual(store.snapshot().field("extruder", "temperature"), replace(old, state=FieldState.STALE))
        self.assertIs(store.snapshot().klippy, KlippyState.READY)
        self.assertTrue(store.set_connection(gen, ConnectionState.CONNECTED))
        self.assertIs(store.snapshot().field("extruder", "temperature"), old)

    def test_out_of_order_and_replacement_baseline(self):
        store = self.store
        self.assertTrue(store.apply(self.update({"extruder": {"temperature": 10}}, baseline=True, eventtime=3)))
        self.now += 1
        accepted = self.update({"extruder": {"temperature": 12, "target": 20}}, eventtime=6)
        self.assertTrue(store.apply(accepted))
        self.assertFalse(store.apply(replace(accepted, eventtime=5)))
        self.assertFalse(store.apply(replace(accepted, received_monotonic=self.now - 1)))
        self.assertTrue(store.set_capabilities(self.generation, self.capabilities))
        self.assertFalse(store.apply(self.update({}, baseline=True, eventtime=5)))
        self.assertFalse(store.apply(self.update({}, eventtime=7)))
        self.assertTrue(store.apply(self.update({"extruder": {"target": 8}}, baseline=True, eventtime=7)))
        snapshot = store.snapshot()
        self.assertIs(snapshot.field("extruder", "temperature").state, FieldState.ABSENT)
        self.assertIsNone(snapshot.histories["extruder"][-1].temperature)
        self.assertEqual(snapshot.histories["extruder"][-1].target, 8)

    def test_bounded_histories_events_and_unknown_methods(self):
        store, gen = self.store, self.generation
        self.assertTrue(store.apply(self.update({"extruder": {"temperature": 10}}, baseline=True)))
        secret = "TEST-BOUNDARY-CREDENTIAL"
        for i in range(MAX_EVENTS + 20):
            self.now += 1
            temp = 11 if i % 2 else float("nan")
            self.assertTrue(store.apply(self.update({"extruder": {"temperature": temp}})))
            store.record_event(gen, EventKind.CONSOLE, ("x" * 506) + secret, credential=secret)
            store.record_event(gen, "unknown_vendor_method", "unknown text")
        view = store.snapshot()
        self.assertEqual(len(view.histories["extruder"]), MAX_SAMPLES)
        self.assertEqual([x.temperature for x in view.histories["extruder"][-2:]], [None, 11])
        self.assertEqual(len(view.events), MAX_EVENTS)
        self.assertEqual(view.unknown_events, MAX_EVENTS + 20)
        self.assertTrue(all("TEST-BOUNDARY" not in event.text for event in view.events))
        self.assertNotIn("unknown_vendor_method", repr(view))
        self.assertFalse(store.record_event(self.connection, EventKind.CONSOLE, "stale frame"))
        self.assertIs(store.snapshot(), view)

    def test_identity_changes_use_masked_version_and_remain_separate(self):
        store, gen = self.store, self.generation
        store.record_identity(gen, "generic TEST-SECRET-v1", credential="TEST-SECRET")
        self.assertIn("[redacted]", store.snapshot().software_version.value)
        self.assertNotIn("TEST-SECRET", repr(store.snapshot()))
        self.assertIs(store.snapshot().capabilities, self.capabilities)
        store.record_identity(gen, "changed")
        self.assertIs(store.snapshot().events[-1].kind, EventKind.IDENTITY_CHANGE)
        store.record_identity(gen, False)
        self.assertIs(store.snapshot().software_version.state, FieldState.MALFORMED)

    def test_derived_provenance_survives_the_stale_view(self):
        store, gen = self.store, self.generation
        baseline = self.update({"extruder": {"temperature": 25}}, baseline=True)
        self.assertTrue(store.apply(baseline))
        derived = FieldValue(26.5, FieldState.DERIVED, "fixture.calibrated_temperature", self.now, gen)
        update = replace(self.update({}), entities={"extruder": {"temperature": derived}})
        self.assertTrue(store.apply(update))
        self.assertIs(store.snapshot().field("extruder", "temperature"), derived)
        self.assertTrue(store.set_connection(gen, ConnectionState.LINK_UNHEALTHY))
        stale = store.snapshot().field("extruder", "temperature")
        self.assertEqual((stale.state, stale.source, stale.generation),
                         (FieldState.STALE, derived.source, gen))

    def test_snapshot_defensive_immutability(self):
        raw_position = [1, 2, 3, 4]
        status = {"extruder": {"temperature": 22}, "toolhead": {"position": raw_position}}
        update = self.update(status, baseline=True)
        raw_position[1] = 600
        self.assertTrue(self.store.apply(update))
        snapshot = self.store.snapshot()
        entity = snapshot.entities[0]
        self.assertEqual(snapshot.field("toolhead", "position").value, (1, 2, 3, 4))
        with self.assertRaises(FrozenInstanceError):
            entity.label = "other"
        with self.assertRaises(TypeError):
            entity.fields["temperature"] = None
        with self.assertRaises(TypeError):
            entity.relations["maps_to"] = "slot"
        with self.assertRaises(TypeError):
            snapshot.status["toolhead"]["position"] = None
        with self.assertRaises(TypeError):
            snapshot.histories["extruder"] = ()
        with self.assertRaises(TypeError):
            FieldValue([1], FieldState.REPORTED, "fixture", self.now, self.generation)
        with self.assertRaises(ValueError):
            FieldValue(1e308, FieldState.DERIVED, "fixture", self.now, self.generation)

    def test_concurrent_publication_never_returns_a_torn_snapshot(self):
        store, gate = self.store, Barrier(4)

        def publish():
            gate.wait(timeout=5)
            for i in range(500):
                update = self.provider.apply(self.capabilities, self.generation, {
                    "extruder": {"temperature": i},
                    "heater_bed": {"temperature": i},
                }, received_monotonic=i, baseline=i == 0)
                self.assertTrue(store.apply(update))

        def read():
            gate.wait(timeout=5)
            for _ in range(1_000):
                snapshot = store.snapshot()
                left = snapshot.field("extruder", "temperature")
                right = snapshot.field("heater_bed", "temperature")
                self.assertEqual((left.value, left.state), (right.value, right.state))

        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [pool.submit(publish), *(pool.submit(read) for _ in range(3))]
            for task in tasks:
                task.result(timeout=15)
        self.assertEqual(store.snapshot().field("extruder", "temperature").value, 499)


class DomainImportBoundaryTests(unittest.TestCase):
    def test_domain_imports_and_normalizes_without_transport_or_terminal(self):
        root = Path(__file__).resolve().parents[1]
        run = """
import builtins
import sys
real_import = builtins.__import__
blocked = {"curses", "socket", "websockets", "requests", "serial",
           "klipipe.client", "klipipe.cli", "klipipe.interactive_terminal"}
def guard(name, *args, **kwargs):
    assert name not in blocked, name
    return real_import(name, *args, **kwargs)
builtins.__import__ = guard
from klipipe.workbench.provider import GenericMoonrakerProvider
from klipipe.workbench.state import StateStore
from klipipe.workbench._model import ConnectionState
p, s = GenericMoonrakerProvider(), StateStore(clock=lambda: 0)
g = s.begin_connection()
s.set_connection(g, ConnectionState.CONNECTED)
c = p.discover(["extruder", "configfile", "gcode_macro TEST"])
s.set_capabilities(g, c)
assert s.apply(p.apply(c, g, {"extruder": {"temperature": -2}},
                       baseline=True, received_monotonic=1))
assert s.snapshot().field("extruder", "temperature").value == -2
assert not blocked.intersection(sys.modules)
"""
        subprocess.run([sys.executable, "-c", run], cwd=root, check=True, timeout=15)
