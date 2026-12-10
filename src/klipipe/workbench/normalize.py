"""Validate projected generic telemetry and produce bounded display text."""

from ..terminal import escaped_excerpt
from ._model import FieldState, FieldValue, Generation


MISSING = object()
INVALID = object()
TEXT_LIMIT = 512
IDENTIFIER_LIMIT = 128
FILENAME_LIMIT = 256
# Input strings cannot exceed the current one-MiB transport frame. Keep a
# defensive code-point limit here as well for transport-free callers.
_MAX_TEXT_INPUT = 2**20

# Generous display-representability limits in upstream units, independent of
# any printer's configured hardware. Invalid measurements are never clamped.
_TEMPERATURE = (-273.15, 2_000)  # Celsius
_FRACTION = (0, 1)
_RPM = (0, 1_000_000)
_DURATION = (0, 10 * 366 * 24 * 60 * 60)  # seconds
_COORDINATE = (-100_000_000, 100_000_000)  # millimeters
_LAYER = (0, 10_000_000)
_MAX_AXES = 16

_RANGES = {
    "temperature": _TEMPERATURE, "target": _TEMPERATURE, "power": _FRACTION,
    "speed": _FRACTION, "rpm": _RPM, "progress": _FRACTION,
    "print_duration": _DURATION, "total_duration": _DURATION,
}
_LAYERS = ("info.current_layer", "info.total_layer")
_STATE_VALUES = {
    "print_stats": frozenset(("standby", "printing", "paused", "complete", "error", "cancelled")),
    "idle_timeout": frozenset(("Idle", "Ready", "Printing")),
    "webhooks": frozenset(("startup", "ready", "error", "shutdown", "disconnected")),
}
_TEXT_LIMITS = {
    "message": TEXT_LIMIT, "state_message": TEXT_LIMIT,
    "filename": FILENAME_LIMIT, "extruder": IDENTIFIER_LIMIT,
}


def safe_text(value: str, credential: str = "", *, limit: int = TEXT_LIMIT) -> str:
    """Mask credentials and escape controls within a rendered character budget."""
    if limit <= 0:
        return ""
    redaction = "***" if credential and credential in "[redacted]" else "[redacted]"
    masked = value.replace(credential, redaction) if credential else value
    rendered = escaped_excerpt(masked, limit=limit)
    if len(rendered) > limit:
        # The shared helper appends an ellipsis outside its content budget.
        # Reserve those columns and let it clip at a whole escape.
        rendered = escaped_excerpt(masked, limit=limit - 3) if limit >= 3 else "." * limit
    # A short credential can coincide with escape or ellipsis output.
    if credential and credential in rendered:
        return redaction[:limit]
    return rendered


def _number(raw, bounds, *, integer=False):
    valid_type = type(raw) is int or (not integer and type(raw) is float)
    # Closed, finite bounds also reject NaN and infinities without casting
    # unchecked integers to float (which could itself raise OverflowError).
    return raw if valid_type and bounds[0] <= raw <= bounds[1] else INVALID


def _projected_value(object_id, name, raw, credential):
    if name in _RANGES:
        return _number(raw, _RANGES[name])
    if name in _LAYERS:
        return _number(raw, _LAYER, integer=True)
    if name == "position":
        if type(raw) not in (list, tuple) or not 4 <= len(raw) <= _MAX_AXES:
            return INVALID
        values = tuple(_number(item, _COORDINATE) for item in raw)
        return INVALID if any(item is INVALID for item in values) else values
    if name == "is_active":
        return raw if type(raw) is bool else INVALID
    if name == "homed_axes":
        if (type(raw) is not str or len(raw) > 3 or len(set(raw)) != len(raw)
                or any(axis not in "xyz" for axis in raw)):
            return INVALID
        return safe_text(raw, credential, limit=IDENTIFIER_LIMIT)
    if name == "state":
        choices = _STATE_VALUES.get(object_id, ())
        if type(raw) is not str or len(raw) > 32 or raw not in choices:
            return INVALID
        return safe_text(raw, credential, limit=32)
    if name in _TEXT_LIMITS:
        if type(raw) is not str or len(raw) > _MAX_TEXT_INPUT:
            return INVALID
        return safe_text(raw, credential, limit=_TEXT_LIMITS[name])
    return INVALID


def normalize_field(
    object_id: str,
    name: str,
    raw: object,
    *,
    generation: Generation,
    received_monotonic: float,
    credential: str = "",
) -> FieldValue:
    """Normalize one allowed leaf, including separately projected layer values."""
    source = safe_text(f"{object_id}.{name}", credential, limit=TEXT_LIMIT)
    nullable = name in _LAYERS or name == "rpm" or (object_id, name) == ("display_status", "message")
    if raw is MISSING or (raw is None and nullable):
        value, state = None, FieldState.ABSENT
    else:
        value = _projected_value(object_id, name, raw, credential)
        if value is INVALID:
            value, state = None, FieldState.MALFORMED
        else:
            state = FieldState.REPORTED
    return FieldValue(value, state, source, received_monotonic, generation)
