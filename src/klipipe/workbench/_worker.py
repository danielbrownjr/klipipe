"""Run one read-only observer on an event loop independent of terminal I/O."""

import asyncio
from threading import Event, Lock, Thread

from .transport import ObserverTransport, TransportOutcome


class ObserverWorker:
    """Own the observer thread and expose its terminal disposition to the shell."""

    def __init__(self, observer: ObserverTransport):
        self._observer = observer
        self._thread: Thread | None = None
        self._launch_lock = Lock()
        self._launched = False
        self._done = Event()
        self._failure: str | None = None
        self._outcome: TransportOutcome | None = None

    @property
    def done(self) -> bool:
        return self._done.is_set()

    @property
    def failure(self) -> str | None:
        return self._failure

    @property
    def outcome(self) -> TransportOutcome | None:
        return self._outcome

    def start(self) -> None:
        with self._launch_lock:
            if self._launched:
                raise RuntimeError("workbench observer worker already started")
            self._launched = True
            # The ordinary path always joins. A hung worker must not keep an
            # exceptional forced terminal shutdown alive.
            thread = Thread(target=self._run, name="workbench-observer", daemon=True)
            try:
                thread.start()
            except (OSError, RuntimeError):
                self._failure = "could not start the workbench observer worker"
                self._done.set()
            else:
                self._thread = thread

    def _run(self) -> None:
        try:
            run = self._observer.run()
            try:
                self._outcome = asyncio.run(run)
            finally:
                # If event-loop creation failed, the coroutine never ran.
                run.close()
        except (Exception, asyncio.CancelledError):
            self._failure = "workbench observer worker failed"
        finally:
            self._done.set()

    def request_catalog(self, *, refresh: bool = False) -> bool:
        return self._observer.request_catalog(refresh=refresh)

    def set_observation_text(self, enabled: bool) -> None:
        self._observer.set_observation_text(enabled)

    def stop(self) -> None:
        self._observer.stop()

    def join(self, timeout: float) -> bool:
        """Called after start returns. True means no worker thread remains."""
        thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()
