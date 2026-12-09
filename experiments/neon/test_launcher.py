"""Check that launcher guards leave the console untouched."""

import builtins
import io
import unittest
from unittest.mock import Mock, patch

import demo


class LauncherTests(unittest.TestCase):
    def test_redirected_stdout_refuses_full_screen(self):
        output, error = io.StringIO(), io.StringIO()
        with patch.object(demo.sys, "stdin", Mock(isatty=Mock(return_value=True))), \
                patch.object(demo.sys, "stdout", output), patch.object(demo.sys, "stderr", error):
            self.assertEqual(demo.main([]), 2)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("interactive terminal", error.getvalue())

    def test_unavailable_curses_explains_runtime_requirement(self):
        original_import = builtins.__import__

        def import_without_curses(name, *args, **kwargs):
            if name == "concept":
                raise ModuleNotFoundError(name="_curses")
            return original_import(name, *args, **kwargs)

        terminal = Mock(isatty=Mock(return_value=True))
        error = io.StringIO()
        with patch.dict(demo.os.environ, {"TERM": "xterm"}), \
                patch.object(demo.sys, "stdin", terminal), patch.object(demo.sys, "stdout", terminal), \
                patch.object(demo.sys, "stderr", error), patch.object(builtins, "__import__", import_without_curses):
            self.assertEqual(demo.main([]), 3)
        self.assertIn("Python build with curses and system terminfo", error.getvalue())
        terminal.write.assert_not_called()
