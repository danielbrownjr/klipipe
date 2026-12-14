"""Public PHASEGLASS arguments, validated before acquiring the terminal."""

import argparse
from importlib.metadata import version
import os
import re

from ..config import auth_headers, endpoint, is_cleartext_remote
from ..terminal import escaped_excerpt
from ._profile_identity import profile_key


_HOST_PORT = re.compile(r"(\[[^\[\]]+\]|[^:\[\]]+):([0-9]{1,5})")


def _workbench_endpoint(host, port, url):
    inline = _HOST_PORT.fullmatch(host) if host is not None and url is None else None
    if inline is not None:
        if port is not None:
            raise ValueError("--host with an inline port cannot be combined with --port")
        host, port = inline[1], int(inline[2])
    return endpoint(host, port, url)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse may include rejected argument text. Mask first, then escape
        # control characters and bound the diagnostic.
        for name in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN"):
            secret = os.environ.get(name)
            if secret:
                message = message.replace(secret, "[redacted]")
        super().error(escaped_excerpt(message))


def main(argv=None, *, prog="phaseglass") -> int:
    command = _Parser(
        prog=prog,
        description="PHASEGLASS is a read-only Klipipe workbench for Moonraker.",
        allow_abbrev=False,
        epilog="Press ? for controls. Use klip --interactive for explicit G-code execution.",
    )
    # Python 3.14 added argparse colors. These diagnostics are plain on every
    # supported interpreter, independently of the workbench's curses palette.
    command.color = False
    command.add_argument("--version", action="version", version=f"%(prog)s {version('klipipe')}")

    connection = command.add_argument_group("Connection")
    connection.add_argument("--url", metavar="URL", help="full ws:// or wss:// Moonraker endpoint")
    connection.add_argument("--host", help="Moonraker hostname or IP with optional :port (default: 127.0.0.1)")
    connection.add_argument("--port", type=int, help="Moonraker port (default: 7125)")

    presentation = command.add_argument_group("Presentation")
    presentation.add_argument("--theme", choices=("neon", "instrument", "mono"), default="neon",
                              help="starting palette (default: neon)")
    presentation.add_argument("--fps", metavar="FPS", type=int, choices=range(1, 11), default=5,
                              help="maximum presentation updates per second, from 1 to 10 (default: 5)")
    presentation.add_argument("--ascii", action="store_true", help="use ASCII presentation glyphs")
    presentation.add_argument("--afterimage", nargs=2, metavar=("BEFORE", "AFTER"),
                              help="select two local snapshot files for the Afterimage view")
    presentation.add_argument("--profile", metavar="NAME", help="use a named local Deck profile")

    args = command.parse_args(argv)
    try:
        url = _workbench_endpoint(args.host, args.port, args.url)
        _, secret = auth_headers()
        selected_key = profile_key(url, args.profile, secret=secret)
    except ValueError as exc:
        command.error(str(exc))
    if secret and is_cleartext_remote(url):
        command.error("use wss:// for credentials to non-loopback Moonraker endpoints")

    from .app import run

    try:
        return run(url, fps=args.fps, theme=args.theme, ascii_mode=args.ascii,
                   afterimage_paths=args.afterimage, profile_key=selected_key, profile_secret=secret)
    except KeyboardInterrupt:
        return 130
