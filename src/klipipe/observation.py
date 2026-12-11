"""Best-effort, occurrence-aware observations from two independent feeds."""

import json
import math
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from typing import NamedTuple
from unicodedata import category

from .errors import ClientError


POLL_INTERVAL = 1
HISTORY_LIMIT = 128
_TIME_LIMIT = 64
_TEXT_LIMIT = 1024
_MASK_MARKER = "[redacted]"
_STORE = "moonraker.gcode_store"
_RESPONSE = "moonraker.notify_gcode_response"
_LOCAL = "klipipe"


class _Row(NamedTuple):
    kind: str
    server_time: int | Decimal
    message: str


def _timestamp(value: object) -> str:
    # Keep exact JSON numbers, with a bound on the rendered lexeme. Decimal's
    # general representation uses exponents without expanding huge powers.
    if type(value) is int and value.bit_length() <= 213:
        rendered = str(value)
    elif type(value) is Decimal and value.is_finite() and math.isfinite(value):
        rendered = str(value)
    else:
        raise ClientError("invalid Moonraker G-code store timestamp")
    if len(rendered) > _TIME_LIMIT:
        raise ClientError("invalid Moonraker G-code store timestamp")
    return rendered


def _rows(result: object) -> tuple[_Row, ...]:
    if not isinstance(result, dict):
        raise ClientError("invalid Moonraker G-code store result")
    values = result.get("gcode_store")
    if not isinstance(values, list) or len(values) > HISTORY_LIMIT:
        raise ClientError("invalid Moonraker G-code store result")
    rows = []
    for value in values:
        if not isinstance(value, dict):
            raise ClientError("invalid Moonraker G-code store row")
        kind, server_time, message = value.get("type"), value.get("time"), value.get("message")
        if kind not in ("command", "response") or not isinstance(message, str):
            raise ClientError("invalid Moonraker G-code store row")
        _timestamp(server_time)
        rows.append(_Row(kind, server_time, message))
    return tuple(rows)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


_ESCAPES = {"\n": r"\n", "\r": r"\r", "\t": r"\t", "\\": r"\\"}


def _visible(character: str) -> str:
    if character in _ESCAPES:
        return _ESCAPES[character]
    if category(character) in {"Cc", "Cf", "Cs", "Zl", "Zp"}:
        code = ord(character)
        return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"
    return character


def _excerpt(value: str, secret: str) -> tuple[str, bool, bool]:
    parts = []
    position = length = 0
    next_match = value.find(secret) if secret else -1
    redacted = next_match != -1
    while position < len(value):
        # Find matches in the original string, including across the excerpt
        # boundary. Replacing eagerly could expand a full WebSocket frame.
        matches = position == next_match
        piece = _MASK_MARKER if matches else _visible(value[position])
        if length + len(piece) > _TEXT_LIMIT:
            break
        parts.append(piece)
        length += len(piece)
        if matches:
            position += len(secret)
            next_match = value.find(secret, position)
        else:
            position += 1
    return "".join(parts), redacted, position < len(value)


class ObservationRecord(NamedTuple):
    kind: str
    observed_at: str
    source: str
    label: str
    text: str | None
    server_time: str | None
    continuity: str | None
    reason: str | None
    action: str | None


_Publish = Callable[[ObservationRecord], None]


