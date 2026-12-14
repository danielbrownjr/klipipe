"""Immutable values shared by the workbench provider and state store."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
import re
from types import MappingProxyType


MAX_ENTITIES = 32
MAX_SAMPLES = 240
MAX_OBJECT_ID = 96
_OBJECT_ID = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_. -]*")
_MAX_STATUS_OBJECTS = 8
_MAX_FIELDS = 16


def valid_object_id(name: str) -> bool:
    """Check the shared syntax for an exact, case-sensitive object identity."""
    return len(name) <= MAX_OBJECT_ID and _OBJECT_ID.fullmatch(name) is not None and not name.endswith(" ")


class FieldState(Enum):
    REPORTED = "reported"
    ABSENT = "absent"
    UNSUPPORTED = "unsupported"
    MALFORMED = "malformed"
    UNKNOWN = "unknown"
    STALE = "stale"
    DERIVED = "derived"


class EntityKind(Enum):
    HEATER = "heater"
    SENSOR = "sensor"
    EXTRUDER = "extruder"
    FAN = "fan"


class ConnectionState(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    AUTH_REJECTED = "auth_rejected"
    TLS_FAILED = "tls_failed"
    CONNECTED = "connected"
    LINK_UNHEALTHY = "link_unhealthy"


class KlippyState(Enum):
    UNKNOWN = "unknown"
    STARTUP = "startup"
    READY = "ready"
    ERROR = "error"
    SHUTDOWN = "shutdown"
    DISCONNECTED = "disconnected"


@dataclass(frozen=True, slots=True)
class Generation:
    connection: int = 0
    klippy: int = 0

    def __post_init__(self):
        if any(type(value) is not int or value < 0 for value in (self.connection, self.klippy)):
            raise ValueError("generation counters must be nonnegative integers")


Scalar = str | int | float | bool


@dataclass(frozen=True, slots=True)
class FieldValue:
    value: Scalar | tuple[Scalar, ...] | None
    state: FieldState
    source: str
    received_monotonic: float | None
    generation: Generation

    def __post_init__(self):
        available = self.state in (FieldState.REPORTED, FieldState.DERIVED, FieldState.STALE)
        if available != (self.value is not None) or (available and not self.source):
            raise ValueError("available field values require a value and source")
        if self.value is not None:
            values = self.value if type(self.value) is tuple else (self.value,)
            if any(type(value) not in (str, int, float, bool) for value in values):
                raise TypeError("field values must be immutable scalars")
            if any(type(value) in (int, float) and not -1e15 <= value <= 1e15 for value in values):
                raise ValueError("field values must be finite and representable")

    def age(self, now: float) -> float | None:
        """Time since this field was reported, independent of link freshness."""
        return None if self.received_monotonic is None else max(0.0, now - self.received_monotonic)


@dataclass(frozen=True, slots=True)
class EntitySpec:
    object_id: str
    kind: EntityKind
    label: str
    fields: tuple[str, ...]

    def __post_init__(self):
        names = tuple(self.fields)
        if len(names) > _MAX_FIELDS or len(set(names)) != len(names):
            raise ValueError("invalid entity field set")
        object.__setattr__(self, "fields", names)


@dataclass(frozen=True, slots=True)
class Capabilities:
    entities: tuple[EntitySpec, ...]
    status_objects: tuple[str, ...]
    limited: bool
    status_fields: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def __post_init__(self):
        entities = tuple(self.entities)
        if len(entities) > MAX_ENTITIES or len({item.object_id for item in entities}) != len(entities):
            raise ValueError("capabilities must contain at most 32 distinct entities")
        status = tuple(self.status_objects)
        status_fields = {name: tuple(fields) for name, fields in self.status_fields.items()}
        if (len(status) > _MAX_STATUS_OBJECTS or len(set(status)) != len(status)
                or status_fields.keys() - set(status)
                or any(len(fields) > _MAX_FIELDS or len(set(fields)) != len(fields)
                       for fields in status_fields.values())):
            raise ValueError("invalid status field set")
        object.__setattr__(self, "entities", entities)
        object.__setattr__(self, "status_objects", status)
        object.__setattr__(self, "status_fields", MappingProxyType(status_fields))


FieldGroups = Mapping[str, Mapping[str, FieldValue]]


def freeze_fields(groups: FieldGroups) -> FieldGroups:
    return MappingProxyType({name: MappingProxyType(dict(fields)) for name, fields in groups.items()})


@dataclass(frozen=True, slots=True)
class Update:
    generation: Generation
    baseline: bool
    received_monotonic: float
    eventtime: int | float | None
    entities: FieldGroups
    status: FieldGroups

    def __post_init__(self):
        object.__setattr__(self, "entities", freeze_fields(self.entities))
        object.__setattr__(self, "status", freeze_fields(self.status))
