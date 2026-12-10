import unittest
from decimal import Decimal

from klipipe.errors import ClientError
from klipipe.workbench._model import ConnectionState, KlippyState
from klipipe.workbench._observation import WorkbenchObservation
from klipipe.workbench.events import EventKind, MAX_EVENTS, MAX_EVENT_TEXT
from klipipe.workbench.state import StateStore


def row(message, time, kind="command"):
    return {"type": kind, "time": time, "message": message}


class WorkbenchObservationTests(unittest.TestCase):
    def setUp(self):
        self.secret = "transport-fixture-credential"
        self.store = StateStore(clock=lambda: -1)
        connection = self.store.begin_connection()
        self.store.set_connection(connection, ConnectionState.CONNECTED)
        self.generation = self.store.set_klippy(connection, KlippyState.READY)
        self.feed = WorkbenchObservation(self.store, self.secret)

    def history(self, received_at, *rows, generation=None):
        self.feed.history(generation or self.generation, {"gcode_store": list(rows)}, received_at)

    def observed(self):
        return [event for event in self.store.snapshot().events if event.observation is not None]

    def test_metadata_default_separates_received_live_text_and_inferred_history(self):
        old = row("prior history should not replay", 4)
        same = "same private text from independent sources"
        exact = Decimal("1759999999.99999999999999999")
        command = row(same, exact)
        self.feed.live(self.generation, same, 1.0)
        self.history(1.5, old)
        self.history(2.0, old, row(same, 5, kind="response"), command, command)
        start, live, first, repeated = self.observed()
        self.assertEqual(start.observation.event_type, "observation_start")
        self.assertIs(live.kind, EventKind.CONSOLE)
        self.assertEqual(live.observation.source, "moonraker.notify_gcode_response")
        self.assertEqual(live.received_monotonic, 1.0)
        self.assertIsNone(live.observation.server_time)
        self.assertIsNone(live.observation.continuity)
        self.assertIs(first.kind, EventKind.HISTORY)
        self.assertEqual(first.observation.source, "moonraker.gcode_store")
        self.assertEqual((first.observation.continuity, first.received_monotonic), ("inferred", 2.0))
        self.assertEqual(first.observation.server_time, str(exact))
        self.assertEqual(first, repeated)
        self.assertTrue(all(event.observation.excerpt is None for event in self.observed()))
        self.assertNotIn(same, repr(self.store.snapshot().events))

    def test_opt_in_masks_before_escaping_and_clipping_both_sources(self):
        self.feed = WorkbenchObservation(self.store, self.secret, show_text=True)
        prefix = "x" * (MAX_EVENT_TEXT - 16)
        self.feed.live(self.generation, prefix + self.secret + "\x1b[2Jtail", 2.0)
        self.history(2.5)
        self.history(3.0, row("text\x1b[2J\r\n\u202e" + self.secret, 4))
        _, live, command = self.observed()
        self.assertTrue(live.observation.excerpt.startswith(prefix + "[redacted]"))
        self.assertLessEqual(len(live.observation.excerpt), MAX_EVENT_TEXT)
        self.assertEqual(command.observation.excerpt, r"text\x1b[2J\r\n\u202e[redacted]")
        self.assertEqual(command.observation.continuity, "first_retained")
        self.assertNotIn(self.secret[:12], repr(self.store.snapshot().events))

    def test_ambiguous_overlap_and_reset_keep_unknown_loss_explicit(self):
        a, b, c, d = (row(value, 1) for value in ("a", "b", "c", "d"))
        self.history(1.0, a, b, b)
        self.history(2.0, b, b, c)
        self.history(3.0, c, d)
        start, gap, observed = self.observed()
        self.assertEqual(start.observation.event_type, "observation_start")
        self.assertEqual(gap.observation.event_type, "observation_gap")
        self.assertEqual((gap.observation.reason, gap.observation.action),
                         ("history_ambiguous_overlap", "new_baseline"))
        self.assertIsNone(gap.observation.server_time)
        self.assertEqual(observed.observation.continuity, "inferred")

    def test_lifecycle_and_connection_boundaries_drop_stale_windows(self):
        first = row("new after restart", 3)
        self.history(1.0, row("old baseline", 1))
        shutdown = self.store.set_klippy(self.generation, KlippyState.SHUTDOWN)
        next_generation = self.store.set_klippy(shutdown, KlippyState.READY)
        self.feed.history(self.generation, {"gcode_store": [first]}, 2.0)
        self.feed.live(self.generation, "stale", 2.1)
        self.history(3.0, first, generation=next_generation)
        self.history(4.0, first, row("new", 4), generation=next_generation)
        self.feed.terminate(next_generation, 5.0, transport_lost=True)
        self.feed.live(next_generation, "late", 6.0)
        self.store.set_connection(next_generation, ConnectionState.DISCONNECTED)
        new_socket = self.store.begin_connection()
        self.store.set_connection(new_socket, ConnectionState.CONNECTED)
        self.feed.live(new_socket, "wrong socket", 7.0)
        self.assertEqual(
            [(e.observation.event_type, e.received_monotonic, e.generation) for e in self.observed()],
            [("observation_start", 1.0, self.generation),
             ("observation_start", 3.0, next_generation),
             ("command_observed", 4.0, next_generation),
             ("observation_gap", 5.0, next_generation)],
        )
        self.assertEqual((self.observed()[-1].observation.reason, self.observed()[-1].observation.action),
                         ("transport_lost", "terminate"))

    def test_unauthorized_or_invalid_history_does_not_publish_payload_or_poison_reconciliation(self):
        self.feed.live(self.store.snapshot().generation, "accepted by authorized connection", 1)
        other = StateStore(clock=lambda: -1)
        pending = other.begin_connection()
        unauthenticated = WorkbenchObservation(other, self.secret, show_text=True)
        unauthenticated.live(pending, self.secret, 1)
        unauthenticated.history(pending, {"gcode_store": [row(self.secret, 1)]}, 2)
        self.assertEqual(len(other.snapshot().events), 1)
        old = row("baseline", Decimal("1700000000.00000001"))
        self.history(2.0, old)
        with self.assertRaisesRegex(ClientError, "invalid Moonraker G-code store timestamp") as caught:
            self.history(3.0, row(self.secret, float("nan")))
        self.assertNotIn(self.secret, str(caught.exception))
        self.history(4.0, old, row("new", Decimal("1700000000.00000002")))
        self.assertEqual([e.observation.event_type for e in self.observed()],
                         ["observation_start", "response_observed", "command_observed"])
        self.assertEqual(self.observed()[-1].received_monotonic, 4.0)

    def test_observation_rollover_is_bounded_without_snapshot_readers(self):
        for index in range(MAX_EVENTS * 4):
            self.feed.live(self.generation, "private synthetic payload", float(index))
        events = self.store.snapshot().events
        self.assertEqual(len(events), MAX_EVENTS)
        self.assertTrue(all(event.kind is EventKind.CONSOLE for event in events))
        self.assertEqual([event.received_monotonic for event in events],
                         list(range(MAX_EVENTS * 3, MAX_EVENTS * 4)))
