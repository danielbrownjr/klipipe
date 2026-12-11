"""A signal wakeup pipe and a watchdog for terminal shutdown."""

import os
from selectors import DefaultSelector, EVENT_READ
import signal
from threading import Thread
from time import monotonic


SHUTDOWN_GRACE = 1.0


class Shutdown:
    """Wake even when the main thread is inside a blocking terminal write."""

    def __init__(self, restore):
        self._restore = restore
        self._signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)
        self._signum = None
        self._terminal_deadline = None
        self._terminal_released = False
        self._complete = False
        self.suspend_requested = False

    @property
    def signum(self):
        return self._signum

    def _handler(self, signum, _frame):
        # CPython's wakeup FD records the signal independently of this
        # handler. No I/O or locks in the Python handler itself.
        if signum == signal.SIGTSTP:
            self.suspend_requested = True

    def __enter__(self):
        self._reader, self._writer = os.pipe()
        self._previous_fd = None
        self._previous = {}
        try:
            os.set_blocking(self._writer, False)
            self._previous_fd = signal.set_wakeup_fd(self._writer, warn_on_full_buffer=False)
            for signum in (*self._signals, signal.SIGTSTP):
                self._previous[signum] = signal.signal(signum, self._handler)
            self._watcher = Thread(target=self._watch, name="phaseglass-shutdown", daemon=True)
            self._watcher.start()
        except BaseException:
            self._release()
            raise
        return self

    def _notify(self):
        try:
            os.write(self._writer, b"\0")
        except BlockingIOError:
            # A full pipe is already readable. Shared state is authoritative
            # for these local requests, which need only wake the watchdog.
            pass

    def arm_terminal_cleanup(self):
        # Ordinary cleanup can still stall on terminal output.
        self._terminal_deadline = monotonic() + SHUTDOWN_GRACE
        self._notify()

    def finish_terminal_cleanup(self):
        self._terminal_released = True
        self._terminal_deadline = None
        self._notify()

    def __exit__(self, *_exc):
        self._complete = True
        self._notify()
        self._watcher.join()
        self._release()

    def _release(self):
        for signum, handler in self._previous.items():
            signal.signal(signum, handler)
        if self._previous_fd is not None:
            signal.set_wakeup_fd(self._previous_fd)
        os.close(self._writer)
        os.close(self._reader)

    def _watch(self):
        with DefaultSelector() as selector:
            selector.register(self._reader, EVENT_READ)
            self._wait(selector)

    def _wait(self, selector):
        signal_deadline = None
        deadline = None
        while True:
            remaining = None if deadline is None else max(0.0, deadline - monotonic())
            ready = selector.select(remaining)
            if ready:
                for value in os.read(self._reader, 256):
                    if value in self._signals and self._signum is None:
                        self._signum = value
                        signal_deadline = monotonic() + SHUTDOWN_GRACE
            if self._complete:
                return
            deadline = signal_deadline
            terminal_deadline = None if self._terminal_released else self._terminal_deadline
            if terminal_deadline is not None:
                deadline = terminal_deadline if deadline is None else min(deadline, terminal_deadline)
            if deadline is not None and monotonic() >= deadline:
                # No curses, output or worker call is permitted in this path.
                try:
                    if not self._terminal_released:
                        self._restore()
                finally:
                    os._exit(128 + self._signum if self._signum else 3)
