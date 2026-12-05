"""Bounded output delivery for Unix descriptors without changing inherited flags."""

import asyncio
import codecs
import os
import queue
import select
import threading

from .errors import OutputError

MAX_BUFFER_BYTES = 4 * 1024 * 1024
MAX_BUFFER_RECORDS = 1024
DRAIN_TIMEOUT = 1.0
INTERRUPT_DRAIN_TIMEOUT = 0.15


class StreamWriter:
    """Let a blocked descriptor stall its own worker, with bounded queued data."""

    def __init__(self, stream, name: str):
        self.name = name
        self.loop = asyncio.get_running_loop()
        self.failed = self.loop.create_future()
        self.changed = asyncio.Event()
        self.records = queue.SimpleQueue()
        self.stopped = threading.Event()
        self.enqueued = self.delivered = self.pending_bytes = 0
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

    @property
    def error(self) -> OutputError | None:
        return self.failed.result() if self.failed.done() else None

    def write(self, text: str) -> None:
        if self.failed.done():
            return
        if self.fd is None:
            self._fail(f"{self.name} is unavailable")
            return
        try:
            data = self.encoder.encode(text)
        except UnicodeError:
            self._fail(f"could not encode {self.name}")
            return
        if (self.pending_bytes + len(data) > MAX_BUFFER_BYTES
                or self.enqueued - self.delivered >= MAX_BUFFER_RECORDS):
            self._fail(f"{self.name} buffer limit reached")
            return
        self.enqueued += 1
        self.pending_bytes += len(data)
        self.records.put(data)

    async def drain(self, timeout: float = DRAIN_TIMEOUT) -> None:
        # A live console may enqueue new data while this RPC's output drains.
        target = self.enqueued
        deadline = self.loop.time() + timeout
        alarm = self.loop.call_at(deadline, self.changed.set)
        try:
            while self.delivered < target and not self.failed.done():
                if self.loop.time() >= deadline:
                    self._fail(f"{self.name} drain timed out")
                    break
                self.changed.clear()
                await self.changed.wait()
        finally:
            alarm.cancel()

    def close(self) -> None:
        # An in-kernel blocking write may only wake when the downstream consumer
        # reads or closes. The CLI can exit without joining this daemon worker.
        self.stopped.set()
        self.records.put(None)

    def _fail(self, message: str) -> None:
        if not self.failed.done():
            self.failed.set_result(OutputError(message))
            self.changed.set()
            self.close()

    def _complete(self, size: int) -> None:
        self.pending_bytes -= size
        self.delivered += 1
        self.changed.set()

    def _post(self, callback, arg) -> None:
        try:
            self.loop.call_soon_threadsafe(callback, arg)
        except RuntimeError:
            # Normal on CLI exit if a kernel-blocked write just woke up.
            pass

    def _work(self, fd: int) -> None:
        try:
            while not self.stopped.is_set():
                data = self.records.get()
                if data is None:
                    break
                pending = memoryview(data)
                while pending and not self.stopped.is_set():
                    try:
                        written = os.write(fd, pending)
                    except BlockingIOError:
                        # Some callers intentionally pass a nonblocking descriptor.
                        poll = select.poll()
                        poll.register(fd, select.POLLOUT)
                        poll.poll(100)
                        continue
                    if written == 0:
                        raise OSError("empty write")
                    pending = pending[written:]
                if not pending:
                    self._post(self._complete, len(data))
        except BrokenPipeError:
            self._post(self._fail, f"{self.name} closed")
        except OSError:
            self._post(self._fail, f"could not write {self.name}")
        finally:
            os.close(fd)
