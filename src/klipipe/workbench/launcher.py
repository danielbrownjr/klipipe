"""Public PHASEGLASS arguments, validated before acquiring the terminal."""

import argparse
from importlib.metadata import version
import os

from ..config import auth_headers, endpoint, is_cleartext_remote
from ..terminal import escaped_excerpt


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
    connection.add_argument("--host", help="Moonraker hostname or IP (default: 127.0.0.1)")
    connection.add_argument("--port", type=int, help="Moonraker port (default: 7125)")

    presentation = command.add_argument_group("Presentation")
    presentation.add_argument("--theme", choices=("neon", "instrument", "mono"), default="neon",
                              help="starting palette (default: neon)")
    presentation.add_argument("--fps", metavar="FPS", type=int, choices=range(1, 11), default=5,
                              help="maximum presentation updates per second, from 1 to 10 (default: 5)")
    presentation.add_argument("--ascii", action="store_true", help="use ASCII presentation glyphs")
    presentation.add_argument("--afterimage", nargs=2, metavar=("BEFORE", "AFTER"),
                              help="select two local snapshot files for the Afterimage view")

    args = command.parse_args(argv)
    try:
        url = endpoint(args.host, args.port, args.url)
        _, secret = auth_headers()
    except ValueError as exc:
        command.error(str(exc))
    if secret and is_cleartext_remote(url):
        command.error("use wss:// for credentials to non-loopback Moonraker endpoints")

    from .app import run

    try:
        return run(url, fps=args.fps, theme=args.theme, ascii_mode=args.ascii, afterimage_paths=args.afterimage)
    except KeyboardInterrupt:
        return 130
