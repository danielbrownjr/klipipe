import asyncio
import json
import os
import pty
import signal
import sys
import unittest
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from websockets.exceptions import ConnectionClosed

from .mock_moonraker import moonraker, notify, receive, respond


LARGE_CONSOLE = "x" * (256 * 1024)
PROCESS_TIMEOUT = 5


@contextmanager
def output_descriptors(terminal=False):
    reader, writer = pty.openpty() if terminal else os.pipe()
    try:
        yield reader, writer
    finally:
        os.close(writer)
        os.close(reader)


async def wait_readable(fd):
    loop = asyncio.get_running_loop()
    readable = asyncio.Event()
    loop.add_reader(fd, readable.set)
    try:
        await asyncio.wait_for(readable.wait(), PROCESS_TIMEOUT)
    finally:
        loop.remove_reader(fd)


@asynccontextmanager
async def installed_cli(url, *args, stdout=asyncio.subprocess.PIPE, merged=False):
    klip = Path(sys.executable).parent / "klip"
    environment = os.environ.copy()
    for key in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "PYTHONPATH"):
        environment.pop(key, None)
    process = await asyncio.create_subprocess_exec(
        klip, "--url", url, *args, stdin=asyncio.subprocess.DEVNULL, stdout=stdout,
        stderr=asyncio.subprocess.STDOUT if merged else asyncio.subprocess.PIPE,
        env=environment,
    )
    try:
        yield process
    finally:
        if process.returncode is None:
            process.kill()
            await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)


class BackpressureTests(unittest.IsolatedAsyncioTestCase):
    async def test_rpc_deadline_exits_while_stdout_pipe_is_unread(self):
        async def handler(socket):
            await receive(socket)
            await notify(socket, LARGE_CONSOLE)
            await socket.wait_closed()

        async with moonraker(handler) as url:
            with output_descriptors() as (reader, writer):
                async with installed_cli(url, "--timeout", "1", "STATUS", stdout=writer) as process:
                    await wait_readable(reader)
                    # Keep the read end open without consuming any output.
                    _, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
        self.assertEqual(process.returncode, 6)
        self.assertIn(b"execution outcome unknown", err)
        self.assertIn(b"timed out", err)

    async def test_interrupt_exits_while_stdout_pipe_is_unread(self):
        async def handler(socket):
            await receive(socket)
            await notify(socket, LARGE_CONSOLE)
            await socket.wait_closed()

        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=signum), output_descriptors() as (reader, writer):
                async with moonraker(handler) as url:
                    async with installed_cli(url, "STATUS", stdout=writer) as process:
                        await wait_readable(reader)
                        process.send_signal(signum)
                        _, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
                self.assertEqual(process.returncode, 128 + signum)
                self.assertIn(b"execution outcome unknown", err)

    async def test_interrupt_with_stderr_merged_into_unread_stdout(self):
        async def handler(socket):
            await receive(socket)
            await notify(socket, LARGE_CONSOLE)
            await socket.wait_closed()

        async with moonraker(handler) as url:
            with output_descriptors() as (reader, writer):
                async with installed_cli(url, "STATUS", stdout=writer, merged=True) as process:
                    await wait_readable(reader)
                    process.send_signal(signal.SIGTERM)
                    await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
        self.assertEqual(process.returncode, 143)

    async def test_healthy_pipe_preserves_console_and_result_order(self):
        async def handler(socket):
            request = await receive(socket)
            await notify(socket, LARGE_CONSOLE)
            await notify(socket, "second broadcast")
            await respond(socket, request)

        async with moonraker(handler) as url:
            async with installed_cli(url, "--json", "STATUS") as process:
                out, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
        self.assertEqual((process.returncode, err), (0, b""))
        events = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([event["type"] for event in events], ["console", "console", "result"])
        self.assertEqual([event["text"] for event in events[:2]], [LARGE_CONSOLE, "second broadcast"])
        self.assertEqual(events[2]["outcome"], "completed")

    async def test_confirmed_completion_survives_an_unread_stdout_pipe(self):
        async def handler(socket):
            request = await receive(socket)
            await notify(socket, LARGE_CONSOLE)
            await respond(socket, request)
            await socket.wait_closed()

        async with moonraker(handler) as url:
            with output_descriptors() as (reader, writer):
                async with installed_cli(url, "--json", "STATUS", stdout=writer) as process:
                    await wait_readable(reader)
                    _, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
        self.assertEqual(process.returncode, 1)
        self.assertIn(b"execution completed", err)
        self.assertNotIn(b"outcome unknown", err)

    async def test_follow_exits_on_peer_close_while_stdout_is_unread(self):
        disconnect = asyncio.Event()

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 17})
            await notify(socket, LARGE_CONSOLE)
            await disconnect.wait()
            await socket.close()

        async with moonraker(handler) as url:
            with output_descriptors() as (reader, writer):
                try:
                    async with installed_cli(url, "--follow", stdout=writer) as process:
                        await wait_readable(reader)
                        disconnect.set()
                        _, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
                finally:
                    disconnect.set()
        self.assertEqual(process.returncode, 3)
        self.assertIn(b"WebSocket", err)

    async def test_follow_exits_at_output_buffer_limit_with_stdout_unread(self):
        burst_offered = asyncio.Event()

        async def handler(socket):
            await respond(socket, await receive(socket), {"websocket_id": 17})
            try:
                for _ in range(24):
                    await notify(socket, LARGE_CONSOLE)
            except ConnectionClosed:
                return  # The client can hit its limit before the last batch.
            finally:
                burst_offered.set()
            await socket.wait_closed()

        async with moonraker(handler) as url:
            with output_descriptors() as (_, writer):
                async with installed_cli(url, "--follow", stdout=writer) as process:
                    await asyncio.wait_for(burst_offered.wait(), 2 * PROCESS_TIMEOUT)
                    # Bound cleanup separately from interpreter startup and burst delivery.
                    _, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT + 1)
        self.assertEqual(process.returncode, 1)
        self.assertIn(b"stdout buffer limit reached", err)

    async def test_pipe_and_terminal_keep_inherited_blocking_flags(self):
        for terminal in (False, True):
            for blocking in (False, True):
                finish = asyncio.Event()

                async def handler(socket):
                    request = await receive(socket)
                    await notify(socket, "broadcast")
                    await finish.wait()
                    await respond(socket, request)

                with self.subTest(terminal=terminal, blocking=blocking):
                    with output_descriptors(terminal) as (reader, writer):
                        os.set_blocking(writer, blocking)
                        async with moonraker(handler) as url:
                            try:
                                async with installed_cli(url, "STATUS", stdout=writer) as process:
                                    await wait_readable(reader)
                                    self.assertIsNone(process.returncode)
                                    self.assertEqual(os.get_blocking(writer), blocking)
                                    self.assertEqual(os.read(reader, 80).rstrip(b"\r\n"), b"broadcast")
                                    finish.set()
                                    _, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
                            finally:
                                finish.set()
                        self.assertEqual(os.get_blocking(writer), blocking)
                        self.assertEqual((process.returncode, err), (0, b""))
