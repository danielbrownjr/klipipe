"""Bounded output delivery for Unix descriptors without changing inherited flags."""

import asyncio
import codecs
import os
import select
import threading
from collections import deque

from .errors import OutputError

MAX_BUFFER_BYTES = 4 * 1024 * 1024
BATCH_BYTES = 64 * 1024
RESULT_RESERVE_BYTES = 64 * 1024
WRITE_BYTES = 16 * 1024
DRAIN_TIMEOUT = 3.0
MAX_DRAIN_TIME = 12.0
DIAGNOSTIC_DRAIN_TIMEOUT = 1.0
INTERRUPT_DRAIN_TIMEOUT = 0.15
CLOSE_GRACE = 0.05


class StreamWriter:
    """Keep bounded queued bytes while a separate worker writes to the descriptor."""

    def __init__(self, stream, name: str):
        self.name = name
        self.loop = asyncio.get_running_loop()
        self.failed = self.loop.create_future()
        self.finished = self.loop.create_future()
        self.changed = asyncio.Event()
        self.condition = threading.Condition()
        self.batches: deque[bytearray] = deque()
        self.stopped = False
        self.watching = False
        self.submitted = self.delivered = 0
        self.fd = None
        if stream is not None:
            try:
                self.fd = os.dup(stream.fileno())
            except (OSError, ValueError):
                pass
        self.encoder = codecs.getincrementalencoder(
            (stream.encoding if stream is not None else None) or "utf-8"
        )(errors="backslashreplace")
        if self.fd is not None:
            threading.Thread(target=self._work, args=(self.fd,), daemon=True).start()
        else:
            self.finished.set_result(None)

    @property
    def error(self) -> OutputError | None:
        return self.failed.result() if self.failed.done() else None

    def write(self, text: str, *, result: bool = False) -> int | None:
        if self.stopped or (self.failed.done() and not result):
            return None
        if self.fd is None:
            self._fail(f"{self.name} is unavailable")
            return None
        try:
            data = self.encoder.encode(text)
        except UnicodeError:
            self._fail(f"could not encode {self.name}")
            return None
        limit = MAX_BUFFER_BYTES + (RESULT_RESERVE_BYTES if result else 0)
        with self.condition:
            if self.submitted - self.delivered + len(data) <= limit:
                self._append(data)
                self.submitted += len(data)
                self.condition.notify()
                return self.submitted
        # This is loss of newly offered data, not a failed descriptor. Keep the
        # already admitted prefix and allow a result to use the reserved space.
        self._fail(f"{self.name} buffer limit reached", stop=False)
        return None

    def _append(self, data: bytes) -> None:
        pending = memoryview(data)
        while pending:
            if not self.batches or len(self.batches[-1]) == BATCH_BYTES:
                self.batches.append(bytearray())
            tail = self.batches[-1]
            size = min(len(pending), BATCH_BYTES - len(tail))
            tail.extend(pending[:size])
            pending = pending[size:]

    async def drain(self, target: int | None = None, *, idle: float = DRAIN_TIMEOUT,
                    maximum: float = MAX_DRAIN_TIME) -> bool:
        # Wait through a captured byte offset, even if live output keeps arriving.
        if target is None:
            target = self.submitted
        hard_deadline = self.loop.time() + maximum
        previous = -1
        with self.condition:
            self.watching = True
        try:
            while True:
                self.changed.clear()
                with self.condition:
                    delivered = self.delivered
                if delivered >= target:
                    return True
                if self.stopped:
                    return False
                now = self.loop.time()
                if delivered != previous:
                    previous = delivered
                    idle_deadline = now + idle
                deadline = min(idle_deadline, hard_deadline)
                if now >= deadline:
                    self._fail(f"{self.name} drain timed out")
                    return False
                alarm = self.loop.call_at(deadline, self.changed.set)
                try:
                    await self.changed.wait()
                finally:
                    alarm.cancel()
        finally:
            with self.condition:
                self.watching = False

    async def close(self) -> None:
        self._stop()
        # Normal workers close their duplicate before we leave the event loop.
        # A kernel-blocked write may require a downstream read to return.
        await asyncio.wait((self.finished,), timeout=CLOSE_GRACE)

    def _stop(self) -> None:
        with self.condition:
            self.stopped = True
            self.batches.clear()
            self.condition.notify()

    def _fail(self, message: str, *, stop: bool = True) -> None:
        if not self.failed.done():
            self.failed.set_result(OutputError(message))
        if stop:
            self._stop()
        self.changed.set()

    def _post(self, callback, *args) -> None:
        try:
            self.loop.call_soon_threadsafe(callback, *args)
        except RuntimeError:
            # An abandoned kernel-blocked write can wake after loop shutdown.
            pass

    def _work(self, fd: int) -> None:
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.stopped or self.batches)
                    if self.stopped:
                        break
                    data = self.batches.popleft()
                pending = memoryview(data)
                while pending and not self.stopped:
                    try:
                        written = os.write(fd, pending[:WRITE_BYTES])
                    except BlockingIOError:
                        # Preserve intentionally nonblocking inherited descriptors.
                        poll = select.poll()
                        poll.register(fd, select.POLLOUT)
                        poll.poll(100)
                        continue
                    if written == 0:
                        raise OSError("empty write")
                    pending = pending[written:]
                    with self.condition:
                        self.delivered += written
                        watching = self.watching
                    if watching:
                        self._post(self.changed.set)
        except BrokenPipeError:
            self._post(self._fail, f"{self.name} closed")
        except OSError:
            self._post(self._fail, f"could not write {self.name}")
        finally:
            os.close(fd)
            self._post(self.finished.set_result, None)
