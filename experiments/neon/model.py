"""Seeded, bounded Neon data sources. No network or device adapters."""

from collections import deque
from dataclasses import dataclass
import math
import random


SAMPLE_LIMIT = 240
EVENT_LIMIT = 256
MAX_TEXT = 512
MAX_COMMAND_BYTES = 4096
SCENARIOS = ("ready", "idle", "stale", "disconnected", "burst", "tour", "warmup", "missing")
CATALOG = (
    ("GET_POSITION", None), ("QUERY_ENDSTOPS", None), ("STATUS", None),
    ("RESPOND", None), ("SNAPSHOT_NOTE", "macro"), ("SETUP_INSPECT", "macro"),
    ("SHOW_TOOL", "macro"), ("SHOW_TOOL_OFFSET", "macro"), ("QUERY_PROBE", None),
)


def safe_text(text, secret="", limit=MAX_TEXT):
    """Return display-only text, masking exact credentials before clipping."""
    if secret:
        text = text.replace(secret, "[redacted]")
    parts, size = [], 0
    for char in text:
        part = char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
        if size + len(part) > limit:
            return "".join(parts) + "..."
        parts.append(part)
        size += len(part)
    return "".join(parts)


@dataclass(frozen=True)
class Sensor:
    label: str
    current: float | None
    target: float | None
    quality: str


@dataclass(frozen=True)
class Event:
    tick: int
    source: str
    kind: str
    text: str = ""


@dataclass(frozen=True)
class Frame:
    tick: int
    state: str
    connection: str
    job: str | None
    progress: float | None
    elapsed: int | None
    eta: int | None
    latency: float | None
    cpu: float | None
    memory: float | None
    mcu: float | None
    fan: float | None
    age: float | None


class Demo:
    def __init__(self, seed=42, scenario="ready"):
        if scenario not in SCENARIOS:
            raise ValueError("unknown demo scenario")
        self.random = random.Random(seed)
        self.scenario = scenario
        self.tick = -1
        self.samples = {k: deque(maxlen=SAMPLE_LIMIT) for k in ("hotend", "bed", "chamber")}
        self.events = deque(maxlen=EVENT_LIMIT)
        self.rejected = 0
        self._last_connection = None
        for _ in range(72 if scenario in ("ready", "stale", "missing", "burst") else 1):
            self.advance()

    def advance(self):
        self.tick += 1
        tick = self.tick
        phase = self.scenario
        if phase == "tour":
            phase = ("disconnected", "connecting", "idle", "warmup", "ready", "missing", "stale",
                     "burst", "disconnected", "connecting", "ready")[(tick // 36) % 11]
        if phase == "stale" and tick < 56:
            phase = "ready"
        if phase == "missing" and tick < 30:
            phase = "ready"
        down = phase in ("disconnected", "connecting")
        printing = phase in ("ready", "stale", "missing", "burst")
        quality = "stale" if phase == "stale" else "measured"
        connection = "OFFLINE" if phase == "disconnected" else ("CONNECTING" if down else "LINK UP")
        state = ("UNAVAILABLE" if down else "WARMING" if phase == "warmup"
                 else "PRINTING" if printing else "READY")
        oscillation = math.sin(tick / 3) + .42 * math.sin(tick / 11)
        target = (215.0, 60.0, None) if printing or phase == "warmup" else (0.0, 0.0, None)
        room = (22.4, 22.9, 23.6)
        hot = (214.1 + 1.9 * oscillation, 59.7 + .55 * oscillation, 37.3 + .9 * math.sin(tick / 9))
        warm = min(1.0, (tick % 54) / 54)
        if phase == "warmup":
            hot = tuple(a + (b - a) * warm for a, b in zip(room, hot))
        elif not printing:
            hot = room
        self.channels = {}
        for index, (key, label) in enumerate((("hotend", "Hotend T0"), ("bed", "Build plate"),
                                               ("chamber", "Chamber"))):
            unavailable = down or (key == "chamber" and phase in ("missing", "idle"))
            current = None if unavailable else round(hot[index] + self.random.uniform(-.7, .7), 1)
            if quality == "stale" and not unavailable:
                current = next((point for point in reversed(self.samples[key]) if point is not None), current)
            self.channels[key] = Sensor(label, current, None if unavailable else target[index],
                                        "unavailable" if unavailable else quality)
            self.samples[key].append(None if quality == "stale" else current)

        progress = min(99.0, 34.0 + tick * .112) if printing else None
        self.frame = Frame(tick, state, connection, "calibration-crown.gcode" if printing else None,
                           progress, 1140 + tick if printing else None,
                           max(0, 2090 - tick) if printing else None,
                           None if down else 2.8 + abs(oscillation),
                           None if down else 18.0 + 8.4 * oscillation,
                           None if down else 39.7 + (tick % 17) / 20,
                           None if down else 11.7 + oscillation,
                           None if down else (71.0 if printing else 19.0),
                           None if down else 14.7 if phase == "stale" else .2)
        if connection != self._last_connection:
            kind = ("session_failed" if down and self._last_connection == "LINK UP"
                    else "connection_boundary")
            self.events.append(Event(tick, "session", kind, connection))
            self._last_connection = connection
        if not down and tick % 8 == 0:
            self.events.append(Event(tick, "response", "live", "// synthetic firmware response"))
        if not down and tick % 13 == 0:
            self.events.append(Event(tick, "history", "first_retained" if tick == 0 else "inferred",
                                     "QUERY_ENDSTOPS"))
        if not down and tick % 39 == 0:
            self.events.append(Event(tick, "session", "history_gap", "window overlap unavailable"))
        if phase == "burst" and tick % 13 == 0:
            self.events.extend(Event(tick, "response", "live", f"// synthetic burst {n:02d}") for n in range(24))
        if self.scenario == "tour" and tick % 77 == 0:
            self.ingest_event(None)
            self.ingest_event({"source": "response", "kind": "live", "text": "x" * 4097})
        return self.frame

    def ingest_event(self, event):
        if not isinstance(event, dict):
            self.rejected += 1
            return False
        source, kind, text = (event.get(field) for field in ("source", "kind", "text"))
        allowed = {
            "response": ("live",), "history": ("first_retained", "inferred"),
            "session": ("history_gap", "session_failed", "connection_boundary"),
            "mock": ("response",),
        }
        if (not isinstance(source, str) or source not in allowed or kind not in allowed[source]
                or not isinstance(text, str) or len(text) > 4096):
            self.rejected += 1
            return False
        self.events.append(Event(self.tick, source, kind, safe_text(text)))
        return True


class MockEndpoint:
    """A local sink with exact UTF-8 bytes and a bounded, in-memory ledger."""

    def __init__(self):
        self.count = 0
        self.requests = deque(maxlen=100)

    def submit(self, text):
        if (not isinstance(text, str) or len(text) > MAX_COMMAND_BYTES or not text.strip()
                or "\n" in text or "\r" in text or any(not char.isprintable() for char in text)):
            return None
        encoded = text.encode("utf-8")
        if len(encoded) > MAX_COMMAND_BYTES:
            return None
        self.count += 1
        self.requests.append(encoded)
        return f"SIMULATED reply · local mock received request {self.count}"
