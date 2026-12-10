"""Read-only command discovery for one qualified interactive editor session."""

import asyncio
from dataclasses import dataclass

from .editor import COMMAND_NAME, MAX_COMMAND_NAME_BYTES, CompletionTarget
from .errors import ClientError, RpcError


MAX_ROWS = 512
MAX_SHOWN = 8
DISCOVERY_SECONDS = 1.0
CATALOG_SECONDS = 30.0
_LIFECYCLE = {"notify_klippy_shutdown", "notify_klippy_disconnected", "notify_klippy_ready"}


@dataclass(frozen=True)
class Catalog:
    names: tuple[str, ...]
    limited: bool

    @classmethod
    def from_result(cls, result, secret: str):
        commands = result
        for field in ("status", "gcode", "commands"):
            if not isinstance(commands, dict):
                return None
            commands = commands.get(field)
        if not isinstance(commands, dict):
            return None
        names = set()
        limited = len(commands) > MAX_ROWS
        credential = secret.upper()
        for index, name in enumerate(commands):
            if index == MAX_ROWS:
                break
            if (not isinstance(name, str) or len(name) > MAX_COMMAND_NAME_BYTES
                    or not COMMAND_NAME.fullmatch(name)):
                limited = True
                continue
            canonical = name.upper()
            if canonical in names or (credential and credential in canonical):
                limited = True
                continue
            names.add(canonical)
        return cls(tuple(sorted(names)), limited)


@dataclass(frozen=True)
class Offer:
    generation: int
    target: CompletionTarget
    suffix: str


class Completion:
    """Serialize discovery with script execution while the editor owns input."""

    def __init__(self, client, ids, editor, screen, secret, *, clock=None):
        self.client = client
        self.ids = ids
        self.editor = editor
        self.screen = screen
        self.secret = secret
        self.loop = asyncio.get_running_loop()
        self.clock = self.loop.time if clock is None else clock
        self.generation = 0
        self.catalog: Catalog | None = None
        self.expires = 0.0
        self.offer: Offer | None = None
        self.last_batch: tuple[int, CompletionTarget, tuple[str, ...]] | None = None
        self.pending: asyncio.Task | None = None
        self.client.on_notification = self.notification
        self.client.reader.add_done_callback(self.connection_ended)

    def invalidate(self):
        self.generation += 1
        self.catalog = self.offer = None
        self.last_batch = None

    def notification(self, method):
        if method in _LIFECYCLE:
            self.invalidate()

    def connection_ended(self, _reader):
        self.invalidate()

    def expire(self):
        if self.catalog is not None and self.clock() >= self.expires:
            self.invalidate()

    def request(self, *, refresh=False):
        target = self.editor.completion_target()
        if target is None or self.client.reader.done():
            return
        self.expire()
        self.offer = None
        if self.pending is not None and not self.pending.done():
            return
        if refresh:
            self.invalidate()
        if self.catalog is not None:
            self.present(target)
        else:
            deadline = self.clock() + DISCOVERY_SECONDS
            self.pending = self.loop.create_task(self.discover(self.generation, target, deadline))

    async def discover(self, generation, target, deadline):
        status = "Completion unavailable"
        catalog = None
        try:
            result = await self.client.call(
                next(self.ids), "printer.objects.query", {"objects": {"gcode": ["commands"]}},
                None, read_deadline=deadline,
            )
            catalog = Catalog.from_result(result, self.secret)
        except (ClientError, RpcError):
            # Keep the draft and report a fixed status rather than exposing
            # credentials, remote help, or the unsanitized RPC diagnostic.
            pass
        now = self.clock()
        if generation != self.generation or self.client.reader.done():
            return
        if now >= deadline:
            status = "Completion timed out"
            catalog = None
        if catalog is not None:
            self.catalog, self.expires = catalog, now + CATALOG_SECONDS
        if target != self.editor.completion_target():
            return
        if catalog is None:
            self.screen.completion_batch([status])
        else:
            self.present(target)

    def present(self, target):
        catalog = self.catalog
        matches = [name for name in catalog.names if name.startswith(target.prefix.upper())]
        suffix = ""
        if not catalog.limited and len(matches) == 1:
            suffix = matches[0][len(target.prefix):]
            if target.prefix.islower():
                suffix = suffix.lower()
        lines = matches[:MAX_SHOWN]
        if catalog.limited:
            lines.insert(0, "Catalog limited")
        if not matches:
            lines.append("No known matches" if catalog.limited else "No matches")
        if len(matches) > MAX_SHOWN:
            lines.append(f"+{len(matches) - MAX_SHOWN} more")
        if suffix:
            lines.append("Ctrl-F inserts")
        batch = self.generation, target, tuple(lines)
        if batch != self.last_batch:
            if not self.screen.completion_batch(lines):
                return
            self.last_batch = batch
        if suffix:
            self.offer = Offer(self.generation, target, suffix)

    def accept(self):
        self.expire()
        offer, self.offer = self.offer, None
        if (offer is not None and offer.generation == self.generation
                and not self.client.reader.done()):
            self.editor.apply_completion(offer.target, offer.suffix)

    def dismiss(self):
        self.offer = None

    async def wait_for_discovery(self):
        if self.pending is not None:
            await self.pending

    async def close(self):
        self.invalidate()
        self.client.on_notification = None
        self.client.reader.remove_done_callback(self.connection_ended)
        if self.pending is not None:
            self.pending.cancel()
            await asyncio.gather(self.pending, return_exceptions=True)
