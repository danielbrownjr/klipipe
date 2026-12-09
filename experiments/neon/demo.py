"""Run the local, synthetic Project Neon terminal demonstration."""

import argparse
import os
import sys

from model import SCENARIOS


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scenario", choices=SCENARIOS, default="ready")
    parser.add_argument("--fps", type=int, choices=(2, 5, 10), default=5)
    parser.add_argument("--theme", choices=("neon", "instrument", "mono"), default="neon")
    parser.add_argument("--ascii", action="store_true", dest="ascii")
    parser.add_argument("--trace-fd", type=int, default=None, help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    if any(stream is None or not stream.isatty() for stream in (sys.stdin, sys.stdout)):
        print("neon: run the synthetic demo in an interactive terminal", file=sys.stderr)
        return 2
    if os.environ.get("TERM", "dumb") == "dumb":
        print("neon: this terminal lacks full-screen controls", file=sys.stderr)
        return 2
    if "NO_COLOR" in os.environ:
        options.theme = "mono"
    if options.trace_fd is not None:
        try:
            os.set_blocking(options.trace_fd, False)
        except OSError:
            parser.error("invalid trace descriptor")
    try:
        from concept import run
    except (ImportError, ModuleNotFoundError) as error:
        if error.name in {"curses", "_curses"}:
            print("neon: use a Python build with curses and system terminfo", file=sys.stderr)
            return 3
        print(f"neon: terminal support is unavailable ({error.name or 'optional dependency'}). "
              "Install this concept's requirements in a disposable environment.", file=sys.stderr)
        return 3
    try:
        return run(options) or 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
