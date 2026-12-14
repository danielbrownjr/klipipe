from decimal import Decimal
import math
import random
import unittest

from klipipe.workbench._model import FieldState, Generation
from klipipe.workbench.normalize import INVALID, MISSING, normalize_field, safe_text


class WorkbenchNormalizationTests(unittest.TestCase):
    def setUp(self):
        self.generation = Generation(7, 3)

    def normalize(self, object_id, field, raw, *, credential=""):
        return normalize_field(
            object_id, field, raw, generation=self.generation,
            received_monotonic=123.5, credential=credential,
        )

    def test_adversarial_numbers_are_malformed_across_projected_fields(self):
        pairs = (
            ("extruder", "temperature"), ("extruder1", "target"), ("heater_bed", "power"),
            ("fan", "speed"), ("fan", "rpm"), ("display_status", "progress"),
            ("virtual_sdcard", "progress"), ("print_stats", "print_duration"),
            ("print_stats", "total_duration"), ("print_stats", "info.total_layer"),
            ("print_stats", "info.current_layer"),
        )
        bad_numbers = (
            True, False, float("nan"), float("inf"), -float("inf"), 1e308, -1e308,
            10**600, -(10**600), "0", "1.0", Decimal("0"), [], {},
        )
        for obj, name in pairs:
            for raw in bad_numbers:
                with self.subTest(field=name, value=repr(raw)):
                    field = self.normalize(obj, name, raw)
                    self.assertIs(field.state, FieldState.MALFORMED)
                    self.assertIsNone(field.value)
                    self.assertEqual(field.generation, self.generation)
                    self.assertEqual(field.received_monotonic, 123.5)

    def test_numeric_boundaries_preserve_values_and_provenance(self):
        for obj, name, raw in (
            ("extruder", "temperature", -273.15), ("temperature_sensor cold", "temperature", -24.5),
            ("heater_bed", "target", 2_000), ("fan", "speed", 0.0),
            ("fan", "rpm", 1_000_000), ("display_status", "progress", 1),
            ("print_stats", "info.current_layer", 10_000_000),
            ("print_stats", "total_duration", 316_224_000),
        ):
            with self.subTest(name=name, raw=raw):
                field = self.normalize(obj, name, raw)
                self.assertIs(field.state, FieldState.REPORTED)
                self.assertEqual(field.value, raw)
                self.assertIs(type(field.value), type(raw))
                self.assertEqual(field.source, f"{obj}.{name}")
        for obj, name, raw in (
            ("extruder", "temperature", -274), ("extruder", "target", 2_001), ("fan", "rpm", -1),
            ("fan", "speed", 1.01), ("extruder", "power", -0.1),
            ("virtual_sdcard", "progress", 1.00001), ("print_stats", "print_duration", -1),
            ("print_stats", "info.current_layer", 2.0), ("print_stats", "info.total_layer", 10_000_001),
        ):
            with self.subTest(name=name, raw=raw):
                field = self.normalize(obj, name, raw)
                self.assertIs(field.state, FieldState.MALFORMED)
                self.assertIsNone(field.value)

    def test_baseline_missing_and_nullable_values_differ_from_invalid(self):
        for obj, name in (("fan", "rpm"), ("display_status", "message"),
                          ("print_stats", "info.total_layer")):
            for value in (MISSING, None):
                field = self.normalize(obj, name, value)
                self.assertIs(field.state, FieldState.ABSENT)
                self.assertIsNone(field.value)
        absent = self.normalize("extruder", "temperature", MISSING)
        self.assertIs(absent.state, FieldState.ABSENT)
        for value in (None, INVALID, {"ambient": 12}):
            malformed = self.normalize("extruder", "temperature", value)
            self.assertIs(malformed.state, FieldState.MALFORMED)
            self.assertIsNone(malformed.value)

    def test_position_is_all_or_nothing_and_defensively_immutable(self):
        raw = [-1.25, 0, 12, 894000.2, -12]
        field = self.normalize("toolhead", "position", raw)
        self.assertIs(field.state, FieldState.REPORTED)
        self.assertEqual(field.value, tuple(raw))
        raw[0] = 999
        self.assertEqual(field.value[0], -1.25)
        for position in ((0,), (0,) * 17, (0, 0, 0, True), (0, 0, 0, 1e308),
                         (0, 0, float("nan"), 1), {"x": 0, "y": 0, "z": 0, "e": 0}, "0123"):
            field = self.normalize("toolhead", "position", position)
            self.assertIs(field.state, FieldState.MALFORMED)
            self.assertIsNone(field.value)

    def test_reported_axes_flags_and_enumerated_states(self):
        for obj, name, raw in (
            ("toolhead", "homed_axes", ""), ("toolhead", "homed_axes", "xyz"),
            ("virtual_sdcard", "is_active", False),
            ("print_stats", "state", "complete"), ("idle_timeout", "state", "Ready"),
            ("webhooks", "state", "shutdown"),
        ):
            field = self.normalize(obj, name, raw)
            self.assertIs(field.state, FieldState.REPORTED)
            self.assertEqual(field.value, raw)
        for obj, name, raw in (
            ("toolhead", "homed_axes", "xx"), ("toolhead", "homed_axes", "xyz\x1b"),
            ("toolhead", "homed_axes", "xyz1"), ("toolhead", "homed_axes", ["x", "y"]),
            ("toolhead", "homed_axes", "abc"),
            ("virtual_sdcard", "is_active", 1), ("webhooks", "state", "healthy"),
            ("print_stats", "state", "ready"), ("idle_timeout", "state", "Ready\n"),
        ):
            self.assertIs(self.normalize(obj, name, raw).state, FieldState.MALFORMED)

    def test_all_peer_string_fields_escape_controls_and_mask_first(self):
        secret = "very-private-marker"
        raw = "café" + secret + "\x00\x1b[31m\x9b\n\u202e\u2066\ud800\\"
        expected = ("café[redacted]" + r"\x00\x1b[31m\x9b\n\u202e\u2066\ud800\\")
        for obj, name in (("print_stats", "filename"), ("print_stats", "message"),
                          ("display_status", "message"), ("toolhead", "extruder"),
                          ("webhooks", "state_message")):
            with self.subTest(field=name):
                field = self.normalize(obj, name, raw, credential=secret)
                self.assertIs(field.state, FieldState.REPORTED)
                self.assertEqual(field.value, expected)
                self.assertTrue(field.value.isprintable())
        source = self.normalize("heater_generic " + secret + "\x1b", "temperature", 0,
                                credential=secret).source
        self.assertEqual(source, r"heater_generic [redacted]\x1b.temperature")
        too_long = self.normalize("webhooks", "state_message", "Z" * (2**20 + 1))
        self.assertIs(too_long.state, FieldState.MALFORMED)

    def test_credential_straddles_clip_and_escape_boundary(self):
        credential = "SECRET-PART-THAT-CROSSES"
        raw = "x" * 507 + credential + "z" * 300
        self.assertEqual(safe_text(raw, credential), "x" * 507 + "[r...")
        # This negative control demonstrates what clipping first would expose.
        lost_suffix = raw[:509].replace(credential, "[redacted]")
        self.assertTrue(lost_suffix.endswith("SE"))
        self.assertEqual(safe_text("\x1b" * 4, limit=8), r"\x1b...")
        self.assertEqual(safe_text("♜" * 12, limit=2), "..")
        self.assertEqual(safe_text("ok", limit=2), "ok")

    def test_short_credentials_do_not_survive_synthetic_rendering(self):
        self.assertEqual(safe_text("output redacted now", "redacted"), "output *** now")
        self.assertNotIn("x1b", safe_text("\x1b", "x1b"))
        self.assertNotIn(".", safe_text("abcdef", ".", limit=4))

    def test_seeded_adversarial_values_remain_finite_or_explicitly_missing(self):
        rng = random.Random(57341)
        noise = (True, None, "42", False, float("nan"), float("inf"), 1e308, 10**320, {})
        for _ in range(400):
            raw = rng.choice(noise) if rng.randrange(2) else rng.uniform(-300, 2200)
            field = self.normalize("heater_bed", "temperature", raw)
            allowed = type(raw) is float and math.isfinite(raw) and -273.15 <= raw <= 2_000
            if allowed:
                self.assertEqual((field.state, field.value), (FieldState.REPORTED, raw))
            else:
                self.assertEqual((field.state, field.value), (FieldState.MALFORMED, None))

    def test_seeded_unicode_output_is_printable_bounded_and_has_no_secret(self):
        rng = random.Random(5632)
        for _ in range(200):
            lead = "".join(chr(rng.randrange(0x110000)) for _ in range(rng.randrange(40)))
            value = lead + "unique-credential-91" + lead[::-1]
            limit = rng.randrange(1, 65)
            displayed = safe_text(value, "unique-credential-91", limit=limit)
            self.assertLessEqual(len(displayed), limit)
            self.assertTrue(displayed.isprintable() or not displayed)
            self.assertNotIn("unique-credential-91", displayed)
