import asyncio
import json
import os
import signal
import tempfile
import unittest
from contextlib import asynccontextmanager

from klipipe.streams import MAX_BUFFER_BYTES, RESULT_RESERVE_BYTES, StreamWriter

from .mock_moonraker import moonraker, notify, receive, reject, respond
from .test_backpressure import LARGE_CONSOLE, PROCESS_TIMEOUT, installed_cli, wait_readable


@asynccontextmanager
async def captured_script(handler, *options):
    scripts = []

    async def record(socket):
        request = await receive(socket)
        scripts.append((request["method"], request["params"]))
        await handler(socket, request)
        async for request in socket:
            scripts.append(("unexpected message", request))

    async with moonraker(record) as url:
        source, destination = os.pipe()
        with os.fdopen(source, "rb", buffering=0) as reader:
            with os.fdopen(destination, "wb", buffering=0) as writer:
                async with installed_cli(url, "--json", *options, "STATUS", stdout=writer) as child:
                    writer.close()
                    yield child, reader

    if scripts != [("printer.gcode.script", {"script": "STATUS"})]:
        raise AssertionError(f"unexpected script calls: {scripts!r}")


def fallback_result(stderr):
    results = [json.loads(line) for line in stderr.splitlines() if line.startswith(b"{")]
    if len(results) != 1:
        raise AssertionError(f"expected one result in stderr, got {results!r}")
    return results[0]


class DrainBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_result_can_use_the_exact_reserve_behind_an_admitted_prefix(self):
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as destination:
            writer = StreamWriter(destination, "stdout")
            try:
                # Hold the worker while filling the queue so this exercises the
                # reserved bytes even on a fast sink with no pipe pressure.
                with writer.condition:
                    self.assertEqual(writer.write("p" * MAX_BUFFER_BYTES), MAX_BUFFER_BYTES)
                    self.assertIsNone(writer.write("rejected console output"))
                    target = writer.write("r" * RESULT_RESERVE_BYTES, result=True)
                    self.assertEqual(target, MAX_BUFFER_BYTES + RESULT_RESERVE_BYTES)
                    self.assertIsNone(writer.write("x", result=True))
                self.assertTrue(await writer.drain(target))
            finally:
                await writer.close()

            self.assertEqual(str(writer.error), "stdout buffer limit reached")
            destination.seek(0)
            self.assertEqual(destination.read(MAX_BUFFER_BYTES), "p" * MAX_BUFFER_BYTES)
            self.assertEqual(destination.read(), "r" * RESULT_RESERVE_BYTES)

    async def test_slow_reader_makes_progress_over_the_normal_idle_window(self):
        offered = asyncio.Event()

        async def handler(socket, request):
            await notify(socket, LARGE_CONSOLE)
            await respond(socket, request)
            offered.set()

        async with captured_script(handler) as (child, reader):
            await asyncio.wait_for(offered.wait(), PROCESS_TIMEOUT)
            await wait_readable(reader.fileno())
            # Permit initial buffering, then free 32 KiB at a time. The total
            # read spans the idle window, with ample time between progress ticks.
            await asyncio.sleep(1.5)
            chunks = bytearray()
            while True:
                remaining = 32 * 1024
                while remaining:
                    await wait_readable(reader.fileno())
                    chunk = reader.read(remaining)
                    if not chunk:
                        break
                    chunks.extend(chunk)
                    remaining -= len(chunk)
                if remaining:
                    break
                await asyncio.sleep(0.3)
            _, stderr = await asyncio.wait_for(child.communicate(), PROCESS_TIMEOUT)

        self.assertEqual((child.returncode, stderr), (0, b""))
        self.assertEqual([json.loads(line) for line in chunks.splitlines()], [
            {"type": "console", "scope": "broadcast", "text": LARGE_CONSOLE},
            {"type": "result", "request_id": 1, "outcome": "completed"},
        ])

    async def test_reader_disappears_after_reply_during_drain(self):
        offered = asyncio.Event()
        close_reader = asyncio.Event()

        async def handler(socket, request):
            await notify(socket, LARGE_CONSOLE)
            await respond(socket, request)
            offered.set()
            await close_reader.wait()

        async with captured_script(handler) as (child, reader):
            try:
                await asyncio.wait_for(offered.wait(), PROCESS_TIMEOUT)
                await wait_readable(reader.fileno())
                first_bytes = reader.read(32)
                self.assertTrue(first_bytes.startswith(b'{"type": "console"'))
                reader.close()
            finally:
                close_reader.set()
            _, stderr = await asyncio.wait_for(child.communicate(), PROCESS_TIMEOUT)

        self.assertEqual(child.returncode, 1)
        self.assertIn(b"stdout closed; output may be incomplete", stderr)
        self.assertEqual(fallback_result(stderr), {
            "type": "result", "request_id": 1, "outcome": "completed", "output": "incomplete",
        })

    async def test_closed_peer_after_reply_preserves_known_result_and_discloses_partial_record(self):
        close_peer = asyncio.Event()

        async def handler(socket, request):
            await notify(socket, LARGE_CONSOLE)
            await respond(socket, request)
            await close_peer.wait()
            await socket.close()

        async with captured_script(handler) as (child, reader):
            try:
                await wait_readable(reader.fileno())
            finally:
                close_peer.set()
            _, stderr = await asyncio.wait_for(child.communicate(), PROCESS_TIMEOUT)
            stdout = reader.read()

        self.assertEqual(child.returncode, 1)
        self.assertTrue(stdout.startswith(b'{"type": "console"'))
        self.assertFalse(stdout.endswith(b"\n"))
        with self.assertRaises(json.JSONDecodeError):
            json.loads(stdout)
        self.assertIn(b"execution completed, but stdout drain timed out; output may be incomplete", stderr)
        self.assertEqual(fallback_result(stderr), {
            "type": "result", "request_id": 1, "outcome": "completed", "output": "incomplete",
        })

    async def test_rpc_deadline_preserves_unknown_result_during_blocked_drain(self):
        async def handler(socket, request):
            await notify(socket, LARGE_CONSOLE)

        async with captured_script(handler, "--timeout", "1") as (child, reader):
            await wait_readable(reader.fileno())
            _, stderr = await asyncio.wait_for(child.communicate(), PROCESS_TIMEOUT)
            stdout = reader.read()

        self.assertEqual(child.returncode, 6)
        self.assertFalse(stdout.endswith(b"\n"))
        self.assertIn(b"execution outcome unknown: Moonraker RPC timed out", stderr)
        self.assertIn(b"output may be incomplete", stderr)
        self.assertEqual(fallback_result(stderr), {
            "type": "result", "request_id": 1, "outcome": "unknown",
            "message": "Moonraker RPC timed out", "output": "incomplete",
        })

    async def test_signal_during_drain_preserves_confirmed_failure(self):
        message = "gcode was rejected: " + "x" * 4096

        async def handler(socket, request):
            await notify(socket, LARGE_CONSOLE)
            await reject(socket, request, 400, message)

        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signum=signum):
                async with captured_script(handler) as (child, reader):
                    await wait_readable(reader.fileno())
                    # This diagnostic is written after the CLI has classified the
                    # reply. The consumer keeps stdout blocked at the final drain.
                    diagnostic = await asyncio.wait_for(child.stderr.readline(), PROCESS_TIMEOUT)
                    self.assertEqual(diagnostic, f"klip: Moonraker RPC 400: {message}\n".encode())
                    child.send_signal(signum)
                    _, stderr = await asyncio.wait_for(child.communicate(), PROCESS_TIMEOUT)

                self.assertEqual(child.returncode, 128 + signum)
                self.assertEqual(fallback_result(stderr), {
                    "type": "result", "request_id": 1, "outcome": "failed", "rpc_code": 400,
                    "message": message[:1024], "message_truncated": True, "output": "incomplete",
                })
