"""Dedicated read-only transport that publishes immutable workbench state."""

import asyncio
from collections.abc import Callable
from contextlib import AsyncExitStack
from enum import Enum
from math import floor, isfinite
from random import random
from threading import Lock
from time import monotonic
from typing import NamedTuple

from ..client import Moonraker, TLSCertificateRejected
from ..completion import CATALOG_SECONDS, DISCOVERY_SECONDS, Catalog
from ..config import auth_headers, endpoint, is_cleartext_remote
from ..errors import ClientError, RpcError, TransportClosed
from ..observation import HISTORY_LIMIT, POLL_INTERVAL
from ._catalog import CatalogStatus, CatalogView
from ._model import MAX_ENTITIES, ConnectionState, Generation, KlippyState
from ._observation import WorkbenchObservation
from ._rpc import ReadRPC
from .discovery import discover, printer_software_version, probe_websocket_id, server_klippy_state
from .events import EventKind
from .provider import MAX_OBJECT_ID, GenericMoonrakerProvider
from .state import StateStore
from .subscription import SubscriptionOwner


_RPC_TIMEOUT = 5.0
_BACKOFF = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)
_MAX_RETRIES_DISPLAY = (1 << 31) - 1
_STABLE_CONNECTION = 30.0
_LIFECYCLE = {
    "notify_klippy_ready": KlippyState.READY,
    "notify_klippy_shutdown": KlippyState.SHUTDOWN,
    "notify_klippy_disconnected": KlippyState.DISCONNECTED,
}
_MAX_SELECTION = MAX_ENTITIES + 6


class TransportOutcome(Enum):
    STOPPED = "stopped"
    AUTH_REJECTED = "auth_rejected"
    TLS_FAILED = "tls_failed"


class _CatalogRequest(NamedTuple):
    generation: Generation
    deadline: float


