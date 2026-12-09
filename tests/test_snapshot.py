import json
import math
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from klipipe.snapshot import (
    FIELDS,
    MAX_SNAPSHOT_BYTES,
    capture_modes,
    compare,
    read_snapshot,
)


BASE_VALUES = {
    "absolute_coordinates": True,
    "absolute_extrude": False,
    "speed_factor": 0.95,
    "extrude_factor": 1.08,
}


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "snapshot.json"

    def read_text(self, text):
        self.path.write_text(text, encoding="utf-8")
        return read_snapshot(str(self.path))

    def read_values(self, **overrides):
        return self.read_text(json.dumps(capture_modes(BASE_VALUES | overrides)))

    def test_capture_projects_only_expected_fields_and_types(self):
        document = capture_modes({
            "absolute_coordinates": True,
            "absolute_extrude": 0,
            "speed_factor": 1,
            "extrude_factor": False,
            "script": "unexpected peer data",
        })
        self.assertEqual(list(document), ["schema_version", "preset", "captured_at", "fields"])
        self.assertEqual((document["schema_version"], document["preset"]), (1, "modes"))
        self.assertRegex(document["captured_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")
        self.assertEqual(tuple(document["fields"]), FIELDS)
        self.assertEqual(document["fields"], {
            "absolute_coordinates": {"available": True, "value": True},
            "absolute_extrude": {"available": False},
            "speed_factor": {"available": True, "value": 1},
            "extrude_factor": {"available": False},
        })

    def test_capture_omits_missing_and_nonfinite_values(self):
        for number in (float("nan"), float("inf"), float("-inf"), 10**309):
            with self.subTest(number=number):
                document = capture_modes({"speed_factor": number})
                self.assertEqual(list(document["fields"].values()), [{"available": False}] * 4)
                json.dumps(document, allow_nan=False)

    def test_equal_snapshots_ignore_time_and_numeric_spelling(self):
        before = self.read_values(speed_factor=1)
        document = capture_modes(BASE_VALUES | {"speed_factor": 1.0})
        document["captured_at"] = "2000-02-29T00:00:00Z"
        after = self.read_text(json.dumps(document))
        self.assertEqual(compare(before, after), ("0 changed, 4 equal, 0 unavailable\n", 0))

    def test_changed_output_follows_the_fixed_field_order(self):
        before = self.read_values()
        document = capture_modes(BASE_VALUES | {"absolute_extrude": True, "speed_factor": 0.5})
        document["fields"] = dict(reversed(list(document["fields"].items())))
        after = self.read_text(json.dumps(document))
        expected = (
            "gcode_move.absolute_extrude: false -> true\n"
            "gcode_move.speed_factor: 0.95 -> 0.5\n"
            "2 changed, 2 equal, 0 unavailable\n"
        )
        self.assertEqual(compare(before, after), (expected, 10))
        self.assertEqual(compare(before, after), (expected, 10))

    def test_incomplete_output_keeps_known_changes_and_missing_sides(self):
        before = self.read_values(absolute_extrude=None, speed_factor=None)
        after = self.read_values(absolute_coordinates=False, speed_factor=None, extrude_factor=None)
        self.assertEqual(compare(before, after), (
            "gcode_move.absolute_coordinates: true -> false\n"
            "gcode_move.absolute_extrude: unavailable in before\n"
            "gcode_move.speed_factor: unavailable in both\n"
            "gcode_move.extrude_factor: unavailable in after\n"
            "1 changed, 0 equal, 3 unavailable\n", 11,
        ))

    def test_comparison_preserves_decimal_differences_beyond_binary64_precision(self):
        precise = json.dumps(capture_modes(BASE_VALUES | {"speed_factor": 1}))
        before = self.read_text(precise)
        after = self.read_text(precise.replace('"value": 1}', '"value": 1.0000000000000001}'))
        self.assertEqual(compare(before, after), (
            "gcode_move.speed_factor: 1 -> 1.0000000000000001\n"
            "  (consistent with floating-point rounding)\n"
            "1 changed, 3 equal, 0 unavailable\n", 10,
        ))

    def test_rounding_fixture_preserves_the_observed_change_and_exit_status(self):
        directory = Path(__file__).resolve().parents[1] / "docs/examples/afterimage"
        before = read_snapshot(str(directory / "rounding-before.json"))
        after = read_snapshot(str(directory / "rounding-after.json"))
        expected = (directory / "rounding-compare.txt").read_text(encoding="utf-8")
        self.assertEqual(compare(before, after), (expected, 10))

    def test_rounding_step_threshold_across_an_exponent_boundary(self):
        one_below = math.nextafter(1.0, 0.0)
        two_below = math.nextafter(one_below, 0.0)
        one_above = math.nextafter(1.0, math.inf)
        for sign in (1, -1):
            for lower, annotated in ((one_below, True), (two_below, False)):
                for first, last in ((lower, one_above), (one_above, lower)):
                    with self.subTest(sign=sign, first=first, last=last):
                        before = self.read_values(speed_factor=sign * first)
                        after = self.read_values(speed_factor=sign * last)
                        text, code = compare(before, after)
                        self.assertEqual(code, 10)
                        self.assertEqual("consistent with floating-point rounding" in text, annotated)

    def test_near_zero_and_material_changes_are_not_annotated(self):
        smallest_normal = sys.float_info.min
        smallest_subnormal = math.nextafter(0.0, 1.0)
        examples = (
            (0, smallest_subnormal),
            (smallest_subnormal, smallest_subnormal * 2),
            (math.nextafter(smallest_normal, 0.0), smallest_normal),
            (-smallest_normal, smallest_normal),
            (0.55, 0.55001),
        )
        for first, last in examples:
            with self.subTest(first=first, last=last):
                text, code = compare(
                    self.read_values(speed_factor=first), self.read_values(speed_factor=last),
                )
                self.assertEqual(code, 10)
                self.assertNotIn("consistent with floating-point rounding", text)

    def test_rounding_annotation_survives_an_incomplete_comparison(self):
        before = self.read_values(speed_factor=None, extrude_factor=0.55)
        after = self.read_values(absolute_coordinates=False, extrude_factor=0.5500000000000002)
        self.assertEqual(compare(before, after), (
            "gcode_move.absolute_coordinates: true -> false\n"
            "gcode_move.speed_factor: unavailable in before\n"
            "gcode_move.extrude_factor: 0.55 -> 0.5500000000000002\n"
            "  (consistent with floating-point rounding)\n"
            "2 changed, 1 equal, 1 unavailable\n", 11,
        ))

    def test_long_numeric_display_is_bounded_without_hiding_the_change(self):
        raw = json.dumps(capture_modes(BASE_VALUES) | {"captured_at": "2026-12-09T05:04:00.950000Z"})
        start = "0." + "1" * 200
        end = start[:100] + "2" + start[101:]
        value = '"value": 0.95'
        before = self.read_text(raw.replace(value, f'"value": {start}', 1))
        after = self.read_text(raw.replace(value, f'"value": {end}', 1))
        text, code = compare(before, after)
        self.assertEqual(code, 10)
        self.assertIn("gcode_move.speed_factor:", text)
        self.assertIn("(difference outside display)", text)
        self.assertIn("consistent with floating-point rounding", text)
        self.assertLess(len(text), 280)

    def test_invalid_document_cases(self):
        stamp = "2026-12-06T00:00:00Z"
        valid = json.dumps(capture_modes(BASE_VALUES) | {"captured_at": stamp})
        examples = (
            ("truncated", valid[:-1], "invalid snapshot JSON"),
            ("duplicate", valid.replace('"preset":', '"preset": "modes", "preset":'), "invalid snapshot JSON"),
            ("trailing", valid + "{}", "invalid snapshot JSON"),
            ("scalar envelope", "null", "snapshot must be a JSON object"),
            ("version", valid.replace('"schema_version": 1', '"schema_version": 2'), "unsupported snapshot schema version"),
            ("boolean version", valid.replace('"schema_version": 1', '"schema_version": true'), "invalid snapshot schema_version"),
            ("preset", valid.replace('"modes"', '"other"'), "unsupported snapshot preset"),
            ("invalid date", valid.replace(stamp, "2001-02-29T12:00:00Z"), "invalid snapshot UTC capture timestamp"),
            ("field omitted", valid.replace('"speed_factor"', '"unexpected"'), "exactly the four modes fields"),
            ("bool as number", valid.replace('"value": false', '"value": 0'), "invalid snapshot value for absolute_extrude"),
            ("number as bool", valid.replace("0.95", "true"), "invalid snapshot value for speed_factor"),
            ("string ratio", valid.replace("0.95", '"0.95"'), "invalid snapshot value for speed_factor"),
            ("overflow", valid.replace("0.95", "1e999"), "invalid snapshot value for speed_factor"),
            ("underflow", valid.replace("0.95", "1e-999"), "invalid snapshot value for speed_factor"),
            ("NaN", valid.replace("0.95", "NaN"), "invalid snapshot JSON"),
            ("Infinity", valid.replace("0.95", "Infinity"), "invalid snapshot JSON"),
            ("negative Infinity", valid.replace("0.95", "-Infinity"), "invalid snapshot JSON"),
            ("number as availability", valid.replace('"available": true', '"available": 1'), "invalid snapshot availability"),
            ("unavailable with value", valid.replace('"available": true', '"available": false'), "must omit its value"),
        )
        for label, text, error in examples:
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, error):
                self.read_text(text)

    def test_deeply_nested_document_is_rejected(self):
        with self.assertRaises(ValueError):
            self.read_text("[" * 1500 + "]" * 1500)

    def test_files_are_bounded_and_must_be_utf8(self):
        with self.assertRaisesRegex(ValueError, "snapshot exceeds 64 KiB"):
            self.read_text(" " * (MAX_SNAPSHOT_BYTES + 1))
        self.path.write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "invalid snapshot JSON"):
            read_snapshot(str(self.path))

    def test_file_errors_remain_os_errors(self):
        with self.assertRaises(FileNotFoundError):
            read_snapshot(str(self.path))
        with patch("klipipe.snapshot.os.open") as open_file:
            with self.assertRaisesRegex(OSError, "snapshot must be a regular file"):
                read_snapshot(str(self.path.parent))
        open_file.assert_not_called()

    def test_symbolic_link_to_regular_snapshot_is_accepted(self):
        expected = self.read_values()
        link = self.path.with_name("link.json")
        link.symlink_to(self.path.name)
        self.assertEqual(read_snapshot(str(link)), expected)
