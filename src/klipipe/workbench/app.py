"""Internal PHASEGLASS terminal shell. Views consume immutable snapshots."""

from contextlib import ExitStack
from math import isfinite
import os
import signal
import sys
from threading import current_thread, main_thread
from time import monotonic, sleep

from ..errors import ClientError
from ._shutdown import Shutdown
from ._terminal import MIN_COLS, MIN_ROWS, Terminal, TerminalError, preflight
from ._worker import ObserverWorker
from .afterimage import AfterimageError, load_afterimage
from .state import StateStore
from .transport import ObserverTransport, TransportOutcome


_DEFAULT_FPS = 5
_MAX_FPS = 10
# Allow the unchanged one-second WebSocket close timeout and worker teardown.
_OBSERVER_JOIN_TIMEOUT = 1.25


def _line(screen, row, label):
    height, width = screen.getmaxyx()
    if row < height and width > 1:
        screen.addnstr(row, 0, label, width - 1)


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


def _loop(terminal, shutdown, worker, store, draw, views, fps):
    from .ui.views import Action

    started = False
    previous_key = None
    outcome_code = 0
    next_check = 0.0
    resumed_at = None
    keypad = False
    while shutdown.signum is None:
        if shutdown.suspend_requested:
            shutdown.suspend_requested = False
            if terminal.foreground():
                if not terminal.release():
                    raise TerminalError("could not restore terminal before suspend")
                keypad = False
                if shutdown.signum is None:
                    # Leave display and terminal modes before the shell takes
                    # foreground ownership; resume only after foreground returns.
                    os.kill(os.getpid(), signal.SIGSTOP)
                    resumed_at = monotonic()
                previous_key = None
            continue
        if not terminal.foreground():
            terminal.release()
            keypad = False
            sleep(.05)
            continue
        if not terminal.owns_modes:
            terminal.acquire()
            previous_key = None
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
                if views is None:
                    return 3, "Moonraker authorization rejected"
                outcome_code = 3
            elif outcome is TransportOutcome.TLS_FAILED:
                if views is None:
                    return 3, "Moonraker TLS certificate rejected"
                outcome_code = 3
            else:
                return 3, "workbench observer stopped unexpectedly"

        screen = terminal.window
        if views is not None and not keypad and not cover:
            # Keypad setup can emit terminal control bytes with the GIL held.
            with terminal._nonblocking_output():
                screen.keypad(True)
            terminal.curses.set_escdelay(25)
            keypad = True
        snapshot = store.snapshot()
        now = monotonic()
        if now >= next_check:
            if cover:
                key = (size, "cover")
            elif views is None:
                key = (size, snapshot)
            else:
                key = views.frame_key(snapshot, size, now, resumed_at)
            if key != previous_key:
                screen.erase()
                if cover:
                    _draw_cover(screen)
                elif views is None:
                    draw(screen, snapshot)
                else:
                    views.render(screen, snapshot, now, resumed_at, terminal._nonblocking_output)
                # window.refresh releases the GIL around wrefresh. This
                # remains the only blocking presentation call.
                screen.refresh()
                previous_key = key
            next_check = monotonic() + 1 / fps
        if shutdown.signum is None and not shutdown.suspend_requested and terminal.foreground():
            pressed = screen.getch()
            if views is None or cover:
                if pressed == ord("q"):
                    break
            else:
                action = views.key(pressed, snapshot, monotonic())
                if action is Action.QUIT:
                    break
                if action in (Action.CATALOG, Action.REFRESH):
                    worker.request_catalog(refresh=action is Action.REFRESH)
                elif action in (Action.DISCLOSE, Action.HIDE):
                    worker.set_observation_text(action is Action.DISCLOSE)
    return outcome_code, None


def run(url, *, draw=None, fps=_DEFAULT_FPS, theme="neon", ascii_mode=False, afterimage_paths=None):
    """Run the read-only shell on the main thread with a private observer."""
    if current_thread() is not main_thread():
        _diagnostic("full-screen mode requires the main thread")
        return 2
    with ExitStack() as startup:
        return _run(startup, url, draw, fps, theme, ascii_mode, afterimage_paths)


def _run(startup, url, draw, fps, theme, ascii_mode, afterimage_paths):
    try:
        curses, private = preflight(startup, ascii_mode=ascii_mode)
        terminal = Terminal(curses, private_terminfo=private)
        if not terminal.foreground():
            raise TerminalError("workbench requires the foreground terminal")
    except TerminalError as error:
        _diagnostic(error)
        return 2

    if type(fps) not in (int, float) or not 0 < fps or (
        type(fps) is float and not isfinite(fps)
    ):
        _diagnostic("invalid workbench presentation rate")
        return 2
    fps = min(fps, _MAX_FPS)
    views = None
    if draw is None:
        from .ui.screen import THEMES
        from .ui.views import Workbench

        if theme not in THEMES:
            _diagnostic("unknown workbench theme")
            return 2
        comparison = error = None
        if afterimage_paths is not None:
            try:
                comparison = load_afterimage(*afterimage_paths)
            except AfterimageError as exc:
                error = str(exc)
            except (TypeError, ValueError):
                error = "choose two local Afterimage snapshots"
        views = Workbench(terminal.curses, theme=theme, ascii_mode=ascii_mode,
                          comparison=comparison, error=error)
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
                # ncurses now owns the selected entry. Drop the private
                # lookup directory before any rendering or observer work.
                startup.close()
                code, message = _loop(terminal, shutdown, worker, store, draw, views, fps)
            except TerminalError as error:
                code, message = (3 if active else 2), str(error)
            except Exception:
                code, message = (3 if active else 2), (
                    "workbench presentation failed" if active else "could not initialize the full-screen terminal"
                )
            finally:
                shutdown.arm_terminal_cleanup()
                worker.stop()
                if not terminal.release() and code == 0:
                    code, message = 3, "could not restore the original terminal attributes"
                if message is not None and shutdown.signum is None and terminal.foreground():
                    _diagnostic(message)
                shutdown.finish_terminal_cleanup()
                if not worker.join(_OBSERVER_JOIN_TIMEOUT):
                    # Interpreter shutdown may otherwise wait on the worker's
                    # executor. The terminal lease has already been released.
                    os._exit(128 + shutdown.signum if shutdown.signum else 3)
                worker_failed = worker.failure is not None or worker.outcome in (
                    TransportOutcome.AUTH_REJECTED, TransportOutcome.TLS_FAILED,
                )
                if code == 0 and worker_failed:
                    code = 3
    except (OSError, RuntimeError, ValueError):
        _diagnostic("could not establish workbench terminal lifecycle")
        return 2
    return 128 + shutdown.signum if shutdown.signum else code