class ObserverTransport:
    """One driver for the dedicated observer socket, with a thread-safe stop."""

    def __init__(self, url: str, store: StateStore, *, connect_timeout: float = 5.0,
                 allow_insecure_auth: bool = False, show_observation_text: bool = False,
                 clock: Callable[[], float] = monotonic, sleep=asyncio.sleep,
                 jitter: Callable[[], float] = random, rpc_timeout: float = _RPC_TIMEOUT):
        self._url = endpoint(None, None, url)
        self._headers, self._credential = auth_headers()
        self._warn_cleartext = bool(self._credential) and is_cleartext_remote(self._url)
        if self._warn_cleartext and not allow_insecure_auth:
            raise ClientError("refusing to send authentication over remote cleartext", exit_code=4)
        if not (isfinite(connect_timeout) and 0 < connect_timeout
                and 0 < rpc_timeout <= _RPC_TIMEOUT):
            raise ValueError("invalid workbench connection or read timeout")
        self._store = store
        self._connect_timeout = connect_timeout
        self._rpc_timeout = rpc_timeout
        self._show_text = show_observation_text
        self._clock, self._sleep, self._jitter = clock, sleep, jitter
        self._guard = Lock()
        self._stopped = False
        self._started = False
        self._runner: tuple[asyncio.AbstractEventLoop, asyncio.Task] | None = None
        self._selection: frozenset[str] | None = None
        self._active: _Session | None = None
        self._catalog_scheduled = False
        self._disclosure_scheduled = False
        self._discard_excerpts = False

    def select_objects(self, objects: frozenset[str] | None) -> None:
        """Called on the worker loop. Coalesce the desired generic projection."""
        if objects is not None and (
            type(objects) is not frozenset or len(objects) > _MAX_SELECTION
            or any(type(name) is not str or len(name) > MAX_OBJECT_ID for name in objects)
        ):
            raise ValueError("invalid workbench projection selection")
        self._selection = objects
        if self._active is not None:
            self._active.select_objects(objects)

    def request_catalog(self, *, refresh: bool = False) -> bool:
        """Coalesce one catalog action and measure its deadline before queuing."""
        with self._guard:
            if self._stopped or self._runner is None or self._catalog_scheduled:
                return False
            loop, _ = self._runner
            request = _CatalogRequest(self._store.snapshot().generation, loop.time() + DISCOVERY_SECONDS)
            self._catalog_scheduled = True
            loop.call_soon_threadsafe(self._queue_catalog, request, refresh)
            return True

    def _queue_catalog(self, request: _CatalogRequest, refresh: bool) -> None:
        with self._guard:
            self._catalog_scheduled = False
            if self._stopped:
                return
        if self._active is not None:
            self._active.request_catalog(request, refresh)

    def set_observation_text(self, enabled: bool) -> None:
        """Change future excerpt disclosure for this local presentation session."""
        with self._guard:
            if self._stopped or enabled == self._show_text:
                return
            self._show_text = enabled
            if not enabled:
                self._discard_excerpts = True
            if self._runner is not None and not self._disclosure_scheduled:
                self._disclosure_scheduled = True
                loop, _ = self._runner
                loop.call_soon_threadsafe(self._apply_observation_text)

    def _apply_observation_text(self) -> None:
        with self._guard:
            self._disclosure_scheduled = False
            enabled = self._show_text
            discard = self._discard_excerpts
            self._discard_excerpts = False
        if discard:
            self._store.discard_observation_text()
        if self._active is not None:
            self._active.set_observation_text(enabled)

    def stop(self) -> None:
        """Request shutdown once, including during open, RPC or retry delay."""
        with self._guard:
            if self._stopped:
                return
            self._stopped = True
            if self._runner is not None:
                loop, task = self._runner
                loop.call_soon_threadsafe(task.cancel)

    async def run(self) -> TransportOutcome:
        """Run once on a worker event loop; callers read StateStore separately."""
        loop = asyncio.get_running_loop()
        with self._guard:
            if self._started:
                raise RuntimeError("workbench transport already started")
            self._started = True
            if self._stopped:
                return TransportOutcome.STOPPED
            task = loop.create_task(self._drive())
            self._runner = loop, task
        try:
            return await task
        except asyncio.CancelledError:
            if not self._stopped:
                raise
            return TransportOutcome.STOPPED
        finally:
            with self._guard:
                self._runner = None

    async def _drive(self) -> TransportOutcome:
        retry = 0
        while not self._stopped:
            initial = self._store.begin_connection()
            session = _Session(self._store, initial, self._credential, self._show_text,
                               self._warn_cleartext, self._rpc_timeout)
            self._active = session
            session.select_objects(self._selection)
            failure = None
            end = ConnectionState.DISCONNECTED
            async with AsyncExitStack() as scope:
                try:
                    client = await scope.enter_async_context(Moonraker(
                        self._url, self._headers, self._connect_timeout, None,
                        on_notification_params=session.notification, on_frame=session.frame,
                        clock=self._clock,
                    ))
                    await session.run(client)
                except TLSCertificateRejected as exc:
                    failure, end = exc, ConnectionState.TLS_FAILED
                except (ClientError, RpcError) as exc:
                    failure = exc
                    if ((isinstance(exc, ClientError) and exc.exit_code == 4)
                            or (isinstance(exc, RpcError) and exc.unauthorized)):
                        end = ConnectionState.AUTH_REJECTED
                finally:
                    # Invalidate the view before waiting on closing I/O. Reader
                    # callbacks cannot publish after the session is finished.
                    self._active = None
                    session.finish(end, self._clock(), failure)
            if end is ConnectionState.TLS_FAILED:
                return TransportOutcome.TLS_FAILED
            if end is ConnectionState.AUTH_REJECTED:
                return TransportOutcome.AUTH_REJECTED

            if self._stopped:
                break
            now = self._clock()
            if session.authorized_at is not None and now - session.authorized_at >= _STABLE_CONNECTION:
                retry = 0
            retry = min(retry + 1, _MAX_RETRIES_DISPLAY)
            delay = _BACKOFF[min(retry - 1, len(_BACKOFF) - 1)]
            delay = min(_BACKOFF[-1], delay * (1 + 0.25 * max(0.0, min(1.0, self._jitter()))))
            self._store.set_retry(session.generation, retry, now + delay)
            try:
                await self._sleep(delay)
            finally:
                self._store.set_retry(session.generation, retry, None)
        return TransportOutcome.STOPPED


