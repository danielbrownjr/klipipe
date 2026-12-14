import json
from dataclasses import FrozenInstanceError
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from klipipe.snapshot import FIELDS, MAX_SNAPSHOT_BYTES, capture_modes, compare
from klipipe.workbench.afterimage import AfterimageError, load_afterimage


_EXAMPLES = Path(__file__).resolve().parents[1] / "docs/examples/afterimage"
_BEFORE = {
    "absolute_coordinates": False,
    "absolute_extrude": True,
    "speed_factor": 0.55,
    "extrude_factor": 1.0,
}


class AfterimageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.before = self.root / "before.json"
        self.after = self.root / "after.json"

    def write(self, path, **values):
        path.write_text(json.dumps(capture_modes(values)), encoding="utf-8")

    def test_structured_rounding_uses_exact_decimal_evidence(self):
        detail = load_afterimage(_EXAMPLES / "rounding-before.json", _EXAMPLES / "rounding-after.json")
        self.assertEqual(tuple(row.field for row in detail.rows), FIELDS)
        self.assertEqual((detail.changed, detail.equal, detail.unavailable, detail.code), (1, 3, 0, 10))
        self.assertEqual((detail.before_time, detail.after_time), (
            "2026-12-06T19:10:39.167114Z", "2026-12-06T19:10:39.667349Z",
        ))
        speed = detail.rows[2]
        self.assertEqual((speed.before, speed.after), (Decimal("0.55"), Decimal("0.5500000000000002")))
        self.assertEqual((speed.before_text, speed.after_text), ("0.55", "0.5500000000000002"))
        self.assertEqual(speed.status, "changed")
        self.assertTrue(speed.rounding)
        self.assertFalse(speed.difference_outside_display)
        with self.assertRaises(FrozenInstanceError):
            speed.status = "equal"

    def test_unavailable_fields_keep_exact_available_counterparts(self):
        self.write(self.before, absolute_coordinates=False, absolute_extrude=None, speed_factor=0.55)
        self.write(self.after, absolute_coordinates=False, absolute_extrude=None, extrude_factor=1.5)
        detail = load_afterimage(self.before, self.after)
        self.assertEqual((detail.changed, detail.equal, detail.unavailable, detail.code), (0, 1, 3, 11))
        self.assertEqual(
            tuple((row.status, row.missing, row.before_text, row.after_text) for row in detail.rows),
            (
                ("equal", None, "false", "false"),
                ("unavailable", "both", None, None),
                ("unavailable", "after", "0.55", None),
                ("unavailable", "before", None, "1.5"),
            ),
        )

    def test_changed_values_sharing_a_bounded_representation_are_flagged(self):
        raw = json.dumps(capture_modes(_BEFORE))
        first = "0." + "1" * 200
        last = first[:100] + "2" + first[101:]
        self.before.write_text(raw.replace("0.55", first), encoding="utf-8")
        self.after.write_text(raw.replace("0.55", last), encoding="utf-8")
        row = load_afterimage(self.before, self.after).rows[2]
        self.assertEqual(row.status, "changed")
        self.assertEqual((row.before, row.after), (Decimal(first), Decimal(last)))
        self.assertLessEqual(len(row.before_text), 64)
        self.assertTrue(row.difference_outside_display)

    def test_load_uses_only_the_selected_pair(self):
        expected = capture_modes(_BEFORE)
        with patch("klipipe.workbench.afterimage.read_snapshot", return_value=expected) as source:
            result = load_afterimage(self.before, self.after)
        self.assertEqual([call.args for call in source.call_args_list], [(self.before,), (self.after,)])
        self.assertEqual(result.code, 0)

    def test_invalid_and_unsupported_files_use_bounded_diagnostics(self):
        self.write(self.before, **_BEFORE)
        valid = self.before.read_bytes()
        cases = (
            (b"\xff", "invalid snapshot JSON"),
            (valid.replace(b'\"schema_version\": 1', b'\"schema_version\": 9'), "unsupported snapshot schema version"),
            (valid.replace(b'\"preset\": \"modes\"', b'\"preset\": \"foreign\"'), "unsupported snapshot preset"),
            (b" " * (MAX_SNAPSHOT_BYTES + 1), "snapshot exceeds 64 KiB"),
        )
        for content, message in cases:
            with self.subTest(message=message):
                self.after.write_bytes(content)
                with self.assertRaisesRegex(AfterimageError, f"^After snapshot: {message}$"):
                    load_afterimage(self.before, self.after)

    def test_io_errors_do_not_echo_paths_or_open_the_other_file(self):
        missing = self.root / "\x1b]0;PRIVATE-TERMINAL-PAYLOAD\x07"
        with self.assertRaisesRegex(AfterimageError, "^Could not read before snapshot$"):
            load_afterimage(missing, self.after)
        self.write(self.before, **_BEFORE)
        with self.assertRaisesRegex(AfterimageError, "^Could not read after snapshot$"):
            load_afterimage(self.before, self.root)

    def test_in_memory_classic_float_spelling_remains_unchanged(self):
        before = capture_modes(_BEFORE | {"extrude_factor": 1.0e-20})
        after = capture_modes(_BEFORE | {"extrude_factor": 2.0e-20})
        self.assertEqual(compare(before, after), (
            "gcode_move.extrude_factor: 1e-20 -> 2e-20\n"
            "1 changed, 3 equal, 0 unavailable\n",
            10,
        ))
