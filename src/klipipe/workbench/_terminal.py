"""Main-thread terminal ownership for the PHASEGLASS shell."""

from contextlib import contextmanager
import fcntl
import importlib
import os
import select
import struct
import sys
import termios

from ._terminfo import REPEAT_TEMPLATE, affected_rep_runtime, private_rep_entry


MIN_COLS = 31
MIN_ROWS = 15
_TTY_ERRORS = (OSError, termios.error)
_REP_ERROR = "could not isolate Darwin Unicode repeat. Run PHASEGLASS with --ascii"


class TerminalError(Exception):
    """A fixed diagnostic suitable for startup or terminal shutdown."""


def preflight(resources, *, ascii_mode=False):
    if not os.isatty(0):
        raise TerminalError("standard input must be a terminal")
    if not os.isatty(1):
        raise TerminalError("standard output must be a terminal")
    name = os.environ.get("TERM")
    if not name:
        raise TerminalError("TERM is unset")
    if name == "dumb":
        raise TerminalError("TERM=dumb does not support full-screen mode")
    try:
        curses = importlib.import_module("curses")
    except ImportError:
        raise TerminalError("curses support is unavailable in this Python build") from None
    affected = affected_rep_runtime(curses, name, ascii_mode=ascii_mode)
    private = affected and resources.enter_context(private_rep_entry())
    try:
        curses.setupterm(name, fd=1)
        if curses.tigetstr("cup") is None or curses.tigetstr("clear") is None:
            raise TerminalError("terminfo lacks full-screen controls")
        if affected:
            repeat = curses.tigetstr("rep")
            if repeat is not None and (private or repeat == REPEAT_TEMPLATE):
                raise TerminalError(_REP_ERROR)
    except (curses.error, OSError):
        raise TerminalError("terminal has missing or invalid terminfo") from None
    try:
        os.get_terminal_size(1)
    except OSError:
        raise TerminalError("could not determine terminal dimensions") from None
    return curses, private


class Terminal:
    """A foreground lease with a complete kernel termios baseline."""

    def __init__(self, curses, *, private_terminfo=False):
        self.curses = curses
        self.window = None
        self._owns_modes = False
        self._saved = None
        self._private_terminfo = private_terminfo
        self.pgrp = os.getpgrp()

    @property
    def owns_modes(self):
        return self._owns_modes

    def foreground(self):
        try:
            return os.tcgetpgrp(0) == self.pgrp and os.tcgetpgrp(1) == self.pgrp
        except OSError:
            return False

    def acquire(self):
        if not self.foreground():
            raise TerminalError("workbench requires the foreground terminal")
        try:
            self._saved = termios.tcgetattr(0)
            self._owns_modes = True
            if self.window is None:
                self.window = self.curses.initscr()
                if self._private_terminfo and self.curses.tigetstr("rep") is not None:
                    raise TerminalError(_REP_ERROR)
            else:
                self.curses.def_shell_mode()
            self.curses.cbreak()
            self.curses.noecho()
            mode = termios.tcgetattr(0)
            mode[0] &= ~termios.IXON
            mode[3] |= termios.ISIG
            termios.tcsetattr(0, termios.TCSANOW, mode)
            self.curses.def_prog_mode()
            self.window.timeout(50)
            self.window.clearok(True)
        except (*_TTY_ERRORS, self.curses.error):
            raise TerminalError("could not initialize the full-screen terminal") from None

    def restore(self):
        """Restore kernel attributes without output. Safe on the watchdog thread."""
        if not self._owns_modes or not self.foreground():
            return False
        try:
            termios.tcsetattr(0, termios.TCSANOW, self._saved)
            actual = termios.tcgetattr(0)
            if actual == self._saved:
                return True
            if sys.platform != "darwin" or not (self._saved[3] & termios.ICANON):
                return False
            pending = self._saved.copy()
            pending[3] |= termios.PENDIN
            if actual != pending or not self.foreground():
                return False
            # XNU can defer canonical input processing on this transition.
            # A slave readiness check settles PENDIN without consuming input.
            fcntl.ioctl(0, termios.FIONREAD, struct.pack("i", 0))
            return termios.tcgetattr(0) == self._saved
        except _TTY_ERRORS:
            return False

    @contextmanager
    def _nonblocking_output(self):
        # Curses configuration/reset calls can emit controls with the GIL
        # held. Use a private file description without changing shell flags.
        fd = os.open(os.ttyname(1), os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            if os.fstat(fd).st_rdev != os.fstat(1).st_rdev:
                raise TerminalError("terminal output changed during cleanup")
            saved = os.dup(1)
            inheritable = os.get_inheritable(1)
            try:
                os.dup2(fd, 1, inheritable=inheritable)
                yield
            finally:
                os.dup2(saved, 1, inheritable=inheritable)
                os.close(saved)
        finally:
            os.close(fd)

    def release(self):
        """Restore termios, then give ncurses a chance to reset its display."""
        if not self._owns_modes:
            return True
        if not self.foreground():
            self._owns_modes = False
            return True
        restored = self.restore()
        try:
            if self.foreground():
                # Waiting for a writable terminal releases the GIL. Shutdown
                # can still force exit if the reader never returns.
                select.select((), (1,), ())
                if self.foreground():
                    with self._nonblocking_output():
                        self.curses.endwin()
        except (*_TTY_ERRORS, self.curses.error, TerminalError):
            # Presentation is best effort. Check termios independently.
            pass
        finally:
            if self.foreground():
                restored = self.restore()
            self._owns_modes = False
        return restored

    def dimensions(self):
        columns, rows = os.get_terminal_size(1)
        if (rows, columns) != self.window.getmaxyx() and rows > 0 and columns > 0:
            self.curses.resizeterm(rows, columns)
            self.window.clearok(True)
        return columns, rows
