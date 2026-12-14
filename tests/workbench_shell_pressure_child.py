"""Exercise the Stage 3 shell under real PTY pressure with side-band receipts."""

import asyncio
import curses
import json
import os
from pathlib import Path
from selectors import DefaultSelector
import sys
import termios
from threading import current_thread, enumerate as threads
from time import monotonic
from unittest.mock import patch

from klipipe.workbench import _shutdown, app
from klipipe.workbench.state import StateStore
from klipipe.workbench.transport import ObserverTransport


def modes(fd):
    actual = termios.tcgetattr(fd)
    controls = [item[0] if isinstance(item, bytes) else item for item in actual[-1]]
    return [*actual[:-1], controls]


def run(url, mode, gate_path, receipt_path):
    gate = Path(gate_path)
    started = monotonic()
    before = {thread.ident for thread in threads()}
    with open(receipt_path, "ab", buffering=0) as receipt:
        def log(event, **details):
            entry = {"event": event, "monotonic": monotonic(), "thread": current_thread().name,
                     **details}
            receipt.write((json.dumps(entry) + "\n").encode("ascii"))

        restore = termios.tcsetattr

        def traced_setattr(fd, flag, values):
            restore(fd, flag, values)
            log("termios", modes=modes(fd), foreground=os.tcgetpgrp(fd))

        class ReceiptSelector(DefaultSelector):
            def select(self, timeout=None):
                ready = super().select(timeout)
                if ready:
                    log("watchdog-wakeup")
                return ready

        original_apply = StateStore.apply

        def traced_apply(store, update):
            accepted = original_apply(store, update)
            if accepted:
                snapshot = store.snapshot()
                value = snapshot.field("extruder", "temperature").value
                if value in (22, 55, 72.5, 77):
                    log("telemetry", value=value, event_count=len(snapshot.events),
                        history_count=len(snapshot.histories.get("extruder", ())))
            return accepted

        init_observer = ObserverTransport.__init__

        async def no_reconnect(_seconds):
            log("retry-enter")
            try:
                await asyncio.Future()
            finally:
                log("retry-cancel")

        def measured_observer(observer, *args, **kwargs):
            if mode == "raw-backoff":
                kwargs["sleep"] = no_reconnect
            init_observer(observer, *args, **kwargs)
            log("observer-created")

        did_write = False
        ready = False

        def draw(screen, snapshot):
            nonlocal did_write, ready
            screen.erase()
            screen.addstr(0, 0, "PHASEGLASS pressure scaffold")
            screen.addstr(1, 0, "Synthetic terminal fixture")
            if snapshot.baseline_received and not ready:
                ready = True
                log("draw-ready", modes=modes(0), foreground=os.tcgetpgrp(0))
            if mode == "job" or did_write or not ready or not gate.exists():
                return
            did_write = True
            log("writer-enter", writer=mode, modes=modes(0), foreground=os.tcgetpgrp(0))
            if mode == "refresh":
                height, width = screen.getmaxyx()
                for index in range(128):
                    text = chr(65 + index % 26) * (width - 1)
                    for row in range(height - 1):
                        screen.addstr(row, 0, text)
                    screen.refresh()
            else:
                payload = memoryview(b"Z" * (1024 * 1024))
                while payload:
                    payload = payload[os.write(1, payload):]
            log("writer-return")
            screen.erase()
            screen.addstr(0, 0, "RECOVERED PRESSURE")
            screen.refresh()

        log("child-entry", pid=os.getpid(), group=os.getpgrp(), foreground=os.tcgetpgrp(0),
            term=os.getenv("TERM"), modes=modes(0))
        with (patch.object(termios, "tcsetattr", traced_setattr),
              patch.object(_shutdown, "DefaultSelector", ReceiptSelector),
              patch.object(StateStore, "apply", traced_apply),
              patch.object(ObserverTransport, "__init__", measured_observer)):
            code = app.run(url, draw=draw)
        log("app-return", code=code, elapsed=monotonic() - started, modes=modes(0),
            remaining_threads=[thread.name for thread in threads() if thread.ident not in before])
        return code


if __name__ == "__main__":
    sys.exit(run(*sys.argv[1:]))