class ObservationFeed:
    """Reconcile bounded history and publish independent live observations."""

    def __init__(self, *, show_text: bool):
        self._show_text = show_text
        self._previous: tuple[_Row, ...] | None = None
        self._started = False
        self._ended = False

    def set_show_text(self, enabled: bool) -> None:
        self._show_text = enabled

    def _emit(self, publish: _Publish, kind: str, stamp: str, source: str, label: str, *,
              text: str | None = None, server_time: int | Decimal | None = None,
              continuity: str | None = None, reason: str | None = None,
              action: str | None = None) -> None:
        publish(ObservationRecord(
            kind, stamp, source, label, text if self._show_text else None,
            _timestamp(server_time) if server_time is not None else None,
            continuity, reason, action,
        ))

    def _start(self, publish: _Publish, stamp: str) -> None:
        if not self._started:
            self._started = True
            self._emit(
                publish, "observation_start", stamp, _LOCAL,
                "Observing Moonraker (best effort)",
            )

    def _commands(self, publish: _Publish, rows: tuple[_Row, ...], stamp: str, continuity: str) -> None:
        label = "command  [history, first retained]" if continuity == "first_retained" else "command  [history]"
        for row in rows:
            if row.kind == "command":
                self._emit(
                    publish, "command_observed", stamp, _STORE, label,
                    text=row.message, server_time=row.server_time, continuity=continuity,
                )

    def _gap(self, publish: _Publish, stamp: str, reason: str, action: str, label: str) -> None:
        self._emit(publish, "observation_gap", stamp, _LOCAL, label,
                   reason=reason, action=action)

    def history(self, result: object, publish: _Publish) -> None:
        if self._ended:
            return
        current = _rows(result)
        previous, self._previous = self._previous, current
        stamp = _now()
        self._start(publish, stamp)
        if previous is None or current == previous:
            return
        if not previous:
            self._commands(publish, current, stamp, "first_retained")
            return

        overlap = 0
        for length in range(1, min(len(previous), len(current)) + 1):
            if previous[-length:] != current[:length]:
                continue
            if overlap:
                self._gap(publish, stamp, "history_ambiguous_overlap", "new_baseline",
                          "history gap: overlap ambiguous, baseline reset")
                return
            overlap = length
        if overlap:
            self._commands(publish, current[overlap:], stamp, "inferred")
        else:
            self._gap(publish, stamp, "history_no_overlap", "new_baseline",
                      "history gap: overlap missing, baseline reset")

    def response(self, text: str, publish: _Publish) -> None:
        if not self._ended:
            stamp = _now()
            self._start(publish, stamp)
            self._emit(publish, "response_observed", stamp, _RESPONSE, "response [live]", text=text)

    def terminate(self, publish: _Publish, *, transport_lost: bool = False) -> None:
        if self._ended:
            return
        self._ended = True
        self._previous = None
        if transport_lost:
            reason, label = "transport_lost", "transport gap: connection lost, session ended"
        else:
            reason, label = "session_failed", "observation gap: session failed"
        self._gap(publish, _now(), reason, "terminate", label)


class Observation:
    """Render classic observation output from the shared reconciler."""

    def __init__(self, write: Callable[[str], None], secret: str,
                 *, as_json: bool, show_text: bool):
        self._feed = ObservationFeed(show_text=show_text)
        self._write = write
        self._secret = secret
        self._as_json = as_json

    def history(self, result: object) -> None:
        self._feed.history(result, self._render)

    def response(self, text: str) -> None:
        self._feed.response(text, self._render)

    def terminate(self, *, transport_lost: bool = False) -> None:
        self._feed.terminate(self._render, transport_lost=transport_lost)

    def _render(self, record: ObservationRecord) -> None:
        event = {
            "schema_version": 1, "type": record.kind, "observed_at": record.observed_at,
            "source": record.source,
        }
        if record.kind == "observation_start":
            event.update(mode="best_effort", poll_interval_s=POLL_INTERVAL, history_limit=HISTORY_LIMIT)
        if record.continuity is not None:
            event["continuity"] = record.continuity
        if record.reason is not None:
            event.update(reason=record.reason, missing=None, action=record.action)
        human = f"{record.observed_at[11:19]}  {record.label}"
        if record.text is not None:
            excerpt, redacted, truncated = _excerpt(record.text, self._secret)
            event["text"] = excerpt
            human += f"  {excerpt}"
            if redacted:
                event["redacted"] = True
                human += " [redacted]"
            if truncated:
                event["text_truncated"] = True
                human += " [truncated]"
        if self._as_json:
            line = json.dumps(event, ensure_ascii=True, separators=(",", ":"))
            if record.server_time is not None:
                line = line[:-1] + f',"server_time":{record.server_time}}}'
            self._write(line)
        else:
            self._write(human)
