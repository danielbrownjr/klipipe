"""Measure a slow pipe reader without assuming identical host pipe geometry."""

import asyncio
import json
import os

from tests.mock_moonraker import notify, respond
from tests.test_backpressure import LARGE_CONSOLE, wait_readable
from tests.test_drain_boundaries import captured_script

READ_BYTES = 1024
READ_INTERVAL_S = 0.4
PROBE_MAX_S = 16


async def measure():
    offered = asyncio.Event()

    async def handler(socket, request):
        await notify(socket, LARGE_CONSOLE)
        await respond(socket, request)
        offered.set()

    async with captured_script(handler) as (child, reader):
        await asyncio.wait_for(offered.wait(), PROBE_MAX_S)
        pipe_buf = os.fpathconf(reader.fileno(), "PC_PIPE_BUF")
        loop = asyncio.get_running_loop()
        started = loop.time()
        samples = []
        done = asyncio.create_task(child.communicate())
        try:
            while not done.done() and loop.time() - started < PROBE_MAX_S:
                await wait_readable(reader.fileno())
                if done.done():
                    break
                data = reader.read(READ_BYTES)
                if not data:
                    break
                samples.append({"at_s": round(loop.time() - started, 3), "bytes": len(data)})
                await asyncio.wait((done,), timeout=READ_INTERVAL_S)
            _, stderr = await asyncio.wait_for(done, 1)
        finally:
            if not done.done():
                done.cancel()
                await asyncio.gather(done, return_exceptions=True)

        tail = reader.read()
        fallback = [
            json.loads(line)
            for line in stderr.splitlines()
            if line.startswith(b"{")
        ]
        return {
            "elapsed_s": round(loop.time() - started, 3),
            "read_interval_s": READ_INTERVAL_S,
            "read_limit_bytes": READ_BYTES,
            "pipe_buf_bytes": pipe_buf,
            "reads_while_running": samples,
            "bytes_after_exit": len(tail),
            "tail_ends_in_newline": tail.endswith(b"\n"),
            "exit_status": child.returncode,
            "reported_drain_timeout": b"stdout drain timed out" in stderr,
            "result_fallback": fallback,
        }


if __name__ == "__main__":
    print(json.dumps(asyncio.run(measure()), indent=2))
