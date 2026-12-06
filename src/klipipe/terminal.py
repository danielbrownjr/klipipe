"""Presentation for CLI-owned text on a terminal."""

import os
from urllib.parse import urlsplit


MOBILE_COLUMNS = 40


def mobile_layout(width: int, forced: bool) -> bool:
    return forced or width <= MOBILE_COLUMNS


def supports_color(stream) -> bool:
    if not stream or not stream.isatty() or os.environ.get("NO_COLOR"):
        return False
    term = os.environ.get("TERM")
    if not term or term == "dumb":
        return False
    try:
        import curses
    except ImportError:
        return False
    try:
        curses.setupterm(term, stream.fileno())
        return curses.tigetnum("colors") >= 8
    except (curses.error, OSError):
        return False


def columns(stream) -> int:
    try:
        return os.get_terminal_size(stream.fileno()).columns or 80
    except OSError:
        return 80


def styled(text: str, sgr: str, *, enabled: bool) -> str:
    return f"\x1b[{sgr}m{text}\x1b[0m" if enabled else text


def connection_label(url: str) -> str:
    parts = urlsplit(url)
    authority = parts.netloc
    if not (authority.isascii() and authority.isprintable()):
        return ""
    return f"{parts.scheme}://{authority}"
