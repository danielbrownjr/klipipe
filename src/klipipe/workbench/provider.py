"""Read-only projections and normalization for generic Klipper status objects."""

from collections.abc import Iterable, Mapping
import re

from ._model import (
    Capabilities, EntityKind, EntitySpec, FieldState, FieldValue, Generation, MAX_ENTITIES, Update,
)
from .normalize import INVALID, MISSING, normalize_field, safe_text


MAX_OBJECT_ID = 96
_MAX_ORDER_TIME = 10**12  # seconds, conservative representability bound
_OBJECT_ID = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_. -]*")
_EXTRUDER = re.compile(r"extruder[0-9]*")
_FAN_PREFIXES = ("heater_fan ", "controller_fan ", "fan_generic ")
_SENSOR_PREFIXES = ("temperature_sensor ", "temperature_host ", "temperature_combined ",
                    "temperature_fan ", "temperature_probe ", "bme280 ", "htu21d ",
                    "sht3x ", "lm75 ")
_THERMAL_FIELDS = ("temperature", "target", "power")
_ENTITY_FIELDS = {
    EntityKind.EXTRUDER: _THERMAL_FIELDS,
    EntityKind.HEATER: _THERMAL_FIELDS,
    EntityKind.SENSOR: ("temperature",),
    EntityKind.FAN: ("speed", "rpm"),
}
_STATUS_FIELDS = {
    "print_stats": ("state", "filename", "print_duration", "total_duration", "message",
                    "info.current_layer", "info.total_layer"),
    "virtual_sdcard": ("progress", "is_active"),
    "display_status": ("progress", "message"),
    "toolhead": ("homed_axes", "position", "extruder"),
    "webhooks": ("state", "state_message"),
    "idle_timeout": ("state",),
}


def _listed(metadata: Mapping[str, object] | None, field: str, prefix: str) -> set[str]:
    if isinstance(metadata, Mapping):
        heaters = metadata.get("heaters")
        if isinstance(heaters, Mapping):
            names = heaters.get(field)
            if isinstance(names, (list, tuple)):
                return {name for name in names if type(name) is str and len(name) <= MAX_OBJECT_ID
                        and name.startswith(prefix)}
    return set()


def _entity_kind(name: str, heaters: set[str], sensors: set[str]) -> EntityKind | None:
    if _EXTRUDER.fullmatch(name):
        return EntityKind.EXTRUDER
    if name == "heater_bed" or name.startswith("heater_generic "):
        return EntityKind.HEATER
    if name == "fan" or name.startswith(_FAN_PREFIXES):
        return EntityKind.FAN
    if name.startswith(_SENSOR_PREFIXES):
        return EntityKind.SENSOR
    # Supplied registration metadata can recognize additional generic thermal
    # names. Restrict it to thermal names to keep configuration, macros, file
    # objects and unrecognized vendor objects outside the projection.
    if name in heaters:
        return EntityKind.HEATER
    if name in sensors:
        return EntityKind.SENSOR
    return None


def _value(object_status: object, field: str) -> object:
    if not isinstance(object_status, Mapping):
        return INVALID
    parent, separator, child = field.partition(".")
    value = object_status.get(parent, MISSING)
    if not separator or value is MISSING:
        return value
    # A partial compound delta can change just one layer value. Keep that
    # distinction rather than replacing the sibling with an absent value.
    return value.get(child, MISSING) if isinstance(value, Mapping) else INVALID


