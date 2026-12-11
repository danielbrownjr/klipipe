"""The observer's private Moonraker method and parameter policy."""

import asyncio
from itertools import count

from ..completion import DISCOVERY_SECONDS
from ..observation import HISTORY_LIMIT
from ._model import Capabilities
from .provider import GenericMoonrakerProvider


_EMPTY_REQUESTS = frozenset({
    "server.websocket.id",
    "server.info",
    "printer.info",
    "printer.objects.list",
})
_HEATER_FIELDS = ("available_heaters", "available_sensors")
_CATALOG_FIELDS = {"objects": {"gcode": ["commands"]}}
_QUERY = "printer.objects.query"


def require_read_request(method: str, params: dict) -> None:
    """Reject methods and parameter shapes outside ordinary workbench reads."""
    if type(method) is str and type(params) is dict:
        if method in _EMPTY_REQUESTS and not params:
            return
        if method == _QUERY and (params == {"objects": {"heaters": list(_HEATER_FIELDS)}}
                                 or params == _CATALOG_FIELDS):
            return
        if (method == "server.gcode_store" and params.keys() == {"count"}
                and type(params["count"]) is int and params["count"] == HISTORY_LIMIT):
            return
    raise ValueError("RPC is outside the workbench read policy")


def subscription_params(provider: GenericMoonrakerProvider, capabilities: Capabilities) -> dict:
    """Construct the sole subscription shape from admitted provider fields."""
    return {"objects": provider.projection(capabilities)}


class ReadRPC:
    """Own the observer connection's single serialized read slot."""

    def __init__(self, client, provider: GenericMoonrakerProvider, timeout: float):
        self._client = client
        self._provider = provider
        self._timeout = timeout
        self._ids = count(1)
        self._subscription_claimed = False

    async def read(self, method: str, params: dict, *, on_result=None):
        require_read_request(method, params)
        return await self._send(method, params, on_result)

    async def read_catalog(self, deadline: float):
        # Preserve the deadline established at the UI action, including any
        # time already spent waiting for the current serialized read.
        return await self._send(_QUERY, {"objects": {"gcode": ["commands"]}}, None,
                                deadline=deadline)

    def claim_subscription(self):
        if self._subscription_claimed:
            raise RuntimeError("workbench subscription already has an owner")
        self._subscription_claimed = True
        return self._subscribe

    async def _subscribe(self, capabilities: Capabilities, on_result):
        # SubscriptionOwner exclusively receives this bound operation. The
        # ordinary read entry point rejects subscribe, even with safe params.
        return await self._send("printer.objects.subscribe",
                                subscription_params(self._provider, capabilities), on_result)

    @staticmethod
    def _ignore_result(_result, _received):
        pass

    async def _send(self, method, params, on_result, *, deadline=None):
        limit = DISCOVERY_SECONDS if method == _QUERY and params == _CATALOG_FIELDS else self._timeout
        expires = asyncio.get_running_loop().time() + limit
        deadline = expires if deadline is None else min(expires, deadline)
        return await self._client.call(
            next(self._ids), method, params, None, read_deadline=deadline,
            on_read_result=on_result if on_result is not None else self._ignore_result,
            exact_reply_floats=method == "server.gcode_store",
        )
