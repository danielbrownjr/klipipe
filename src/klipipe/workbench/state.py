"""Generation-scoped publication of immutable workbench snapshots."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from threading import Lock
from time import monotonic
from types import MappingProxyType

from ..observation import ObservationRecord
from ._catalog import CatalogView
from ._model import (
    MAX_SAMPLES, Capabilities, ConnectionState, EntityKind, EntitySpec, FieldGroups,
    FieldState, FieldValue, Generation, KlippyState, Update, freeze_fields,
)
from .events import Event, EventKind, EventRing, event_kind, normalize_event, normalize_observation
from .normalize import safe_text


_CURRENT = (FieldState.REPORTED, FieldState.DERIVED)
_LINK_ACTIVE = (ConnectionState.CONNECTED, ConnectionState.LINK_UNHEALTHY)
_LINK_ENDED = (ConnectionState.DISCONNECTED, ConnectionState.AUTH_REJECTED, ConnectionState.TLS_FAILED)
_VERSION_LIMIT = 128
_MAX_VERSION_INPUT = 2**20


def _unknown(source: str, generation: Generation) -> FieldValue:
    return FieldValue(None, FieldState.UNKNOWN, source, None, generation)


def _stale(value: FieldValue) -> FieldValue:
    return replace(value, state=FieldState.STALE) if value.state in _CURRENT else value


def _end_field(value: FieldValue, generation: Generation) -> FieldValue:
    if value.state in (*_CURRENT, FieldState.STALE):
        return _stale(value)
    return _unknown(value.source, generation)


@dataclass(frozen=True, slots=True)
class ThermalSample:
    generation: Generation
    received_monotonic: float
    temperature: int | float | None
    target: int | float | None


@dataclass(frozen=True, slots=True)
class Entity:
    object_id: str
    kind: EntityKind
    label: str
    fields: Mapping[str, FieldValue]
    relations: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))
        object.__setattr__(self, "relations", MappingProxyType(dict(self.relations)))


@dataclass(frozen=True, slots=True)
class Snapshot:
    generation: Generation = Generation()
    connection: ConnectionState = ConnectionState.DISCONNECTED
    klippy: KlippyState = KlippyState.UNKNOWN
    capabilities: Capabilities | None = None
    entities: tuple[Entity, ...] = ()
    status: FieldGroups = field(default_factory=dict)
    histories: Mapping[str, tuple[ThermalSample, ...]] = field(default_factory=dict)
    events: tuple[Event, ...] = ()
    unknown_events: int = 0
    last_message_monotonic: float | None = None
    software_version: FieldValue | None = None
    baseline_received: bool = False
    retry_attempt: int = 0
    retry_at_monotonic: float | None = None
    catalog: CatalogView = CatalogView()

    def __post_init__(self):
        object.__setattr__(self, "entities", tuple(self.entities))
        object.__setattr__(self, "status", freeze_fields(self.status))
        object.__setattr__(self, "histories", MappingProxyType({
            key: tuple(history) for key, history in self.histories.items()
        }))
        object.__setattr__(self, "events", tuple(self.events))

    def field(self, object_id: str, name: str) -> FieldValue:
        """Get a field or distinguish undiscovered support from no report."""
        for entity in self.entities:
            if entity.object_id == object_id and name in entity.fields:
                return entity.fields[name]
        if object_id in self.status and name in self.status[object_id]:
            return self.status[object_id][name]
        result = FieldState.UNSUPPORTED if self.capabilities is not None else FieldState.UNKNOWN
        # Unknown request names are local lookup inputs and are not published.
        return FieldValue(None, result, "", None, self.generation)

    def connection_age(self, now: float) -> float | None:
        last = self.last_message_monotonic
        return None if last is None else max(0.0, now - last)


def _fields(object_id, names, reported, generation):
    return {name: reported[name] if name in reported else _unknown(f"{object_id}.{name}", generation)
            for name in names}


def _entity(spec: EntitySpec, reported, generation):
    return Entity(spec.object_id, spec.kind, spec.label,
                  _fields(spec.object_id, spec.fields, reported, generation))


def _sample(generation, received_at, entity):
    def measurement(name):
        value = entity.fields.get(name)
        if (value is not None and value.state in _CURRENT and value.generation == generation
                and type(value.value) in (int, float)):
            return value.value
        return None

    return ThermalSample(generation, received_at, measurement("temperature"), measurement("target"))


def _number_stamp(value):
    # Local clock inputs and server ordering tokens have independent origins.
    return type(value) in (float, int) and -1e12 <= value <= 1e12


class StateStore:
    """Publish the latest normalized snapshot under a short local lock."""

    def __init__(self, *, clock: Callable[[], float] = monotonic):
        self._clock = clock
        self._lock = Lock()
        self._events = EventRing()
        self._data = self._view = Snapshot()
        self._eventtime: float | None = None
        self._last_update: float | None = None
        self._last_version: str | None = None

    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._view

    def _publish(self, **changes):
        data = replace(self._data, events=self._events.snapshot(), unknown_events=self._events.unknown_count,
                       **changes)
        self._data = self._view = data
        if data.connection is ConnectionState.LINK_UNHEALTHY:
            # Retain reported values for recovery within this same connection.
            self._view = replace(
                data,
                entities=tuple(replace(e, fields={k: _stale(v) for k, v in e.fields.items()})
                               for e in data.entities),
                status={name: {k: _stale(v) for k, v in fields.items()}
                        for name, fields in data.status.items()},
                software_version=_stale(data.software_version) if data.software_version else None,
            )

    def _end_values(self, generation):
        self._eventtime = None
        self._last_update = None
        data = self._data
        return dict(
            generation=generation, capabilities=None, baseline_received=False, catalog=CatalogView(),
            entities=tuple(replace(e, fields={k: _end_field(v, generation) for k, v in e.fields.items()})
                           for e in data.entities),
            status={name: {k: _end_field(v, generation) for k, v in fields.items()}
                    for name, fields in data.status.items()},
            software_version=_end_field(data.software_version, generation) if data.software_version else None,
        )

    def begin_connection(self) -> Generation:
        with self._lock:
            old = self._data.generation
            generation = Generation(old.connection + 1, old.klippy)
            self._events.append(EventKind.CONNECTION, generation, self._clock(), "Connecting")
            self._publish(connection=ConnectionState.CONNECTING, klippy=KlippyState.UNKNOWN,
                          last_message_monotonic=None, retry_at_monotonic=None,
                          **self._end_values(generation))
            return generation

    def set_connection(self, generation: Generation, state: ConnectionState) -> bool:
        with self._lock:
            data = self._data
            if (generation != data.generation or data.connection in _LINK_ENDED
                    or (state is ConnectionState.LINK_UNHEALTHY
                        and data.connection is ConnectionState.CONNECTING)):
                return False
            if state is data.connection:
                return True
            if state is ConnectionState.CONNECTING:
                return False
            now = self._clock()
            self._events.append(EventKind.CONNECTION, generation, now, f"Link {state.value}")
            if state in _LINK_ENDED:
                self._publish(connection=state, klippy=KlippyState.UNKNOWN, **self._end_values(generation))
            else:
                self._publish(connection=state)
            return True

    def set_retry(self, generation: Generation, attempt: int, deadline: float | None) -> bool:
        with self._lock:
            if (generation != self._data.generation or type(attempt) is not int
                    or not 0 <= attempt <= (1 << 31) - 1
                    or (deadline is not None and not _number_stamp(deadline))):
                return False
            self._publish(retry_attempt=attempt, retry_at_monotonic=deadline)
            return True

    def set_catalog(self, generation: Generation, catalog: CatalogView) -> bool:
        with self._lock:
            data = self._data
            if generation != data.generation or data.connection not in _LINK_ACTIVE:
                return False
            self._publish(catalog=catalog)
            return True

    def discard_observation_text(self) -> None:
        with self._lock:
            if self._events.discard_excerpts():
                self._publish()

    def set_klippy(self, generation: Generation, state: KlippyState) -> Generation | None:
        """Mark a lifecycle boundary before rediscovery and a replacement baseline."""
        with self._lock:
            data = self._data
            if generation != data.generation or data.connection not in _LINK_ACTIVE:
                return None
            if state is data.klippy:
                return generation
            new = Generation(generation.connection, generation.klippy + 1)
            self._events.append(EventKind.LIFECYCLE, new, self._clock(), f"Klippy {state.value}")
            self._publish(klippy=state, **self._end_values(new))
            return new

    def set_capabilities(self, generation: Generation, capabilities: Capabilities) -> bool:
        with self._lock:
            data = self._data
            if generation != data.generation or data.connection not in _LINK_ACTIVE:
                return False
            # Installing a projection always requires its own baseline.
            def pending(fields):
                return {key: _end_field(value, generation) for key, value in fields.items()}

            prior = {e.object_id: pending(e.fields) for e in data.entities}
            self._publish(
                capabilities=capabilities, baseline_received=False,
                histories={e.object_id: data.histories[e.object_id] for e in capabilities.entities
                           if e.object_id in data.histories},
                entities=tuple(_entity(spec, prior.get(spec.object_id, {}), generation)
                               for spec in capabilities.entities),
                status={name: _fields(name, capabilities.status_fields.get(name, ()),
                                      pending(data.status.get(name, {})), generation)
                        for name in capabilities.status_objects},
            )
            return True

    def apply(self, update: Update) -> bool:
        """Publish a baseline or merge a typed delta in the current generation."""
        with self._lock:
            data, now = self._data, update.received_monotonic
            if (update.generation != data.generation or data.connection not in _LINK_ACTIVE
                    or data.capabilities is None or not (update.baseline or data.baseline_received)
                    or not _number_stamp(now) or (self._last_update is not None and now < self._last_update)):
                return False
            if update.eventtime is not None and (
                not _number_stamp(update.eventtime) or update.eventtime < 0
                or (self._eventtime is not None and update.eventtime < self._eventtime)
            ):
                return False
            self._merge(update)
            return True

    def _merge(self, update):
        data, gen = self._data, update.generation
        entities, histories = [], dict(data.histories)
        for spec, old in zip(data.capabilities.entities, data.entities):
            changes = update.entities.get(spec.object_id, {})
            current = old
            if changes or update.baseline:
                current = replace(old, fields=self._merge_fields(old.fields, changes, update))
            entities.append(current)
            if (spec.kind is not EntityKind.FAN
                    and (update.baseline or "temperature" in changes or "target" in changes)):
                history = histories.get(spec.object_id, ())
                histories[spec.object_id] = (*history[-(MAX_SAMPLES - 1):],
                                             _sample(gen, update.received_monotonic, current))
        status = {name: self._merge_fields(fields, update.status.get(name, {}), update)
                  for name, fields in data.status.items()}
        if update.eventtime is not None:
            self._eventtime = update.eventtime
        self._last_update = update.received_monotonic
        self._publish(
            entities=tuple(entities), status=status, histories=histories, baseline_received=True,
            last_message_monotonic=self._latest_message(update.received_monotonic),
        )

    @staticmethod
    def _merge_fields(old, changes, update):
        if update.baseline:
            values = {name: _unknown(value.source, update.generation) for name, value in old.items()}
        else:
            values = dict(old)
        for name in old.keys() & changes.keys():
            value = changes[name]
            if value.generation == update.generation:
                values[name] = value
        return values

    def _latest_message(self, received_monotonic):
        previous = self._data.last_message_monotonic
        return received_monotonic if previous is None else max(previous, received_monotonic)

    def note_message(self, generation: Generation, *, received_monotonic=None) -> bool:
        """Record connection activity, including frames with no field changes."""
        now = self._clock() if received_monotonic is None else received_monotonic
        with self._lock:
            data = self._data
            if generation != data.generation or data.connection not in _LINK_ACTIVE or not _number_stamp(now):
                return False
            self._publish(last_message_monotonic=self._latest_message(now))
            return True

    def record_event(self, generation: Generation, kind, text, *, credential="") -> bool:
        event = normalize_event(kind, generation, self._clock(), text, credential=credential)
        return self._publish_event(generation, event, unknown=event is None and event_kind(kind) is None)

    def record_observation(self, generation: Generation, record: ObservationRecord,
                           received_monotonic: float, *, credential: str = "") -> bool:
        event = normalize_observation(record, generation, received_monotonic, credential=credential)
        return self._publish_event(generation, event)

    def _publish_event(self, generation: Generation, event: Event | None,
                       *, unknown: bool = False) -> bool:
        with self._lock:
            if generation != self._data.generation or self._data.connection not in _LINK_ACTIVE:
                return False
            if event is not None:
                self._events.push(event)
            elif unknown:
                self._events.note_unknown()
            else:
                return False
            self._publish()
            return event is not None

    def record_identity(self, generation: Generation, software_version, *, credential="") -> bool:
        version = None
        if type(software_version) is str and len(software_version) <= _MAX_VERSION_INPUT:
            version = safe_text(software_version, credential, limit=_VERSION_LIMIT)
        now = self._clock()
        with self._lock:
            if generation != self._data.generation or self._data.connection not in _LINK_ACTIVE:
                return False
            if version and self._last_version is not None and version != self._last_version:
                self._events.append(EventKind.IDENTITY_CHANGE, generation, now, "Printer software version changed")
            if version:
                self._last_version = version
            value = FieldValue(version or None, FieldState.REPORTED if version else FieldState.MALFORMED,
                               "printer.info.software_version", now, generation)
            self._publish(software_version=value)
            return True
