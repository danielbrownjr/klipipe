"""The observer's single projection owner and receive-order baseline fence."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from ..errors import ClientError, RpcError
from ._model import Capabilities, Generation, KlippyState
from .discovery import klippy_state
from .provider import GenericMoonrakerProvider
from .state import StateStore


def _status_packet(status: object, eventtime: object) -> tuple[dict, float] | None:
    if (type(status) is dict and type(eventtime) in (int, float)
            and 0 <= eventtime <= 10**12):
        return status, eventtime
    return None


@dataclass(frozen=True, slots=True)
class _Projection:
    generation: Generation
    epoch: int
    capabilities: Capabilities


class SubscriptionOwner:
    """Serialize replacements and associate deltas with a matched baseline."""

    def __init__(self, store: StateStore, provider: GenericMoonrakerProvider,
                 request: Callable[[Capabilities, Callable[[object, float], None]], Awaitable[object]],
                 on_lifecycle: Callable[[KlippyState], bool]):
        self._store = store
        self._provider = provider
        # Only this owner gets the typed subscribe operation.
        self._request = request
        self._on_lifecycle = on_lifecycle
        self._discovered: Capabilities | None = None
        self._desired: _Projection | None = None
        self._active: _Projection | None = None
        self._selection: frozenset[str] | None = None
        self._epoch = 0
        self._eventtime = 0.0
        self._retired_objects: set[str] = set()

    def invalidate(self) -> None:
        self._discovered = self._desired = self._active = None

    def narrow(self, objects: frozenset[str] | None) -> None:
        self._selection = objects
        if self._desired is not None:
            self._choose(self._desired.generation)

    def discover(self, generation: Generation, capabilities: Capabilities) -> None:
        self._discovered = capabilities
        self._choose(generation)

    def _choose(self, generation: Generation) -> None:
        caps = self._discovered
        if self._selection is not None:
            wanted = self._selection | {"webhooks"}
            caps = Capabilities(
                tuple(item for item in caps.entities if item.object_id in wanted),
                tuple(obj for obj in caps.status_objects if obj in wanted),
                caps.limited,
                {obj: fields for obj, fields in caps.status_fields.items() if obj in wanted},
            )
        if (self._desired is None or generation != self._desired.generation
                or caps != self._desired.capabilities):
            self._epoch += 1
            self._desired = _Projection(generation, self._epoch, caps)

    @property
    def needs_baseline(self) -> bool:
        desired = self._desired
        if desired is None:
            return False
        active = self._active
        return (active is None or desired.generation != active.generation
                or desired.capabilities != active.capabilities)

    async def replace(self) -> None:
        token = self._desired
        if not self.needs_baseline or token is None:
            return
        self._active = None
        if not self._store.set_capabilities(token.generation, token.capabilities):
            return

        def baseline(result: object, received: float) -> None:
            if self._desired is not token:
                return
            packet = (_status_packet(result.get("status"), result.get("eventtime"))
                      if type(result) is dict else None)
            if packet is None:
                raise ClientError("invalid Moonraker subscription baseline")
            status, eventtime = packet
            if self._webhooks_transition(token, status):
                return
            update = self._provider.apply(token.capabilities, token.generation, status,
                                          baseline=True, received_monotonic=received,
                                          eventtime=eventtime)
            if not self._store.apply(update):
                raise ClientError("out-of-order Moonraker subscription baseline")
            self._active = token
            self._eventtime = eventtime
            known = self._discovered
            current = token.capabilities
            self._retired_objects = (
                (set(known.status_objects) - set(current.status_objects))
                | ({item.object_id for item in known.entities}
                   - {item.object_id for item in current.entities})
            )

        try:
            await self._request(token.capabilities, baseline)
        except RpcError as exc:
            # A rejection of an obsolete proposal cannot invalidate its
            # replacement. Authorization rejection still ends the session.
            if self._desired is token or exc.unauthorized:
                raise

    def status(self, generation: Generation, params: object, received: float) -> None:
        # FIFO receive order and the matching reply fence delimit a projection.
        # The wire carries eventtime, never a client epoch.
        token = self._active
        if token is None or token.generation != generation or type(params) is not list or len(params) != 2:
            return
        packet = _status_packet(*params)
        if packet is None:
            return
        status, eventtime = packet
        # A formerly subscribed generic object in a frame after replacement
        # contradicts the current projection. Drop the frame as a unit instead
        # of accepting its still-overlapping fields as new telemetry.
        if eventtime < self._eventtime or not self._retired_objects.isdisjoint(status):
            return
        if self._webhooks_transition(token, status):
            return
        update = self._provider.apply(token.capabilities, generation, status,
                                      received_monotonic=received, eventtime=eventtime)
        if not (update.entities or update.status) or not self._store.apply(update):
            return
        self._eventtime = eventtime

    def _webhooks_transition(self, token: _Projection, status: dict) -> bool:
        webhooks = status.get("webhooks")
        if "webhooks" in token.capabilities.status_objects and type(webhooks) is dict:
            state = klippy_state(webhooks.get("state"))
            if state is not None:
                return self._on_lifecycle(state)
        return False
