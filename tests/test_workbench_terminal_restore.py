"""Check the exact foreground terminal restoration contract."""

import struct
import termios
import unittest
from unittest.mock import call, patch

from klipipe.workbench import _terminal


class WorkbenchTerminalRestoreTests(unittest.TestCase):
    def setUp(self):
        self.terminal = _terminal.Terminal(None)
        self.terminal._owns_modes = True
        self.saved = [0, 0, 0, termios.ICANON | termios.ECHO, 0, 0, []]
        self.terminal._saved = self.saved
        self.pending = self.saved.copy()
        self.pending[3] |= termios.PENDIN
        self.foreground = self.enter_patch(patch.object(self.terminal, "foreground", return_value=True))
        self.system = self.enter_patch(patch.object(_terminal, "sys"))
        self.system.platform = "darwin"
        self.set_modes = self.enter_patch(patch.object(termios, "tcsetattr"))
        self.get_modes = self.enter_patch(patch.object(termios, "tcgetattr"))
        self.readiness = self.enter_patch(patch.object(_terminal.fcntl, "ioctl"))

    def enter_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_exact_immediate_readback_needs_no_readiness_check(self):
        self.get_modes.return_value = self.saved
        self.assertTrue(self.terminal.restore())
        self.set_modes.assert_called_once_with(0, termios.TCSANOW, self.saved)
        self.get_modes.assert_called_once_with(0)
        self.readiness.assert_not_called()

    def test_darwin_added_pendin_requires_fresh_exact_readback(self):
        self.get_modes.side_effect = [self.pending, self.saved]
        self.assertTrue(self.terminal.restore())
        self.set_modes.assert_called_once_with(0, termios.TCSANOW, self.saved)
        self.assertEqual(self.get_modes.call_args_list, [call(0), call(0)])
        self.readiness.assert_called_once_with(0, termios.FIONREAD, struct.pack("i", 0))

    def test_darwin_echo_mismatch_never_attempts_readiness(self):
        mismatch = self.pending.copy()
        mismatch[3] ^= termios.ECHO
        self.get_modes.return_value = mismatch
        self.assertFalse(self.terminal.restore())
        self.readiness.assert_not_called()

    def test_linux_and_noncanonical_darwin_keep_exact_immediate_comparison(self):
        self.system.platform = "linux"
        self.get_modes.return_value = self.pending
        self.assertFalse(self.terminal.restore())

        self.system.platform = "darwin"
        self.saved[3] &= ~termios.ICANON
        self.pending[3] &= ~termios.ICANON
        self.assertFalse(self.terminal.restore())
        self.readiness.assert_not_called()

    def test_darwin_readiness_failure_keeps_restore_failure(self):
        self.get_modes.return_value = self.pending
        self.readiness.side_effect = OSError("readiness ioctl failed")
        self.assertFalse(self.terminal.restore())
        self.get_modes.assert_called_once_with(0)

    def test_darwin_rejects_any_difference_in_fresh_readback(self):
        mismatch = self.saved.copy()
        mismatch[3] ^= termios.ECHO
        for final in (self.pending, mismatch):
            with self.subTest(final=final):
                self.get_modes.side_effect = [self.pending, final]
                self.assertFalse(self.terminal.restore())

    def test_initial_foreground_loss_prevents_all_mode_operations(self):
        self.foreground.return_value = False
        self.assertFalse(self.terminal.restore())
        self.set_modes.assert_not_called()
        self.get_modes.assert_not_called()
        self.readiness.assert_not_called()

    def test_foreground_loss_after_set_prevents_readiness(self):
        self.foreground.side_effect = [True, False]
        self.get_modes.return_value = self.pending
        self.assertFalse(self.terminal.restore())
        self.set_modes.assert_called_once_with(0, termios.TCSANOW, self.saved)
        self.readiness.assert_not_called()
