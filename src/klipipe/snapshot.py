"""Portable Afterimage snapshots and offline comparisons."""

import errno
import json
import math
import os
import re
import stat
import struct
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from .protocol import _unique_object


SCHEMA_VERSION = 1
PRESET = "modes"
FIELDS = (
    "absolute_coordinates",
    "absolute_extrude",
    "speed_factor",
    "extrude_factor",
)
MAX_SNAPSHOT_BYTES = 64 * 1024
_UTC_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z"
)


def _valid_value(field: str, value: object) -> bool:
    if field in ("absolute_coordinates", "absolute_extrude"):
        return type(value) is bool
    if type(value) not in (int, float, Decimal):
        return False
    try:
        portable = float(value)
    except (OverflowError, ValueError):
        return False
    return math.isfinite(portable) and (portable != 0 or value == 0)


def capture_modes(values: dict) -> dict:
    """Project the local schema from the allowlisted peer values."""
    fields = {}
    for field in FIELDS:
        value = values.get(field)
        if type(value) is not Decimal and _valid_value(field, value):
            fields[field] = {"available": True, "value": value}
        else:
            fields[field] = {"available": False}
    return {
        "schema_version": SCHEMA_VERSION,
        "preset": PRESET,
        "captured_at": datetime.now(timezone.utc).isoformat(
            timespec="microseconds",
        ).replace("+00:00", "Z"),
        "fields": fields,
    }


def _open_regular(path: str, flags: int) -> int:
    if not stat.S_ISREG(os.stat(path).st_mode):
        raise OSError(errno.EINVAL, "snapshot must be a regular file", path)
    # The descriptor check is authoritative if the path changed after stat.
    descriptor = os.open(path, flags | os.O_NONBLOCK | os.O_NOCTTY)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "snapshot must be a regular file", path)
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _reject_constant(_literal: str) -> None:
    raise ValueError("nonfinite JSON number")


def _validate_snapshot(document: object) -> None:
    if not isinstance(document, dict):
        raise ValueError("snapshot must be a JSON object")
    version = document.get("schema_version")
    if type(version) is not int:
        raise ValueError("invalid snapshot schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError("unsupported snapshot schema version")
    if document.keys() != {"schema_version", "preset", "captured_at", "fields"}:
        raise ValueError("invalid snapshot envelope")
    if document["preset"] != PRESET:
        raise ValueError("unsupported snapshot preset")

    timestamp = document["captured_at"]
    if not isinstance(timestamp, str) or not _UTC_TIMESTAMP.fullmatch(timestamp):
        raise ValueError("invalid snapshot UTC capture timestamp")
    try:
        datetime.fromisoformat(timestamp[:-1] + "+00:00")
    except ValueError:
        raise ValueError("invalid snapshot UTC capture timestamp") from None

    fields = document["fields"]
    if not isinstance(fields, dict) or fields.keys() != set(FIELDS):
        raise ValueError("snapshot must contain exactly the four modes fields")
    for field in FIELDS:
        entry = fields[field]
        if not isinstance(entry, dict) or type(entry.get("available")) is not bool:
            raise ValueError(f"invalid snapshot availability for {field}")
        if entry["available"]:
            if entry.keys() != {"available", "value"} or not _valid_value(field, entry["value"]):
                raise ValueError(f"invalid snapshot value for {field}")
        elif entry.keys() != {"available"}:
            raise ValueError(f"unavailable snapshot field {field} must omit its value")


def read_snapshot(path: str) -> dict:
    """Read one bounded snapshot, distinguishing validation from file I/O errors."""
    with open(path, "rb", opener=_open_regular) as source:
        data = source.read(MAX_SNAPSHOT_BYTES + 1)
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise ValueError("snapshot exceeds 64 KiB")
    try:
        document = json.loads(
            data.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_float=Decimal, parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError, InvalidOperation):
        raise ValueError("invalid snapshot JSON") from None
    _validate_snapshot(document)
    return document


def _exact_value(value):
    # Capture builders produce floats. Decoded files already retain exact decimals.
    return Decimal(str(value)) if type(value) is float else value


def _display_value(value) -> str:
    if type(value) is bool:
        return "true" if value else "false"
    text = str(value)
    return text if len(text) <= 64 else text[:30] + "..." + text[-30:]


def _consistent_with_rounding(start: int | float | Decimal, end: int | float | Decimal) -> bool:
    first, last = float(start), float(end)
    if (first < 0) != (last < 0) or min(abs(first), abs(last)) < sys.float_info.min:
        return False
    # For same-sign normals, the encoded integers count adjacent binary64 values
    # even where the spacing changes at an exponent boundary.
    first_bits = int.from_bytes(struct.pack(">d", first), "big")
    last_bits = int.from_bytes(struct.pack(">d", last), "big")
    return abs(first_bits - last_bits) <= 2


@dataclass(frozen=True, slots=True)
class Difference:
    """One field in the fixed modes projection, with exact compared values."""

    field: str
    before: bool | int | float | Decimal | None
    after: bool | int | float | Decimal | None
    status: str
    rounding: bool = False

    @property
    def before_text(self) -> str | None:
        return None if self.before is None else _display_value(self.before)

    @property
    def after_text(self) -> str | None:
        return None if self.after is None else _display_value(self.after)

    @property
    def difference_outside_display(self) -> bool:
        return self.status == "changed" and self.before_text == self.after_text

    @property
    def missing(self) -> str | None:
        if self.before is None:
            return "both" if self.after is None else "before"
        return "after" if self.after is None else None


@dataclass(frozen=True, slots=True)
class Comparison:
    """Ordered field evidence shared by Afterimage presentations."""

    before_time: str | None
    after_time: str | None
    rows: tuple[Difference, ...]
    changed: int
    equal: int
    unavailable: int

    @property
    def code(self) -> int:
        return 11 if self.unavailable else (10 if self.changed else 0)


def compare_details(before: dict, after: dict) -> Comparison:
    """Compare two validated or locally captured snapshots without formatting."""
    rows = []
    changed = equal = unavailable = 0
    for field in FIELDS:
        first = before["fields"][field]
        last = after["fields"][field]
        start = first["value"] if first["available"] else None
        end = last["value"] if last["available"] else None
        if start is None or end is None:
            unavailable += 1
            rows.append(Difference(field, start, end, "unavailable"))
        elif _exact_value(start) == _exact_value(end):
            equal += 1
            rows.append(Difference(field, start, end, "equal"))
        else:
            changed += 1
            rounding = field in ("speed_factor", "extrude_factor") and _consistent_with_rounding(
                start, end,
            )
            rows.append(Difference(field, start, end, "changed", rounding))
    return Comparison(
        before.get("captured_at"), after.get("captured_at"), tuple(rows),
        changed, equal, unavailable,
    )


def compare(before: dict, after: dict) -> tuple[str, int]:
    """Render the classic report from the structured comparison."""
    result = compare_details(before, after)
    lines = []
    for row in result.rows:
        name = f"gcode_move.{row.field}"
        if row.status == "unavailable":
            lines.append(f"{name}: unavailable in {row.missing}")
        elif row.status == "changed":
            start, end = row.before_text, row.after_text
            detail = " (difference outside display)" if start == end else ""
            lines.append(f"{name}: {start} -> {end}{detail}")
            if row.rounding:
                lines.append("  (consistent with floating-point rounding)")
    lines.append(
        f"{result.changed} changed, {result.equal} equal, {result.unavailable} unavailable"
    )
    return "\n".join(lines) + "\n", result.code
