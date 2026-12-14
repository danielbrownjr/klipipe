"""Bounded handoff between the foreground editor and local profile I/O."""

from threading import Condition, Thread

from ._profile_store import PreferenceError
from .ui.deck_layout import LayoutPreferences


PROFILE_LOAD_WAIT = 0.20
PROFILE_CLOSE_WAIT = 0.15
_SAVING = ("Saving Deck preferences", "")
_SAVED = ("Deck preferences saved", "")
_UNSAVED = "Deck changes unsaved"


class ProfileSession:
    """Own one daemon writer and at most one queued immutable preference."""

    def __init__(self, store):
        self.initial = LayoutPreferences()
        self._store = store
        self._condition = Condition()
        self._ready = False
        self._closing = False
        self._unavailable = "Profile unavailable"
        self._pending = None
        self._status = (self._unavailable, "")
        self._thread = None
        if store is None:
            return
        thread = Thread(target=self._run, name="phaseglass-profile", daemon=True)
        try:
            thread.start()
        except RuntimeError:
            return
        self._thread = thread
        with self._condition:
            if not self._condition.wait_for(lambda: self._ready, PROFILE_LOAD_WAIT):
                # Reject late startup loads. An editor must never save against
                # a profile it could not inspect before the first frame.
                self._closing = True
                self._unavailable = "Profile load timed out"
                self._status = (self._unavailable, "")

    @property
    def status(self):
        with self._condition:
            return self._status

    def submit(self, preferences):
        with self._condition:
            if self._unavailable:
                self._status = (_UNSAVED, self._unavailable)
            elif not self._closing:
                self._pending = preferences
                self._status = _SAVING
                self._condition.notify()

    def stop(self):
        with self._condition:
            self._closing = True
            self._condition.notify()

    def join(self, timeout):
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self):
        failure = ""
        try:
            stored, revision = self._store.load()
        except PreferenceError as error:
            failure = str(error)
        except Exception:
            failure = "Profile read failed"
        with self._condition:
            if self._closing:
                return
            self._ready = True
            self._unavailable = failure
            self._status = (failure, "")
            if not failure:
                self.initial = stored
            self._condition.notify()
        if failure:
            return

        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._pending is not None or self._closing)
                planned, self._pending = self._pending, None
            if planned is None:
                return
            try:
                revision = self._store.save(planned, revision)
                result = _SAVED
            except PreferenceError as error:
                result = (_UNSAVED, str(error))
            except Exception:
                result = (_UNSAVED, "Profile save failed")
            with self._condition:
                if self._pending is None:
                    self._status = result
