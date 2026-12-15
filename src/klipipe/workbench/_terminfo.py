"""Private terminfo overlay for the verified Apple ncurses REP defect."""

from contextlib import ExitStack, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import stat
from struct import unpack_from
import sys
from tempfile import TemporaryDirectory


_TERM = "xterm-ghostty"
_ENTRY = Path("78") / _TERM
_AFFECTED_SHA256 = "7b9448b1abe6f0f36410f424fd269da67116e31aea600dfbbfca863d09a5bc20"
_MAX_ENTRY_BYTES = 64 * 1024
_REPEAT_INDEX = 121  # repeat_char in the standard terminfo string table.
REPEAT_TEMPLATE = b"%p1%c\x1b[%p2%{1}%-%db"


def affected_rep_runtime(curses, name, *, ascii_mode):
    version = getattr(curses, "ncurses_version", None)
    return (not ascii_mode and sys.platform == "darwin" and os.uname().machine == "arm64"
            and name == _TERM and version == (6, 0, 20150808))


def _cancel_rep(data):
    if len(data) < 12 or sha256(data).hexdigest() != _AFFECTED_SHA256:
        return None
    magic, names, flags, numbers, strings, text_size = unpack_from("<6H", data)
    if magic != 0x011A or strings <= _REPEAT_INDEX:
        return None
    # Standard format. The boolean section is padded to a 2-byte boundary.
    offsets = ((12 + names + flags + 1) & ~1) + 2 * numbers
    table = offsets + 2 * strings
    if table + text_size > len(data):
        return None
    slot = offsets + 2 * _REPEAT_INDEX
    value, = unpack_from("<h", data, slot)
    end = value + len(REPEAT_TEMPLATE) + 1
    if value < 0 or end > text_size or data[table + value:table + end] != REPEAT_TEMPLATE + b"\0":
        return None
    # The signed -2 string offset explicitly cancels the capability. Keep
    # all string data, aliases, and extended capability offsets intact.
    return data[:slot] + b"\xfe\xff" + data[slot + 2:]


def _read_entry(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        entry = stream.read(_MAX_ENTRY_BYTES + 1)
    return entry if len(entry) <= _MAX_ENTRY_BYTES else None


@contextmanager
def private_rep_entry():
    """Expose a verified derivative until the first curses screen is opened."""
    directory = os.environ.get("TERMINFO", "")
    if not os.path.isabs(directory):
        yield False
        return
    with ExitStack() as cleanup:
        try:
            entry = _read_entry(Path(directory) / _ENTRY)
            derived = _cancel_rep(entry) if entry is not None else None
            if derived is None:
                yield False
                return
            scratch = cleanup.enter_context(TemporaryDirectory(prefix="klipipe-terminfo."))
            target = Path(scratch) / _ENTRY
            target.parent.mkdir(mode=0o700)
            target.write_bytes(derived)
        except OSError:
            yield False
            return
        os.environ["TERMINFO"] = scratch
        cleanup.callback(os.environ.__setitem__, "TERMINFO", directory)
        yield True
