"""Contract checks for the selected Neon workbench, outside the classic suite."""

import os
from pathlib import Path
import tempfile
import unittest

from model import Demo, Event, MAX_COMMAND_BYTES
from workspace import Workspace


ROOT = Path(os.environ.get("NEON_REPO_ROOT", Path(__file__).resolve().parents[2]))


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Workspace(Demo(42), ROOT)

    def test_explicit_submit_is_the_only_mock_boundary(self):
        work = self.workspace
        self.assertTrue(work.type_text("RESPOND MSG=温度"))
        self.assertIsNone(work.edit("\r"))
        self.assertIsNone(work.edit("\n"))
        self.assertEqual(work.draft, "RESPOND MSG=温度")
        self.assertEqual(work.request_count, 0)
        self.assertIn("SIMULATED", work.submit())
        self.assertEqual(list(work.endpoint.requests), ["RESPOND MSG=温度".encode("utf-8")])
        self.assertIsNone(work.submit())
        self.assertEqual(work.request_count, 1)

    def test_split_bracketed_paste_never_executes_and_rejects_newlines(self):
        work = self.workspace
        work.type_text("GET")
        for char in "\x1b[200~":
            work.edit(char)
        self.assertTrue(work.pasting)
        self.assertIsNone(work.submit())
        for char in "_POSITION\x1b[201~":
            work.edit(char)
        self.assertFalse(work.pasting)
        self.assertEqual(work.draft, "GET_POSITION")
        self.assertEqual(work.request_count, 0)
        for char in "\x1b[200~A\nSTATUS\x1b[201~":
            result = work.edit(char)
        self.assertEqual(result[0], "warning")
        self.assertEqual(work.draft, "GET_POSITION")
        self.assertEqual(work.request_count, 0)

    def test_control_replies_and_oversized_input_preserve_draft(self):
        work = self.workspace
        work.type_text("STATUS")
        for char in "\x1b[24;80R\x1b]2;forged\x07":
            work.edit(char)
        self.assertEqual(work.draft, "STATUS")
        self.assertFalse(work.type_text("X" * MAX_COMMAND_BYTES))
        for char in "\x1b[200~" + "X" * MAX_COMMAND_BYTES + "\x1b[201~":
            warning = work.edit(char)
        self.assertEqual(warning, ("warning", "Paste exceeds the mock byte limit"))
        self.assertEqual(work.draft, "STATUS")
        self.assertEqual(work.request_count, 0)
        self.assertTrue(work.type_text("X" * (MAX_COMMAND_BYTES - len("STATUS"))))
        self.assertEqual(work.edit("X")[0], "warning")
        self.assertIsNone(work.submit())
        work.edit("backspace")
        self.assertIn("SIMULATED", work.submit())
        self.assertEqual(work.request_count, 1)

    def test_catalog_suggestions_only_replace_first_token(self):
        work = self.workspace
        self.assertEqual(work.suggest("show")[0], ("SHOW_TOOL", "macro"))
        self.assertEqual(work.suggest("bad;prefix"), ())
        self.assertEqual(work.suggest("Ｇ"), ())
        self.assertFalse(work.choose([]))
        work.type_text("  que X=1")
        self.assertEqual(work.suggest(), ())
        for _ in " X=1":
            work.edit("left")
        self.assertEqual(work.suggest()[0][0], "QUERY_ENDSTOPS")
        self.assertTrue(work.choose("QUERY_ENDSTOPS"))
        self.assertEqual(work.draft, "  QUERY_ENDSTOPS X=1")
        self.assertEqual(work.cursor, len("  QUERY_ENDSTOPS"))
        self.assertEqual(work.request_count, 0)

    def test_stale_unavailable_and_masked_catalog(self):
        for scenario, status in (("stale", "stale"), ("disconnected", "unavailable")):
            work = Workspace(Demo(42, scenario), ROOT)
            self.assertEqual(work.catalog_status, status)
            self.assertEqual(work.suggest("S"), ())
            self.assertFalse(work.choose("STATUS"))
        work = Workspace(Demo(42), ROOT, secret="STATUS")
        self.assertEqual(work.suggest("STAT"), ())
        self.assertFalse(work.choose("STATUS"))

    def test_history_restores_an_unfinished_draft_and_cursor(self):
        work = self.workspace
        work.type_text("STATUS")
        work.submit()
        work.type_text("QUERY")
        work.edit("left")
        work.edit("up")
        self.assertEqual(work.draft, "STATUS")
        work.edit("down")
        self.assertEqual((work.draft, work.cursor), ("QUERY", 4))
        self.assertEqual(work.request_count, 1)

    def test_observations_preserve_sources_and_mask_disclosed_payloads(self):
        work = Workspace(Demo(42), ROOT, secret="synthetic-key")
        work.demo.events.extend((
            Event(801, "history", "first_retained", "synthetic-key"),
            Event(802, "response", "live", "response\x1bsynthetic-key"),
            Event(803, "session", "history_gap", "overlap unavailable"),
        ))
        rows = work.observations()[-3:]
        self.assertEqual([(line.source, line.kind, line.text) for line in rows],
                         [("history", "first_retained", ""), ("response", "live", ""),
                          ("session", "history_gap", "")])
        self.assertTrue(work.toggle_observation_text())
        bodies = [line.text for line in work.observations()[-3:]]
        self.assertEqual(bodies, ["[redacted]", "response\\x1b[redacted]", "overlap unavailable"])
        self.assertFalse(work.toggle_observation_text())
        work.type_text("STATUS")
        work.submit()
        self.assertNotIn("mock", {line.source for line in work.observations()})
        self.assertIn("mock", {line.source for line in work.console()})

    def test_afterimage_keeps_exact_rounding_equality_and_incomplete_cases(self):
        work = self.workspace
        rounding = work.afterimage("rounding")
        speed = next(row for row in rounding.rows if row.field == "speed_factor")
        self.assertEqual((speed.before, speed.after, speed.disposition, speed.rounding),
                         ("0.55", "0.5500000000000002", "changed", True))
        self.assertEqual(rounding.code, 10)
        self.assertTrue(rounding.before_at.endswith("Z"))
        self.assertTrue(rounding.after_at.endswith("Z"))
        self.assertEqual(work.afterimage("mixed").code, 11)
        self.assertTrue(any(row.disposition == "unavailable" for row in work.afterimage("mixed").rows))
        self.assertEqual(work.afterimage("restored").code, 0)
        self.assertEqual(work.afterimage("../untrusted").code, 2)
        with tempfile.TemporaryDirectory() as missing:
            self.assertEqual(Workspace(Demo(), missing).afterimage().code, 1)


if __name__ == "__main__":
    unittest.main()
