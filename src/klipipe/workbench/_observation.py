"""Publish the observer socket's two independent observation feeds."""

from functools import partial

from ..observation import ObservationFeed, ObservationRecord
from ._model import ConnectionState, Generation
from .state import StateStore


class WorkbenchObservation:
    """A socket-local history window and a generation-checked event sink."""

    def __init__(self, store: StateStore, credential: str, *, show_text: bool = False):
        self._store = store
        self._credential = credential
        self._show_text = show_text
        self._generation: Generation | None = None
        self._feed: ObservationFeed | None = None
        self._ended = False

    def set_show_text(self, enabled: bool) -> None:
        self._show_text = enabled
        if self._feed is not None:
            self._feed.set_show_text(enabled)

    def _at(self, generation: Generation) -> ObservationFeed | None:
        view = self._store.snapshot()
        if (self._ended or view.generation != generation
                or view.connection not in (ConnectionState.CONNECTED, ConnectionState.LINK_UNHEALTHY)):
            return None
        old = self._generation
        if old is not None and generation.connection != old.connection:
            return None
        if old != generation:
            self._generation = generation
            self._feed = ObservationFeed(show_text=self._show_text)
        return self._feed

    def _publish(self, generation: Generation, received_monotonic: float,
                 record: ObservationRecord) -> None:
        self._store.record_observation(
            generation, record, received_monotonic, credential=self._credential,
        )

    def live(self, generation: Generation, text: str, received_monotonic: float) -> None:
        feed = self._at(generation)
        if feed is not None:
            feed.response(text, partial(self._publish, generation, received_monotonic))

    def history(self, generation: Generation, result: object, received_monotonic: float) -> None:
        feed = self._at(generation)
        if feed is not None:
            feed.history(result, partial(self._publish, generation, received_monotonic))

    def terminate(self, generation: Generation, received_monotonic: float, *,
                  transport_lost: bool = False) -> None:
        feed = self._at(generation)
        if feed is not None:
            feed.terminate(partial(self._publish, generation, received_monotonic),
                           transport_lost=transport_lost)
            self._ended = True
            self._feed = None
