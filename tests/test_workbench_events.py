import random
import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch

from klipipe.workbench import events
from klipipe.workbench._model import Generation
from klipipe.workbench.events import EventKind, EventRing, MAX_EVENTS, MAX_EVENT_TEXT, normalize_event


class EventRingTests(unittest.TestCase):
    def setUp(self):
        self.ring = EventRing()
        self.generation = Generation(1, 2)

    def test_generic_kind_registry_and_generation_boundaries(self):
        old = self.ring.append(EventKind.CONSOLE, self.generation, 10, "observed")
        newer = Generation(2, 3)
        for index, kind in enumerate(EventKind, start=11):
            with self.subTest(kind=kind):
                event = self.ring.append(kind.value, newer, index, kind.value)
                self.assertIs(event.kind, kind)
                self.assertEqual(event.generation, newer)
                self.assertEqual(event.received_monotonic, index)
        self.assertEqual(self.ring.snapshot()[0], old)
        self.assertEqual(old.generation, self.generation)
        self.assertEqual(self.ring.unknown_count, 0)

    def test_unknown_kind_and_unmapped_method_only_increment_counter(self):
        for kind in ("snapmaker:exception_raise", "notify_gcode_response", {"new": "kind"},
                     "x" * 65536):
            self.assertIsNone(self.ring.append(kind, self.generation, 1.0, "private raw payload"))
        with patch.object(events, "MAX_UNKNOWN_EVENTS", 5):
            for _ in range(10):
                self.ring.note_unknown()
        self.assertEqual(self.ring.unknown_count, 5)
        self.assertEqual(self.ring.snapshot(), ())

    def test_rollover_preserves_an_independent_frozen_view(self):
        for index in range(MAX_EVENTS):
            self.ring.append(EventKind.HISTORY, self.generation, index, str(index))
        prior = self.ring.snapshot()
        self.assertIsInstance(prior, tuple)
        with self.assertRaises(FrozenInstanceError):
            prior[0].text = "changed"
        self.ring.append(EventKind.CONNECTION, Generation(2, 3), MAX_EVENTS, "new connection")
        self.assertEqual(len(prior), MAX_EVENTS)
        self.assertEqual(prior[0].text, "0")
        current = self.ring.snapshot()
        self.assertEqual(current[:-1], prior[1:])
        self.assertEqual(len(current), MAX_EVENTS)
        self.assertEqual(current[-1].generation, Generation(2, 3))

    def test_normalization_can_complete_before_publication(self):
        event = normalize_event("console", self.generation, 2.0, "\x1b[2J")
        self.assertIsNotNone(event)
        self.assertEqual(self.ring.snapshot(), ())
        self.ring.push(event)
        self.assertEqual(self.ring.snapshot(), (event,))
        self.assertEqual(event.text, r"\x1b[2J")

    def test_literal_credential_spanning_clip_boundary_is_replaced_first(self):
        credential = "secret-fixture-credential"
        prefix = "x" * (MAX_EVENT_TEXT - 16)
        event = self.ring.append(
            EventKind.LIFECYCLE, self.generation, 0.0,
            prefix + credential + "\x1b[2J\r\n",
            credential=credential,
        )
        self.assertLessEqual(len(event.text), MAX_EVENT_TEXT)
        self.assertTrue(event.text.startswith(prefix + "[redacted]"))
        self.assertNotIn(credential[:12], event.text)
        self.assertTrue(event.text.isprintable())

    def test_malformed_events_do_not_enter_history(self):
        for received in (True, None, "12", float("nan"), float("inf"), -float("inf"), 10**500):
            with self.subTest(received=received):
                self.assertIsNone(self.ring.append(EventKind.CONSOLE, self.generation, received, "text"))
        self.assertIsNone(self.ring.append(EventKind.CONSOLE, self.generation, 0, {"secret": "value"}))
        self.assertIsNone(self.ring.append(EventKind.CONSOLE, self.generation, 0, "x" * (2**20 + 1)))
        self.assertIsNone(self.ring.append(EventKind.CONSOLE, [], 0, "text"))
        self.assertEqual(self.ring.snapshot(), ())
        self.assertEqual(self.ring.unknown_count, 0)

    def test_seeded_adversarial_strings_are_printable_and_bounded(self):
        rng = random.Random(719)
        characters = "abc\\\x00\x1b\x85\r\n\u202e\ud800\U0001f525"
        credential = "generated-secret"
        for index in range(1000):
            text = "".join(rng.choices(characters, k=rng.randrange(1, 150)))
            point = rng.randrange(len(text) + 1)
            text = text[:point] + credential + text[point:]
            event = self.ring.append(EventKind.CONSOLE, self.generation, index, text, credential=credential)
            self.assertIsNotNone(event)
            self.assertNotIn(credential, event.text)
            self.assertLessEqual(len(event.text), MAX_EVENT_TEXT)
            self.assertTrue(event.text.isprintable())
        self.assertEqual(len(self.ring.snapshot()), MAX_EVENTS)
        self.assertEqual(self.ring.snapshot()[-1].received_monotonic, 999)
