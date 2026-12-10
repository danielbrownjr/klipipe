"""Bounded workbench events. The owning StateStore serializes access."""

from collections import deque
from dataclasses import dataclass
from enum import Enum
from math import isfinite

from ._model import Generation
from .normalize import safe_text


MAX_EVENTS = 256
MAX_EVENT_TEXT = 512
MAX_UNKNOWN_EVENTS = (1 << 31) - 1
# Defensive input limit in code points for transport-free synthetic callers.
_MAX_EVENT_INPUT = 2**20


class EventKind(str, Enum):
    """Internal registry of decoded kinds accepted by the timeline."""

    CONSOLE = "console"
    HISTORY = "history"
    LIFECYCLE = "lifecycle"
    CONNECTION = "connection"
    IDENTITY_CHANGE = "identity_change"


_KINDS = {kind.value: kind for kind in EventKind}
_MAX_KIND_LENGTH = max(map(len, _KINDS))


@dataclass(frozen=True, slots=True)
class Event:
    kind: EventKind
    generation: Generation
    received_monotonic: float
    text: str


def event_kind(kind: object) -> EventKind | None:
    """Accept only known decoded kinds, never retain the supplied name."""
    if isinstance(kind, str) and len(kind) <= _MAX_KIND_LENGTH:
        return _KINDS.get(kind)
    return None


def normalize_event(
    kind: EventKind | str, generation: Generation, received_monotonic: float,
    text: str, *, credential: str = "",
) -> Event | None:
    """Normalize peer event data before sharing it with the StateStore."""
    decoded = event_kind(kind)
    if (decoded is None or type(generation) is not Generation or type(text) is not str
            or len(text) > _MAX_EVENT_INPUT or type(received_monotonic) not in (int, float)):
        return None
    try:
        if not isfinite(received_monotonic):
            return None
    except OverflowError:
        return None
    return Event(
        decoded, generation, float(received_monotonic),
        safe_text(text, credential, limit=MAX_EVENT_TEXT),
    )


class EventRing:
    """Retain only normalized generic events and a saturating unknown count."""

    def __init__(self) -> None:
        self._events: deque[Event] = deque(maxlen=MAX_EVENTS)
        self._unknown_count = 0

    @property
    def unknown_count(self) -> int:
        return self._unknown_count

    def note_unknown(self) -> None:
        """Count one unsupported event or method without retaining its identity."""
        if self._unknown_count < MAX_UNKNOWN_EVENTS:
            self._unknown_count += 1

    def append(
        self, kind: EventKind | str, generation: Generation, received_monotonic: float,
        text: str, *, credential: str = "",
    ) -> Event | None:
        event = normalize_event(kind, generation, received_monotonic, text, credential=credential)
        if event is not None:
            self.push(event)
        elif event_kind(kind) is None:
            self.note_unknown()
        return event

    def push(self, event: Event) -> None:
        """Publish an event already validated by normalize_event."""
        self._events.append(event)

    def snapshot(self) -> tuple[Event, ...]:
        """Read the retained events in admission order."""
        return tuple(self._events)
