"""Internal PHASEGLASS terminal shell. Views consume immutable snapshots."""

import os
import signal
import sys
from threading import current_thread, main_thread
from time import monotonic, sleep

from ..errors import ClientError
from ._shutdown import SHUTDOWN_GRACE, Shutdown
from ._terminal import MIN_COLS, MIN_ROWS, Terminal, TerminalError, preflight
from ._worker import ObserverWorker
from .state import StateStore
from .transport import ObserverTransport, TransportOutcome


_FRAME_PERIOD = .2


def _line(screen, row, label):
    height, width = screen.getmaxyx()
    if row < height and width > 1:
        screen.addnstr(row, 0, label, width - 1)


def _draw_status(screen, snapshot, resumed_at):
    rows, columns = screen.getmaxyx()
    _line(screen, 0, f"PHASEGLASS  {columns} x {rows}")
    _line(screen, 2, f"Link: {snapshot.connection.value}")
    _line(screen, 3, f"Klippy: {snapshot.klippy.value}")
    _line(screen, 5, "q Exit")
    if resumed_at is not None and (snapshot.last_message_monotonic is None
                                   or snapshot.last_message_monotonic < resumed_at):
        _line(screen, 6, "Waiting for a post-resume frame")


def _draw_cover(screen):
    _line(screen, 0, "PHASEGLASS")
    _line(screen, 2, "Resize to 31 x 15")
    _line(screen, 3, "q Exit")


def _diagnostic(message):
    try:
        if os.isatty(2) and os.tcgetpgrp(2) != os.getpgrp():
            return
        print(f"phaseglass: {message}", file=sys.stderr)
    except OSError:
        pass


def _loop(terminal, shutdown, worker, store, draw):
    started = False
    last_view = last_size = None
    next_frame = 0.0
    resumed_at = None
    while shutdown.signum is None:
        if shutdown.suspend_requested:
            shutdown.suspend_requested = False
            if terminal.foreground():
                if not terminal.release():
                    raise TerminalError("could not restore terminal before suspend")
                if shutdown.signum is None:
                    # Curses has ended its display before the shell gets the
                    # tty back. SIGSTOP also works for orphaned test groups.
                    os.kill(os.getpid(), signal.SIGSTOP)
                    resumed_at = monotonic()
                last_size = None
            continue
        if not terminal.foreground():
            terminal.release()
            sleep(.05)
            continue
        if not terminal.owns_modes:
            terminal.acquire()
            last_size = None
        size = terminal.dimensions()
        cover = size[0] < MIN_COLS or size[1] < MIN_ROWS
        if not cover and not started:
            worker.start()
            started = True
        if started and worker.done:
            if worker.failure is not None:
                return 3, worker.failure
            outcome = worker.outcome
            if outcome is TransportOutcome.AUTH_REJECTED:
                return 3, "Moonraker authorization rejected"
            if outcome is TransportOutcome.TLS_FAILED:
                return 3, "Moonraker TLS certificate rejected"
            return 3, "workbench observer stopped unexpectedly"

        screen = terminal.window
        view = store.snapshot()
        if (size != last_size or (not cover and view is not last_view)) and monotonic() >= next_frame:
            screen.erase()
            if cover:
                _draw_cover(screen)
            elif draw is None:
                _draw_status(screen, view, resumed_at)
            else:
                draw(screen, view)
            # CPython's window.refresh releases the GIL around wrefresh.
            # curses.doupdate does not, so it cannot own a blocking write here.
            screen.refresh()
            last_view, last_size = view, size
            next_frame = monotonic() + _FRAME_PERIOD
        if shutdown.signum is None and not shutdown.suspend_requested and terminal.foreground():
            if screen.getch() == ord("q"):
                break
    return 0, None


def run(url, *, draw=None):
    """Run the read-only shell on the main thread with a private observer."""
    if current_thread() is not main_thread():
        _diagnostic("full-screen mode requires the main thread")
        return 2
    try:
        terminal = Terminal(preflight())
        if not terminal.foreground():
            raise TerminalError("workbench requires the foreground terminal")
    except TerminalError as error:
        _diagnostic(error)
        return 2

    store = StateStore()
    try:
        worker = ObserverWorker(ObserverTransport(url, store))
    except (ClientError, ValueError):
        _diagnostic("workbench observer configuration was rejected")
        return 3

    shutdown = Shutdown(terminal.restore)
    code, message = 0, None
    try:
        with shutdown:
            active = False
            try:
                terminal.acquire()
                active = True
                code, message = _loop(terminal, shutdown, worker, store, draw)
            except TerminalError as error:
                code, message = (3 if active else 2), str(error)
            except Exception:
                code, message = (3 if active else 2), (
                    "workbench presentation failed" if active else "could not initialize the full-screen terminal"
                )
            finally:
                shutdown.arm()
                worker.stop()
                if not terminal.release() and code == 0:
                    code, message = 3, "could not restore the original terminal attributes"
                while not worker.join(SHUTDOWN_GRACE):
                    # A hung worker must not disarm the process deadline.
                    pass
                if message is not None and shutdown.signum is None and terminal.foreground():
                    _diagnostic(message)
    except (OSError, RuntimeError, ValueError):
        _diagnostic("could not establish workbench terminal lifecycle")
        return 2
    return 128 + shutdown.signum if shutdown.signum else code
