"""Internal PHASEGLASS terminal shell. Views consume immutable snapshots."""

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
_NO_PROFILE = object()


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


def _loop(terminal, shutdown, worker, store, draw, views, fps, profile=None):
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
                if profile is not None:
                    views.preference_status = profile.status
                layout = views.deck_layout(snapshot, size)
                key = views.frame_key(snapshot, size, now, resumed_at, layout=layout)
            if key != previous_key:
                screen.erase()
                if cover:
                    _draw_cover(screen)
                elif views is None:
                    draw(screen, snapshot)
                else:
                    views.render(screen, snapshot, now, resumed_at, terminal._nonblocking_output,
                                 layout=layout)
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
                action = views.key(pressed, snapshot, monotonic(), size)
                if action is Action.QUIT:
                    break
                if action in (Action.CATALOG, Action.REFRESH):
                    worker.request_catalog(refresh=action is Action.REFRESH)
                elif action in (Action.DISCLOSE, Action.HIDE):
                    worker.set_observation_text(action is Action.DISCLOSE)
    return outcome_code, None


def run(url, *, draw=None, fps=_DEFAULT_FPS, theme="neon", ascii_mode=False, afterimage_paths=None,
        profile_key=_NO_PROFILE, profile_secret=""):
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

    if type(fps) not in (int, float) or not 0 < fps or (
        type(fps) is float and not isfinite(fps)
    ):
        _diagnostic("invalid workbench presentation rate")
        return 2
    fps = min(fps, _MAX_FPS)
    store = StateStore()
    try:
        worker = ObserverWorker(ObserverTransport(url, store))
    except (ClientError, ValueError):
        _diagnostic("workbench observer configuration was rejected")
        return 3

    views = profile = None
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
        if profile_key is not _NO_PROFILE:
            from ._profile_session import PROFILE_CLOSE_WAIT, ProfileSession
            from ._profile_store import ProfileStore

            profile = ProfileSession(ProfileStore(profile_key, secret=profile_secret)
                                     if profile_key is not None else None)
        views = Workbench(terminal.curses, theme=theme, ascii_mode=ascii_mode,
                          comparison=comparison, error=error,
                          preferences=profile.initial if profile is not None else None,
                          save_preferences=profile.submit if profile is not None else None)

    shutdown = Shutdown(terminal.restore)
    code, message = 0, None
    try:
        with shutdown:
            active = False
            try:
                terminal.acquire()
                active = True
                code, message = _loop(terminal, shutdown, worker, store, draw, views, fps, profile)
            except TerminalError as error:
                code, message = (3 if active else 2), str(error)
            except Exception:
                code, message = (3 if active else 2), (
                    "workbench presentation failed" if active else "could not initialize the full-screen terminal"
                )
            finally:
                shutdown.arm_terminal_cleanup()
                if profile is not None:
                    profile.stop()
                    profile_deadline = monotonic() + PROFILE_CLOSE_WAIT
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
                if profile is not None:
                    profile.join(max(0, profile_deadline - monotonic()))
                worker_failed = worker.failure is not None or worker.outcome in (
                    TransportOutcome.AUTH_REJECTED, TransportOutcome.TLS_FAILED,
                )
                if code == 0 and worker_failed:
                    code = 3
    except (OSError, RuntimeError, ValueError):
        _diagnostic("could not establish workbench terminal lifecycle")
        return 2
    finally:
        if profile is not None:
            profile.stop()
    return 128 + shutdown.signum if shutdown.signum else code
