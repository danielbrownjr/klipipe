"""Production curses PTY runner with optional synthetic evidence hooks."""

import json
import os
from pathlib import Path
import sys
from time import monotonic

from klipipe.workbench import app
from klipipe.workbench._terminal import Terminal
from klipipe.workbench.state import StateStore

from .workbench_views_peer import SECRET


def main():
    url, trace, fps, mode, *files = sys.argv[1:]
    os.environ["MOONRAKER_API_KEY"] = SECRET
    if trace != "-":
        destination = Path(trace)
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)

        def receipt(event, **attributes):
            row = {"event": event, "monotonic": monotonic(), **attributes}
            os.write(fd, (json.dumps(row, ensure_ascii=True) + "\n").encode())

        class Window:
            def __init__(self, window):
                self.window = window

            def __getattr__(self, name):
                return getattr(self.window, name)

            def refresh(self):
                receipt("refresh-start")
                result = self.window.refresh()
                receipt("refresh-end")
                return result

            def addstr(self, row, column, value, style):
                if mode in {"trust", "deck", "deck-ascii"}:
                    receipt("addstr", row=row, column=column, text=value)
                return self.window.addstr(row, column, value, style)

        acquire, apply = Terminal.acquire, StateStore.apply

        def acquire_window(terminal):
            acquire(terminal)
            if not isinstance(terminal.window, Window):
                terminal.window = Window(terminal.window)

        def apply_update(store, update):
            accepted = apply(store, update)
            if accepted:
                receipt("applied", eventtime=update.eventtime, baseline=update.baseline)
            return accepted

        Terminal.acquire = acquire_window
        StateStore.apply = apply_update
    if mode in {"trust", "rates", "deck", "deck-ascii"}:
        from klipipe.workbench.launcher import main as launcher

        options = ["--url", url, "--fps", fps]
        if mode == "deck-ascii":
            options.append("--ascii")
        if files:
            options += ["--afterimage", *files]
        return launcher(options)
    return app.run(url, fps=int(fps), afterimage_paths=files or None)


if __name__ == "__main__":
    raise SystemExit(main())
