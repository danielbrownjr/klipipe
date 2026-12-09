import contextlib
import io
import os
import sys
import unittest
from unittest.mock import Mock, patch

import demo
from graphs import braille, spark
from model import Demo, EVENT_LIMIT, SAMPLE_LIMIT, safe_text


class ModelTests(unittest.TestCase):
    def test_same_seed_runs_same_independent_streams(self):
        a, b = Demo(42, "tour"), Demo(42, "tour")
        saved_states = set()
        for _ in range(420):
            self.assertEqual(a.advance(), b.advance())
            self.assertEqual(a.channels, b.channels)
            saved_states.add((a.frame.connection, a.frame.state))
        self.assertIn(("CONNECTING", "UNAVAILABLE"), saved_states)
        self.assertIn(("LINK UP", "WARMING"), saved_states)
        self.assertIn(("LINK UP", "PRINTING"), saved_states)
        self.assertGreater(a.rejected, 0)

    def test_large_burst_keeps_bounded_buffers(self):
        source = Demo(51, "burst")
        for _ in range(1700):
            source.advance()
        self.assertTrue(all(len(series) == SAMPLE_LIMIT for series in source.samples.values()))
        self.assertEqual(len(source.events), EVENT_LIMIT)

    def test_stale_and_missing_samples_remain_explicit(self):
        self.assertEqual(Demo(scenario="disconnected").channels["hotend"].quality, "unavailable")
        self.assertIsNone(Demo(scenario="missing").channels["chamber"].current)
        stale = Demo(scenario="stale")
        self.assertEqual(stale.channels["hotend"].quality, "stale")
        self.assertIsNone(stale.samples["hotend"][-1])

    def test_untrusted_data_is_bounded_and_escaped(self):
        source = Demo()
        self.assertFalse(source.ingest_event({"source": "history", "kind": "inferred", "text": "x" * 4097}))
        self.assertFalse(source.ingest_event({"source": ["history"], "kind": None, "text": "wrong"}))
        self.assertTrue(source.ingest_event({"source": "response", "kind": "live", "text": "\x1b[0m\n\u202e"}))
        self.assertNotIn("\x1b", source.events[-1].text)
        self.assertNotIn("\n", source.events[-1].text)
        self.assertEqual(safe_text("aaaSECRETabc", "SECRET", limit=5), "aaa[r...")

    def test_scaled_graphs_do_not_interpolate_missing_values(self):
        self.assertEqual(spark([None, None], 3), "   ")
        self.assertEqual(braille([1, None, 1], 3, 1, 0, 2, ascii=True), ["* *"])
        self.assertTrue(all(ord(char) < 128 for row in braille([1], 5, 2, 0, 2, target=1, ascii=True)
                            for char in row))


class LauncherTests(unittest.TestCase):
    def test_headless_guard_and_lazy_optional_dependency(self):
        tty = Mock(isatty=Mock(return_value=True))
        redirected = Mock(isatty=Mock(return_value=False))
        with patch.object(sys, "stdin", redirected), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(demo.main([]), 2)
            self.assertIn("interactive terminal", err.getvalue())
        with (patch.object(sys, "stdin", tty), patch.object(sys, "stdout", tty),
              patch.dict(os.environ, TERM="dumb"), contextlib.redirect_stderr(io.StringIO()) as err):
            self.assertEqual(demo.main([]), 2)
            self.assertIn("full-screen controls", err.getvalue())
        with (patch.object(sys, "stdin", tty), patch.object(sys, "stdout", tty),
              patch.dict(os.environ, TERM="xterm"), patch.dict(sys.modules, concept=None),
              contextlib.redirect_stderr(io.StringIO()) as err):
            self.assertEqual(demo.main([]), 3)
            self.assertIn("requirements", err.getvalue())
