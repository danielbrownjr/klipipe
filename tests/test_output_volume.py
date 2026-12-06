import asyncio
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager

from websockets.exceptions import ConnectionClosed

from .mock_moonraker import moonraker, notify, receive, respond
from .test_backpressure import installed_cli


BURST_RECORDS = tuple(f"broadcast-{index:04d} " + "." * 20 for index in range(3600))
DELAYED_RECORDS = tuple(f"delayed-{index:04d}:" + "." * 191 for index in range(1000))
OVERFLOW_RECORDS = tuple(f"overflow-{index}:" + "." * (256 * 1024) for index in range(48))
PROCESS_TIMEOUT = 8


@asynccontextmanager
async def console_exchange(records, *, ping_before_reply=False):
    trace = []
    response_sent = asyncio.Event()

    async def handler(socket):
        trace.append(("opened", socket.request.path))
        try:
            request = await receive(socket)
            trace.append((request["method"], request["params"]))
            for index, text in enumerate(records, 1):
                await notify(socket, text)
                if index % 512 == 0:
                    await asyncio.sleep(0)
            if ping_before_reply:
                pong = await socket.ping()
                await asyncio.wait_for(pong, PROCESS_TIMEOUT)
            await respond(socket, request)
            response_sent.set()
            async for message in socket:
                trace.append(("unexpected extra message", json.loads(message)))
        except ConnectionClosed:
            pass
        finally:
            trace.append(("closed", socket.close_code))

    async with moonraker(handler) as url:
        yield url, response_sent, trace


class OutputVolumeTests(unittest.IsolatedAsyncioTestCase):
    def assert_one_completed_exchange(self, trace):
        self.assertEqual(trace, [
            ("opened", "/websocket"),
            ("printer.gcode.script", {"script": "STATUS"}),
            ("closed", 1000),
        ])

    def assert_complete_output(self, data, records, *, json_mode):
        lines = data.decode("utf-8").splitlines()
        if json_mode:
            self.assertEqual(len(lines), len(records) + 1)
            decoded = [json.loads(line) for line in lines]
            self.assertEqual(decoded[:-1], [
                {"type": "console", "scope": "broadcast", "text": text} for text in records
            ])
            self.assertEqual(decoded[-1], {
                "type": "result", "request_id": 1, "outcome": "completed",
            })
        else:
            self.assertEqual(lines, list(records))
        self.assertTrue(data.endswith(b"\n"))

    async def test_fast_pipe_preserves_large_burst_in_both_formats(self):
        for json_mode in (False, True):
            with self.subTest(json_mode=json_mode):
                args = ("--json", "STATUS") if json_mode else ("STATUS",)
                async with console_exchange(BURST_RECORDS) as (url, _, trace):
                    async with installed_cli(url, *args) as process:
                        data, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
                self.assertEqual((process.returncode, err), (0, b""))
                self.assert_complete_output(data, BURST_RECORDS, json_mode=json_mode)
                self.assert_one_completed_exchange(trace)

    async def test_file_preserves_large_burst_in_both_formats(self):
        for json_mode in (False, True):
            with self.subTest(json_mode=json_mode), tempfile.TemporaryFile() as destination:
                args = ("--json", "STATUS") if json_mode else ("STATUS",)
                async with console_exchange(BURST_RECORDS) as (url, _, trace):
                    async with installed_cli(url, *args, stdout=destination) as process:
                        _, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
                self.assertEqual((process.returncode, err), (0, b""))
                destination.seek(0)
                self.assert_complete_output(destination.read(), BURST_RECORDS, json_mode=json_mode)
                self.assert_one_completed_exchange(trace)

    async def test_devnull_accepts_large_burst_in_both_formats(self):
        for json_mode in (False, True):
            with self.subTest(json_mode=json_mode):
                args = ("--json", "STATUS") if json_mode else ("STATUS",)
                async with console_exchange(BURST_RECORDS) as (url, _, trace):
                    async with installed_cli(url, *args, stdout=asyncio.subprocess.DEVNULL) as process:
                        _, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
                self.assertEqual((process.returncode, err), (0, b""))
                self.assert_one_completed_exchange(trace)

    async def read_output_after_delay(self, records, json_mode, delay, *, ping_before_reply=False):
        args = ("--json", "STATUS") if json_mode else ("STATUS",)
        reader_fd, writer_fd = os.pipe()
        with os.fdopen(reader_fd, "rb", buffering=0) as source:
            with os.fdopen(writer_fd, "wb", buffering=0) as destination:
                async with console_exchange(records, ping_before_reply=ping_before_reply) as (
                    url, response_sent, trace,
                ):
                    async with installed_cli(url, *args, stdout=destination) as process:
                        destination.close()
                        await asyncio.wait_for(response_sent.wait(), PROCESS_TIMEOUT)
                        await asyncio.sleep(delay)
                        reader = asyncio.StreamReader()
                        loop = asyncio.get_running_loop()
                        transport, _ = await loop.connect_read_pipe(
                            lambda: asyncio.StreamReaderProtocol(reader), source,
                        )
                        try:
                            data, (_, err) = await asyncio.wait_for(
                                asyncio.gather(reader.read(), process.communicate()), PROCESS_TIMEOUT,
                            )
                        finally:
                            transport.close()
        return process.returncode, data, err, trace

    async def delayed_output(self, json_mode):
        code, data, err, trace = await self.read_output_after_delay(DELAYED_RECORDS, json_mode, 2)
        self.assertEqual((code, err), (0, b""))
        self.assert_complete_output(data, DELAYED_RECORDS, json_mode=json_mode)
        self.assert_one_completed_exchange(trace)

    async def test_pipe_that_starts_reading_after_two_seconds(self):
        await asyncio.gather(self.delayed_output(False), self.delayed_output(True))

    async def test_overflow_preserves_admitted_prefix_and_marks_completed_result(self):
        code, data, err, trace = await self.read_output_after_delay(
            OVERFLOW_RECORDS, True, 0.25, ping_before_reply=True,
        )
        self.assertEqual(code, 1)
        self.assertIn(b"stdout buffer limit reached", err)
        events = [json.loads(line) for line in data.splitlines()]
        self.assertGreater(len(events), 1)
        console, result = events[:-1], events[-1]
        self.assertLess(len(console), len(OVERFLOW_RECORDS))
        self.assertEqual([event["type"] for event in console], ["console"] * len(console))
        self.assertEqual([event["text"] for event in console], list(OVERFLOW_RECORDS[:len(console)]))
        self.assertEqual((result["type"], result["request_id"], result["outcome"], result["output"]),
                         ("result", 1, "completed", "incomplete"))
        self.assert_one_completed_exchange(trace)

    async def test_closed_stdout_reports_known_json_outcome_on_stderr(self):
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb", buffering=0) as destination:
            async with console_exchange(("broadcast",)) as (url, _, trace):
                async with installed_cli(url, "--json", "STATUS", stdout=destination) as process:
                    _, err = await asyncio.wait_for(process.communicate(), PROCESS_TIMEOUT)
        self.assertEqual(process.returncode, 1)
        self.assertIn(b"stdout closed", err)
        results = [json.loads(line) for line in err.splitlines() if line.startswith(b"{")]
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual((result["type"], result["request_id"], result["outcome"], result["output"]),
                         ("result", 1, "completed", "incomplete"))
        self.assert_one_completed_exchange(trace)
