"""Character input and an ordered viewport for a shared tty."""

import asyncio
import errno
import os
import stat
import termios
import unicodedata
from contextlib import contextmanager

from .terminal import columns, mobile_layout, styled


PASTE_ON = "\x1b[?2004h"
PASTE_OFF = "\x1b[?2004l"
MAX_VIEW_COLUMNS = 240
REDRAW_INTERVAL = 0.025


def terminal_controls(stdin, stdout, stderr):
    """Return locally described cursor capabilities for one foreground tty."""
    streams = (stdin, stdout, stderr)
    if any(stream is None or not stream.isatty() for stream in streams):
        return None
    terminal = os.environ.get("TERM")
    if not terminal or terminal == "dumb":
        return None
    try:
        import curses
    except ImportError:
        return None
    try:
        descriptors = tuple(stream.fileno() for stream in streams)
        devices = tuple(os.fstat(fd) for fd in descriptors)
        if any(not stat.S_ISCHR(device.st_mode) for device in devices):
            return None
        if len({device.st_rdev for device in devices}) != 1:
            return None
        if os.tcgetpgrp(descriptors[0]) != os.getpgrp():
            return None
        curses.setupterm(terminal, descriptors[2])
        erase = curses.tigetstr("el")
        left = curses.tigetstr("cub1")
        if not erase or not left or b"$<" in erase or b"$<" in left:
            return None
        return "\r" + erase.decode("ascii"), left.decode("ascii")
    except (OSError, ValueError, curses.error):
        return None


class CharacterInput:
    def __init__(self, fd):
        self.fd = fd
        try:
            self.saved = termios.tcgetattr(fd)
        except termios.error as error:
            raise OSError(*error.args) from None
        self.mode = list(self.saved)
        self.mode[6] = list(self.saved[6])
        self.mode[3] &= ~(termios.ICANON | termios.ECHO | termios.IEXTEN)
        self.mode[6][termios.VMIN] = 1
        self.mode[6][termios.VTIME] = 0
        self.active = False

    def foreground(self):
        try:
            return os.tcgetpgrp(self.fd) == os.getpgrp()
        except OSError:
            return False

    def enable(self):
        try:
            termios.tcsetattr(self.fd, termios.TCSANOW, self.mode)
        except termios.error as error:
            raise OSError(*error.args) from None
        self.active = True

    def restore(self):
        if not self.active:
            return
        self.active = False
        if not self.foreground():
            return
        try:
            termios.tcsetattr(self.fd, termios.TCSANOW, self.saved)
        except termios.error as error:
            # A hung-up or detached tty no longer has attributes to restore.
            if error.args[0] not in (errno.EIO, errno.ENOTTY):
                raise OSError(*error.args) from None


@contextmanager
def character_input(fd):
    mode = CharacterInput(fd)
    mode.enable()
    try:
        yield mode
    finally:
        mode.restore()


def cell_width(char):
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("F", "W") else 1


def viewport(text, cursor, budget):
    """Return a cursor-centered excerpt and the cursor's distance from its end."""
    sizes = [cell_width(char) for char in text]
    if sum(sizes) <= budget:
        return text, sum(sizes[cursor:])

    inside = max(0, budget - 2)
    start, used = cursor, 0
    while start and used + sizes[start - 1] <= inside:
        start -= 1
        used += sizes[start]

    end, after_cursor = cursor, 0
    while end < len(text) and used + after_cursor + sizes[end] <= inside:
        after_cursor += sizes[end]
        end += 1

    prefix = "<" if start and budget >= 2 else ""
    suffix = ">" if end < len(text) else ""
    return prefix + text[start:end] + suffix, after_cursor + len(suffix)


class EditorTerminal:
    """Draw CLI-owned text on stderr, ordered with console bytes on stdout."""

    def __init__(self, writer, controls, stream, *, forced_compact, color):
        self.writer = writer
        self.erase, self.left = controls
        self.stream = stream
        self.forced_compact = forced_compact
        self.color = color
        self.editor = None
        self.width = min(MAX_VIEW_COLUMNS, columns(self.stream))
        self.display_key = None
        self.display = ""
        self.loop = asyncio.get_running_loop()
        self.redraw_timer = None
        self.visible = False
        self.active = True

    def prompt(self):
        width = self.width
        marker = "k>" if mobile_layout(width, self.forced_compact) else "klip>"
        if width < 5:
            marker = ">" if width >= 3 else ""
        return width, marker

    def redraw(self):
        if self.active and self.editor is not None and self.redraw_timer is None:
            self.redraw_timer = self.loop.call_later(REDRAW_INTERVAL, self._paint)

    def _cancel_redraw(self):
        if self.redraw_timer is not None:
            self.redraw_timer.cancel()
            self.redraw_timer = None

    def _paint(self):
        self.redraw_timer = None
        if not self.active or self.editor is None or self.writer.error is not None:
            return
        # A single deferred redraw is enough until ordered console bytes catch up.
        if self.writer.terminal_backlogged():
            self.redraw()
            return
        key = self.width, self.editor.text, self.editor.cursor
        if key != self.display_key:
            width, marker = self.prompt()
            room = max(1, width - len(marker) - 2)
            text, left = viewport(self.editor.text, self.editor.cursor, room)
            prompt = styled(marker, "1;36", enabled=self.color) + " " if marker else ""
            self.display = self.erase + prompt + text + self.left * left
            self.display_key = key
        self.visible = self.writer.write_terminal(PASTE_ON + self.display) is not None

    def resize(self):
        self.width = min(MAX_VIEW_COLUMNS, columns(self.stream))
        self.redraw()

    def before_console(self):
        if self.active and self.visible:
            self.writer.write_terminal(self.erase)
            self.visible = False

    def suspend(self):
        self.active = self.visible = False
        self._cancel_redraw()
        return self.writer.write_terminal(self.erase + PASTE_OFF)

    def resume(self):
        self.active = True
        self.writer.write_terminal(PASTE_ON)
        self.resize()

    def begin(self, editor):
        self.editor = editor
        self.resize()

    def warning(self, message):
        self.writer.write_terminal(self.erase + "klip: " + message + "\n")
        self.redraw()

    def completion_batch(self, lines):
        if (not self.active or self.editor is None or self.writer.error is not None
                or self.writer.terminal_backlogged()):
            return False
        self.visible = False
        admitted = self.writer.write_terminal(self.erase + "\n".join(lines) + "\n")
        self.redraw()
        return admitted is not None

    def finish(self, line):
        if self.editor is None:
            return
        self.editor = None
        self._cancel_redraw()
        self.visible = False
        if not self.active:
            return
        if line is None:
            self.writer.write_terminal(self.erase + "\n")
        else:
            _, marker = self.prompt()
            self.writer.write_terminal(self.erase + marker + " " + line + "\n")
