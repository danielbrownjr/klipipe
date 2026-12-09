import json
import unittest
from decimal import Decimal
from unittest.mock import patch

from klipipe.errors import ClientError
from klipipe.observation import HISTORY_LIMIT, POLL_INTERVAL, Observation


def row(message, server_time=1, kind="command"):
    return {"type": kind, "time": server_time, "message": message}


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.lines = []
        self.probe = Observation(self.lines.append, "secret-token", as_json=True, show_text=True)

    def history(self, *rows):
        self.probe.history({"gcode_store": list(rows)})

    def events(self):
        return [json.loads(line, parse_float=Decimal) for line in self.lines]

    def event_types(self):
        return [event["type"] for event in self.events()]

    def test_cold_baseline_skips_existing_commands_and_cached_responses(self):
        previous = (row("old command"), row("old response", 2, "response"))
        self.history(*previous)
        self.history(*previous)
        start, = self.events()
        stamp = start["observed_at"]
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        self.assertEqual(start, {
            "schema_version": 1, "type": "observation_start", "observed_at": stamp,
            "source": "klipipe", "mode": "best_effort", "poll_interval_s": POLL_INTERVAL,
            "history_limit": HISTORY_LIMIT,
        })

    def test_response_before_history_emits_start_once_and_keeps_feeds_independent(self):
        self.probe.response("live before the first reply")
        previous = row("old command")
        self.history(previous)
        self.probe.response("same text")
        self.history(previous, row("same text", 2, "response"), row("same text", 3))
        self.assertEqual(self.event_types(), [
            "observation_start", "response_observed", "response_observed", "command_observed",
        ])
        _, _, response, command = self.events()
        self.assertEqual(response["source"], "moonraker.notify_gcode_response")
        self.assertNotIn("server_time", response)
        self.assertNotIn("continuity", response)
        self.assertEqual(command["source"], "moonraker.gcode_store")
        self.assertEqual((command["server_time"], command["continuity"]), (3, "inferred"))

    def test_empty_window_can_show_first_retained_even_at_the_tail_limit(self):
        self.history()
        self.history()
        self.history(*(row(str(index), index) for index in range(HISTORY_LIMIT)))
        start, *commands = self.events()
        self.assertEqual(start["type"], "observation_start")
        self.assertEqual([event["text"] for event in commands], [str(index) for index in range(HISTORY_LIMIT)])
        self.assertTrue(all(event["continuity"] == "first_retained" for event in commands))
        self.assertEqual(len({event["observed_at"] for event in commands}), 1)

    def test_fifo_preserves_duplicate_occurrences_after_unique_overlap(self):
        old = row("old")
        response_anchor = row("text", 9, "response")
        command_anchor = row("text", 9)
        repeated = row("text", 3)
        self.history(old, response_anchor, command_anchor)
        self.history(response_anchor, command_anchor, repeated, repeated)
        self.history(response_anchor, command_anchor, repeated, repeated)
        start, first, second = self.events()
        self.assertEqual(start["type"], "observation_start")
        self.assertEqual(first, second)
        self.assertEqual((first["server_time"], first["text"], first["continuity"]), (3, "text", "inferred"))

    def test_full_unchanged_window_can_hide_replacement_with_identical_rows(self):
        previous = (row("indistinguishable"),) * HISTORY_LIMIT
        self.history(*previous)
        self.history(*previous)
        self.assertEqual(self.event_types(), ["observation_start"])

    def test_changed_window_with_multiple_overlaps_gaps_and_rebaselines(self):
        a, x, b, c = map(row, "AXBC")
        self.history(a, x, x)
        self.history(x, x, b)
        self.history(b, c)
        self.assertEqual(self.event_types(), ["observation_start", "observation_gap", "command_observed"])
        _, gap, command = self.events()
        self.assertEqual((gap["reason"], gap["missing"], gap["action"]),
                         ("history_ambiguous_overlap", None, "new_baseline"))
        self.assertEqual(command["text"], "C")

    def test_no_overlap_reports_unknown_gap_then_resumes_from_new_baseline(self):
        a, b, c, d, e = map(row, "ABCDE")
        self.history(a, b)
        self.history(c, d)
        self.history(d, e)
        _, gap, command = self.events()
        self.assertEqual((gap["type"], gap["reason"], gap["missing"], gap["action"]),
                         ("observation_gap", "history_no_overlap", None, "new_baseline"))
        self.assertEqual(command["text"], "E")

    def test_empty_after_nonempty_reports_gap_and_next_rows_are_first_retained(self):
        self.history(row("old"))
        self.history()
        self.history(row("new"))
        _, gap, command = self.events()
        self.assertEqual(gap["reason"], "history_no_overlap")
        self.assertEqual((command["text"], command["continuity"]), ("new", "first_retained"))

    def test_apparent_unique_overlap_is_marked_inferred(self):
        a, b, c, d = map(row, "ABCD")
        self.history(a, b, c)
        self.history(b, c, d)
        _, command = self.events()
        self.assertEqual((command["text"], command["continuity"]), ("D", "inferred"))
        self.assertNotIn("complete", command)
        self.assertNotIn("outcome", command)
        self.assertNotIn("request_id", command)

    def test_decimal_anchors_and_json_preserve_meaning_beyond_binary64_precision(self):
        first = row("repeat", Decimal("1760000000.00000001"))
        second = row("repeat", Decimal("1760000000.00000002"))
        precise = Decimal("1759999999.99999999999999999")
        self.assertEqual(float(first["time"]), float(second["time"]))
        self.history(first)
        self.history(second)
        self.history(second, row("another", precise))
        _, gap, command = self.events()
        self.assertEqual(gap["reason"], "history_no_overlap")
        self.assertEqual(command["server_time"], precise)
        self.assertIn('"server_time":1759999999.99999999999999999}', self.lines[-1])

    def test_malformed_history_is_rejected_without_start_or_peer_diagnostic(self):
        bad_results = (
            None, [], {}, {"gcode_store": "private"},
            {"gcode_store": [row("secret-token")] * (HISTORY_LIMIT + 1)},
            {"gcode_store": [row("secret-token"), "private"]},
            {"gcode_store": [row("secret-token", kind="private")]},
            {"gcode_store": [row(["secret-token"])]},
            {"gcode_store": [{"type": "command", "message": "secret-token"}]},
        )
        for result in bad_results:
            with self.subTest(result_type=type(result)), self.assertRaises(ClientError) as caught:
                self.probe.history(result)
            self.assertNotIn("private", str(caught.exception))
            self.assertNotIn("secret-token", str(caught.exception))
        self.assertEqual(self.lines, [])

    def test_malformed_and_overlong_timestamps_are_rejected(self):
        for timestamp in (
            True, "1", 1.0, float("inf"), Decimal("NaN"), Decimal("Infinity"),
            Decimal("1e999999"), Decimal("0." + "1" * 63), 10**64,
        ):
            with self.subTest(timestamp=timestamp), self.assertRaisesRegex(ClientError, "timestamp"):
                self.history(row("sensitive message", timestamp))
        self.assertEqual(self.lines, [])

    def test_timestamp_limit_retains_values_at_the_boundary_without_expanding_an_exponent(self):
        tiny = Decimal("1e-999999")
        boundary = Decimal("0." + "1" * 62)
        self.history()
        self.history(row("exponent", tiny), row("precision", boundary))
        _, exponent_event, boundary_event = self.events()
        self.assertEqual(exponent_event["server_time"], tiny)
        self.assertEqual(boundary_event["server_time"], boundary)
        self.assertIn('"server_time":1E-999999}', self.lines[-2])

    def test_transport_gap_can_be_only_event_and_terminates_stream(self):
        self.probe.terminate(transport_lost=True)
        self.probe.terminate()
        self.probe.response("late")
        self.history(row("late"))
        gap, = self.events()
        self.assertEqual((gap["type"], gap["reason"], gap["missing"], gap["action"]),
                         ("observation_gap", "transport_lost", None, "terminate"))

    def test_session_failure_can_be_only_event_and_keeps_first_termination_reason(self):
        self.probe.terminate()
        self.probe.terminate(transport_lost=True)
        self.probe.response("late")
        self.history(row("late"))
        gap, = self.events()
        self.assertEqual((gap["type"], gap["reason"], gap["missing"], gap["action"]),
                         ("observation_gap", "session_failed", None, "terminate"))

    def test_metadata_only_does_not_include_or_render_payload(self):
        for as_json in (True, False):
            with self.subTest(as_json=as_json):
                output = []
                probe = Observation(output.append, "private", as_json=as_json, show_text=False)
                with patch("klipipe.observation._excerpt") as excerpt:
                    probe.history({"gcode_store": []})
                    probe.response("private response")
                    probe.history({"gcode_store": [row("private command")]})
                excerpt.assert_not_called()
                self.assertEqual(len(output), 3)
                self.assertTrue(all("private" not in line for line in output))
                if as_json:
                    for line in output:
                        self.assertNotIn("text", json.loads(line))

    def test_text_escapes_controls_in_human_and_decoded_json(self):
        text = 'a "quote"\n\r\t\x1b\x85\u2028\u2029\u202e\ufeff\ud800\U000e0001\\ café 👋'
        expected = r'a "quote"\n\r\t\u001b\u0085\u2028\u2029\u202e\ufeff\ud800\U000e0001\\ café 👋'
        self.probe.response(text)
        self.assertEqual(self.events()[1]["text"], expected)
        human = []
        probe = Observation(human.append, "secret-token", as_json=False, show_text=True)
        probe.response(text)
        self.assertEqual(len(human[1].splitlines()), 1)
        self.assertTrue(human[1].endswith("response [live]  " + expected))

    def test_redaction_precedes_clipping_and_does_not_split_a_mask_or_escape(self):
        self.probe.response("x" * 1019 + "secret-token" + "tail")
        self.probe.response("x" * 1022 + "\x1b" + "tail")
        self.probe.response("secret-token")
        _, clipped_mask, clipped_escape, masked = self.events()
        self.assertEqual(clipped_mask["text"], "x" * 1019)
        self.assertTrue(clipped_mask["redacted"] and clipped_mask["text_truncated"])
        self.assertEqual(clipped_escape["text"], "x" * 1022)
        self.assertTrue(clipped_escape["text_truncated"])
        self.assertNotIn("redacted", clipped_escape)
        self.assertEqual(masked["text"], "[redacted]")
        self.assertTrue(masked["redacted"])
        self.assertNotIn("text_truncated", masked)

    def test_hidden_tail_credential_still_sets_redaction_flag(self):
        self.probe.response("x" * 2048 + "secret-token")
        event = self.events()[-1]
        self.assertEqual(event["text"], "x" * 1024)
        self.assertTrue(event["redacted"] and event["text_truncated"])
        self.assertNotIn("[redacted]", event["text"])

    def test_full_payload_matching_a_short_credential_only_emits_bounded_masks(self):
        probe = Observation(self.lines.append, "x", as_json=True, show_text=True)
        probe.response("x" * (2**19))
        event = self.events()[-1]
        self.assertEqual(event["text"], "[redacted]" * 102)
        self.assertTrue(event["redacted"] and event["text_truncated"])
