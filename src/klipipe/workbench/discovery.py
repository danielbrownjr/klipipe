"""Read and validate the generic discovery inputs for one Klippy generation."""

from collections.abc import Awaitable, Callable

from ..errors import ClientError
from ._model import Capabilities, KlippyState
from ._rpc import _HEATER_FIELDS
from .provider import GenericMoonrakerProvider


_KLIPPY_STATES = {state.value: state for state in KlippyState if state is not KlippyState.UNKNOWN}


def probe_websocket_id(result: object) -> int:
    value = result.get("websocket_id") if isinstance(result, dict) else None
    if type(value) is not int:
        raise ClientError("invalid reply to the WebSocket authorization check")
    return value


def klippy_state(value: object) -> KlippyState | None:
    return _KLIPPY_STATES.get(value) if type(value) is str else None


def server_klippy_state(result: object) -> KlippyState:
    value = result.get("klippy_state") if isinstance(result, dict) else None
    state = klippy_state(value)
    if state is None:
        raise ClientError("invalid Klippy state in Moonraker server info")
    return state


def printer_software_version(result: object) -> str | None:
    """Return the only supported printer identity value for the StateStore to mask."""
    version = result.get("software_version") if isinstance(result, dict) else None
    return version if type(version) is str and version else None


def _heater_metadata(result: object) -> dict | None:
    status = result.get("status") if isinstance(result, dict) else None
    heaters = status.get("heaters") if isinstance(status, dict) else None
    if isinstance(heaters, dict):
        return {"heaters": {field: heaters[field] for field in _HEATER_FIELDS
                            if isinstance(heaters.get(field), list)}}
    return None


async def discover(
    provider: GenericMoonrakerProvider,
    read: Callable[[str, dict], Awaitable[object]],
    *,
    is_current: Callable[[], bool],
) -> Capabilities | None:
    """Return only admitted capabilities, or None after a generation change."""
    if not is_current():
        return None
    result = await read("printer.objects.list", {})
    if not is_current():
        return None
    objects = result.get("objects") if isinstance(result, dict) else None
    if not isinstance(objects, list):
        raise ClientError("invalid Moonraker object list")
    metadata = None
    if "heaters" in objects:
        result = await read("printer.objects.query", {"objects": {"heaters": list(_HEATER_FIELDS)}})
        if not is_current():
            return None
        metadata = _heater_metadata(result)
    # The reader bounds each raw frame. The provider filters identities and
    # retains only its bounded generic capability set.
    return provider.discover(objects, metadata)