class GenericMoonrakerProvider:
    """Interpret supplied discovery and telemetry without owning a connection."""

    def __init__(self, credential: str = ""):
        self._credential = credential

    def _valid_id(self, name: str) -> bool:
        # Keep lookup identities unchanged and suppress credential-bearing IDs.
        return (len(name) <= MAX_OBJECT_ID and _OBJECT_ID.fullmatch(name) is not None
                and not name.endswith(" ") and not (self._credential and self._credential in name))

    def discover(self, object_ids: Iterable[object],
                 metadata: Mapping[str, object] | None = None) -> Capabilities:
        """Admit distinct discovered identities in first-discovery order."""
        entities = {}
        status_fields = {}
        limited = False
        heaters = _listed(metadata, "available_heaters", "heater_")
        sensors = _listed(metadata, "available_sensors", "temperature_")
        for name in object_ids:
            if not isinstance(name, str):
                continue
            fields = _STATUS_FIELDS.get(name)
            kind = _entity_kind(name, heaters, sensors) if fields is None else None
            if kind is None and fields is None:
                continue
            if not self._valid_id(name):
                limited = True
                continue
            if fields is not None:
                status_fields[name] = fields
            elif name not in entities:
                if len(entities) == MAX_ENTITIES:
                    limited = True
                    continue
                label = safe_text(name, self._credential, limit=MAX_OBJECT_ID)
                entities[name] = EntitySpec(name, kind, label, _ENTITY_FIELDS[kind])
        return Capabilities(tuple(entities.values()), tuple(status_fields), limited,
                            status_fields=status_fields)

    def projection(self, capabilities: Capabilities) -> dict[str, list[str]]:
        """Return a fresh narrow projection suitable for a future owner."""
        projection = {}
        for entity in capabilities.entities:
            name = entity.object_id
            # Capabilities already encode admission via metadata. Keep direct
            # callers confined to the same generic object families and fields.
            heaters = {name} if name.startswith("heater_") else set()
            sensors = {name} if name.startswith("temperature_") else set()
            if (not self._valid_id(name) or _entity_kind(name, heaters, sensors) is not entity.kind
                    or entity.fields != _ENTITY_FIELDS[entity.kind]):
                raise ValueError("invalid generic entity capability")
            projection[name] = list(entity.fields)
        for object_id in capabilities.status_objects:
            names = _STATUS_FIELDS.get(object_id)
            if names is None or not self._valid_id(object_id):
                raise ValueError("invalid generic status capability")
            projection[object_id] = list(dict.fromkeys(name.partition(".")[0] for name in names))
        return projection

    def apply(self, capabilities: Capabilities, generation: Generation,
              status: Mapping[str, object], *, baseline: bool = False,
              received_monotonic: float, eventtime: int | float | None = None) -> Update:
        """Normalize a baseline or delta. Generation ordering belongs to the store."""
        if not isinstance(status, Mapping):
            raise ValueError("status must be an object")
        if (type(received_monotonic) not in (int, float)
                or not -_MAX_ORDER_TIME <= received_monotonic <= _MAX_ORDER_TIME):
            raise ValueError("invalid monotonic receipt time")
        if eventtime is not None and (type(eventtime) not in (int, float)
                                      or not 0 <= eventtime <= _MAX_ORDER_TIME):
            raise ValueError("invalid Klipper event time")

        def fields_for(object_id, names):
            if object_id not in status:
                if not baseline:
                    return {}
                return {name: FieldValue(None, FieldState.UNKNOWN,
                                         safe_text(f"{object_id}.{name}", self._credential),
                                         None, generation) for name in names}
            values = {}
            object_status = status[object_id]
            for name in names:
                raw = _value(object_status, name)
                if baseline or raw is not MISSING:
                    values[name] = normalize_field(object_id, name, raw, generation=generation,
                                                   received_monotonic=received_monotonic,
                                                   credential=self._credential)
            return values

        entities = {}
        for entity in capabilities.entities:
            fields = fields_for(entity.object_id, entity.fields)
            if fields:
                entities[entity.object_id] = fields
        printer = {}
        for object_id in capabilities.status_objects:
            fields = fields_for(object_id, _STATUS_FIELDS[object_id])
            if fields:
                printer[object_id] = fields
        return Update(generation, baseline, received_monotonic, eventtime, entities, printer)
