"""Optional disposable numeric instrumentation for the PTY driver."""

import json
import os
import signal
import time


def mark(options, event, **metadata):
    fd = options.trace_fd
    if fd is None:
        return
    record = {"event": event, "ns": time.monotonic_ns(), **metadata}
    try:
        os.write(fd, (json.dumps(record, separators=(",", ":")) + "\n").encode("ascii"))
    except (OSError, UnicodeError):
        pass


def install_signals(stop):
    def handle(signum, _frame):
        stop(signum)
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, handle)
