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


def compact_authority(authority: str, width: int) -> str:
    """Fit a printable, credential-masked authority into the mobile header."""
    if len(authority) <= width:
        return authority
    marker = "[redacted]"
    if marker in authority:
        return marker if len(marker) <= width else ""

    host, separator, port = authority.rpartition(":")
    if separator and port.isdecimal():
        suffix = f":{port}"
    else:
        host, suffix = authority, ""

    ipv6 = host.startswith("[") and host.endswith("]")
    frame = 2 if ipv6 else 0
    if width - len(suffix) < frame + 3:
        suffix = ""
    budget = width - len(suffix) - frame
    if budget < 2:
        return ""

    label = host[1:-1] if ipv6 else host
    if len(label) > budget:
        label = label[:budget - 1] + "~"
    if ipv6:
        label = f"[{label}]"
    return label + suffix