class _Session:
    """One connection generation, ordered peer callbacks and one read driver."""

    def __init__(self, store: StateStore, generation: Generation, credential: str,
                 show_text: bool, warn_cleartext: bool, rpc_timeout: float):
        self._store = store
        self.generation = generation
        self._credential = credential
        self._warn_cleartext = warn_cleartext
        self._rpc_timeout = rpc_timeout
        self._provider = GenericMoonrakerProvider(credential)
        self._observation = WorkbenchObservation(store, credential, show_text=show_text)
        self.authorized_at: float | None = None
        self._klippy = KlippyState.UNKNOWN
        self._discovered: Generation | None = None
        self._selection: frozenset[str] | None = None
        self._owner: SubscriptionOwner | None = None
        self._changed = asyncio.Event()
        self._finished = False
        self._catalog_request: _CatalogRequest | None = None
        self._catalog_timer: asyncio.TimerHandle | None = None

    def select_objects(self, objects: frozenset[str] | None) -> None:
        self._selection = objects
        if self._owner is not None:
            self._owner.narrow(objects)
            self._changed.set()

    def frame(self, received: float) -> None:
        if not self._finished and self.authorized_at is not None:
            self._store.note_message(self.generation, received_monotonic=received)

    def notification(self, method: str, params: object, received: float) -> None:
        if self._finished or self.authorized_at is None:
            return
        if method in _LIFECYCLE:
            if params is None or params == []:
                self._lifecycle(_LIFECYCLE[method])
        elif method == "notify_status_update":
            self._owner.status(self.generation, params, received)
        elif method == "notify_gcode_response":
            if type(params) is list and len(params) == 1 and type(params[0]) is str:
                self._observation.live(self.generation, params[0], received)
        else:
            self._store.record_event(self.generation, None, "")

    def _authorize(self, result: object, received: float) -> None:
        probe_websocket_id(result)
        self._store.set_connection(self.generation, ConnectionState.CONNECTED)
        self.authorized_at = received
        self.frame(received)
        if self._warn_cleartext:
            self._store.record_event(
                self.generation, EventKind.CONNECTION, "Remote cleartext authentication explicitly allowed",
            )

    def _lifecycle(self, state: KlippyState) -> bool:
        if state is self._klippy:
            return False
        generation = self._store.set_klippy(self.generation, state)
        if generation is not None:
            self.generation = generation
            self._klippy = state
            self._owner.invalidate()
            self._clear_catalog_request()
            self._changed.set()
            return True
        return False

    async def run(self, client: Moonraker) -> None:
        rpc = ReadRPC(client, self._provider, self._rpc_timeout)
        self._owner = SubscriptionOwner(self._store, self._provider, rpc.claim_subscription(),
                                        self._lifecycle)
        self._owner.narrow(self._selection)
        await rpc.read("server.websocket.id", {}, on_result=self._authorize)
        initial = self.generation

        def server_info(result, _received):
            if self.generation == initial and self._klippy is KlippyState.UNKNOWN:
                self._lifecycle(server_klippy_state(result))

        await rpc.read("server.info", {}, on_result=server_info)
        loop = asyncio.get_running_loop()
        history_due = loop.time()
        while True:
            if client.reader.done():
                client.reader.result()
            self._changed.clear()
            generation = self.generation
            try:
                if self._klippy is KlippyState.READY and self._discovered != generation:
                    await self._discover(rpc, generation)
                elif self._owner.needs_baseline:
                    await self._owner.replace()
                elif self._catalog_request is not None:
                    await self._load_catalog(rpc, client.reader, self._catalog_request)
                elif loop.time() >= history_due:
                    await rpc.read("server.gcode_store", {"count": HISTORY_LIMIT},
                                   on_result=self._history_sink(generation))
                    # Skip missed ticks without queueing or issuing catch-up reads.
                    periods = floor(max(0.0, loop.time() - history_due) / POLL_INTERVAL) + 1
                    history_due += periods * POLL_INTERVAL
                else:
                    await self._wait(client.reader, history_due - loop.time())
            except RpcError as exc:
                # Klippy may vanish before Moonraker emits its lifecycle notice.
                if exc.unauthorized:
                    raise
                if generation == self.generation:
                    if not exc.rejected_before_dispatch:
                        raise
                    self._lifecycle(KlippyState.DISCONNECTED)
                if loop.time() >= history_due:
                    history_due = loop.time() + POLL_INTERVAL

    def set_observation_text(self, enabled: bool) -> None:
        self._observation.set_show_text(enabled)

    def request_catalog(self, request: _CatalogRequest, refresh: bool) -> None:
        if (self._finished or self._klippy is not KlippyState.READY
                or request.generation != self.generation or self._catalog_request is not None):
            return
        view = self._store.snapshot().catalog
        loop = asyncio.get_running_loop()
        if not refresh and view.expires_at is not None and loop.time() < view.expires_at:
            return
        self._clear_catalog_request()
        self._catalog_request = request
        self._store.set_catalog(request.generation, CatalogView(CatalogStatus.LOADING))
        self._catalog_timer = loop.call_at(request.deadline, self._catalog_timed_out, request)
        self._changed.set()

    def _clear_catalog_request(self) -> None:
        self._catalog_request = None
        if self._catalog_timer is not None:
            self._catalog_timer.cancel()
            self._catalog_timer = None

    def _catalog_timed_out(self, request: _CatalogRequest) -> None:
        if self._catalog_request is request:
            self._clear_catalog_request()
            self._store.set_catalog(request.generation, CatalogView(CatalogStatus.TIMED_OUT))

    def _catalog_expired(self, generation: Generation) -> None:
        self._catalog_timer = None
        self._store.set_catalog(generation, CatalogView(CatalogStatus.EXPIRED))

    async def _load_catalog(self, rpc: ReadRPC, reader: asyncio.Task, request: _CatalogRequest) -> None:
        loop = asyncio.get_running_loop()
        if loop.time() >= request.deadline:
            self._catalog_timed_out(request)
            return
        result = None
        try:
            result = await rpc.read_catalog(request.deadline)
        except RpcError as exc:
            if exc.unauthorized:
                raise
            # Catalog support is optional. Keep the telemetry subscription.
        except ClientError as exc:
            if isinstance(exc, TransportClosed) or reader.done() or loop.time() < request.deadline:
                raise
        if self._catalog_request is not request:
            return
        catalog = Catalog.from_result(result, self._credential)
        now = loop.time()
        if now >= request.deadline:
            self._catalog_timed_out(request)
            return
        self._clear_catalog_request()
        if catalog is None:
            self._store.set_catalog(request.generation, CatalogView(CatalogStatus.UNAVAILABLE))
            return
        expires = now + CATALOG_SECONDS
        view = CatalogView(CatalogStatus.READY, catalog.names, catalog.limited, expires)
        self._store.set_catalog(request.generation, view)
        self._catalog_timer = loop.call_at(expires, self._catalog_expired, request.generation)

    async def _discover(self, rpc: ReadRPC, generation: Generation) -> None:
        self._discovered = generation

        def current():
            return generation == self.generation

        caps = await discover(self._provider, rpc.read, is_current=current)
        if caps is None or not current():
            return
        self._owner.discover(generation, caps)

        def identity(result, _received):
            version = printer_software_version(result)
            if current() and version is not None:
                self._store.record_identity(generation, version, credential=self._credential)

        try:
            await rpc.read("printer.info", {}, on_result=identity)
        except RpcError as exc:
            if exc.code not in (-32601, 404):
                raise

    def _history_sink(self, generation):
        def history(value, received):
            if generation == self.generation:
                self._observation.history(generation, value, received)

        return history

    async def _wait(self, reader: asyncio.Task, delay: float) -> None:
        changed = asyncio.create_task(self._changed.wait())
        try:
            await asyncio.wait((reader, changed), timeout=delay, return_when=asyncio.FIRST_COMPLETED)
        finally:
            changed.cancel()
            await asyncio.gather(changed, return_exceptions=True)

    def finish(self, state: ConnectionState, stamp: float, failure: Exception | None) -> None:
        self._finished = True
        self._clear_catalog_request()
        if self.authorized_at is not None and failure is not None:
            self._observation.terminate(self.generation, stamp,
                                        transport_lost=isinstance(failure, TransportClosed))
        self._store.set_connection(self.generation, state)
