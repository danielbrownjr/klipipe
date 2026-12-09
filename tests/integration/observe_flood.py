"""Measure an installed klip against a synthetic Linux loopback response flood."""

import argparse
import array
import asyncio
import contextlib
import fcntl
import json
import os
import platform
import signal
import sys
import termios
import time
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed


TEXT_BYTES = 60_000
SAMPLE_SECONDS = 0.02
SIGNAL_AFTER_SECONDS = 3.0
CASE_TIMEOUT_SECONDS = 20
NOTIFICATION = json.dumps({
    "jsonrpc": "2.0", "method": "notify_gcode_response", "params": ["x" * TEXT_BYTES],
})
MODES = {
    "text": ("--observe", "--show-text"),
    "metadata": ("--observe",),
    "follow": ("--follow",),
}


class Peer:
    def __init__(self, mode):
        self.ready = asyncio.Event()
        self.mode = mode
        self.offered = None
        self.negotiated = None
        self.flood_started = None
        self.sent = 0
        self.requests = []

    async def flood(self, socket):
        try:
            while True:
                await socket.send(NOTIFICATION)
                self.sent += 1
                await asyncio.sleep(0)
        except ConnectionClosed:
            pass

    async def handle(self, socket):
        self.offered = socket.request.headers.get("Sec-WebSocket-Extensions")
        self.negotiated = socket.response.headers.get("Sec-WebSocket-Extensions")
        self.flood_started = time.monotonic()
        self.ready.set()
        sender = asyncio.create_task(self.flood(socket))
        try:
            async for raw in socket:
                request = json.loads(raw)
                self.requests.append((request["method"], request.get("params", {})))
                if self.mode == "follow":
                    assert request["method"] == "server.websocket.id", request
                    result = {"websocket_id": 7}
                else:
                    assert request["method"] == "server.gcode_store", request
                    assert request["params"] == {"count": 128}, request
                    result = {"gcode_store": []}
                await socket.send(json.dumps({
                    "jsonrpc": "2.0", "id": request["id"], "result": result,
                }))
        except ConnectionClosed:
            pass
        finally:
            sender.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sender


def rss(pid):
    try:
        fields = Path(f"/proc/{pid}/status").read_text().splitlines()
    except FileNotFoundError:
        return 0, 0
    values = {line.split(":")[0]: int(line.split()[1]) for line in fields
              if line.startswith(("VmRSS:", "VmHWM:"))}
    return values.get("VmRSS", 0), values.get("VmHWM", 0)


async def compare_output(stream):
    summary = {"lines": 0, "max_line_bytes": 0, "responses": 0, "messages_with_text": 0}
    async for line in stream:
        event = json.loads(line)
        summary["lines"] += 1
        summary["max_line_bytes"] = max(summary["max_line_bytes"], len(line))
        if event["type"] == "response_observed":
            summary["responses"] += 1
            summary["messages_with_text"] += "text" in event
            if "text" in event:
                assert len(event["text"]) <= 1024, event["text"]
    return summary


async def run_case(client, compression, mode, output, signum):
    peer = Peer(mode)
    output_summary = None
    pipesize = pipe_pending = None
    reached_deadline = False
    signal_at = None
    sampled_rss = sampled_high_water = 0
    with contextlib.ExitStack() as stack:
        if output == "unread":
            read_fd, write_fd = os.pipe()
            stack.callback(os.close, read_fd)
            writer = stack.enter_context(os.fdopen(write_fd, "wb", buffering=0))
            stdout = writer.fileno()
            pipesize = fcntl.fcntl(stdout, fcntl.F_GETPIPE_SZ)
        elif output == "capture":
            stdout = asyncio.subprocess.PIPE
        else:
            stdout = asyncio.subprocess.DEVNULL
        async with serve(
            peer.handle, "127.0.0.1", 0, compression=compression,
            close_timeout=1, ping_interval=None,
        ) as server:
            port = server.sockets[0].getsockname()[1]
            child = await asyncio.create_subprocess_exec(
                client, "--url", f"ws://127.0.0.1:{port}/websocket", *MODES[mode], "--json",
                env={"PATH": os.defpath, "LC_ALL": "C.UTF-8", "MOONRAKER_API_KEY": "synthetic-probe"},
                stdin=asyncio.subprocess.DEVNULL, stdout=stdout, stderr=asyncio.subprocess.PIPE,
            )
            try:
                if output == "unread":
                    writer.close()
                drain = asyncio.create_task(compare_output(child.stdout)) if output == "capture" else None
                await asyncio.wait_for(peer.ready.wait(), CASE_TIMEOUT_SECONDS)
                while child.returncode is None:
                    current, high_water = rss(child.pid)
                    sampled_rss = max(sampled_rss, current)
                    sampled_high_water = max(sampled_high_water, high_water)
                    now = time.monotonic()
                    elapsed = now - peer.flood_started
                    if signum and signal_at is None and elapsed >= SIGNAL_AFTER_SECONDS:
                        child.send_signal(signum)
                        signal_at = now
                    if elapsed >= CASE_TIMEOUT_SECONDS:
                        reached_deadline = True
                        child.kill()
                        break
                    await asyncio.sleep(SAMPLE_SECONDS)
                await child.wait()
                ended = time.monotonic()
                stderr = await child.stderr.read()
                if drain is not None:
                    output_summary = await drain
                if output == "unread":
                    pending = array.array("i", [0])
                    fcntl.ioctl(read_fd, termios.FIONREAD, pending, True)
                    pipe_pending = pending[0]
            finally:
                if child.returncode is None:
                    child.kill()
                    await child.wait()
    unique_requests = sorted({request[0] for request in peer.requests})
    return {
        "mode": mode, "output": output, "pipe_capacity_bytes": pipesize,
        "pipe_unread_bytes": pipe_pending,
        "server_compression": compression, "client_extension_offer": peer.offered,
        "negotiated_extensions": peer.negotiated, "notification_text_bytes": TEXT_BYTES,
        "notification_payload_bytes": len(NOTIFICATION), "notifications_sent": peer.sent,
        "signal": signum.name if signum else None, "signal_sent": signal_at is not None,
        "signal_latency_s": round(ended - signal_at, 3) if signal_at else None,
        "elapsed_s": round(ended - peer.flood_started, 3), "timed_out": reached_deadline,
        "exit_code": child.returncode, "peak_sampled_rss_kib": sampled_rss,
        "peak_sampled_high_water_kib": sampled_high_water,
        "rpc_methods": unique_requests, "rpc_calls": len(peer.requests),
        "stderr": stderr.decode("utf-8", errors="replace"), "captured_stdout": output_summary,
    }


async def main(args):
    compression = "deflate" if args.server_compression == "deflate" else None
    print(json.dumps({
        "utc_started": datetime.now(timezone.utc).isoformat(),
        "env": {"python": platform.python_version(), "websockets": version("websockets"),
                "machine": platform.machine(), "system": platform.system(),
                "cpu_affinity_count": len(os.sched_getaffinity(0)),
                "signal_at_s": SIGNAL_AFTER_SECONDS, "rss_sample_s": SAMPLE_SECONDS,
                "case_timeout_s": CASE_TIMEOUT_SECONDS},
    }), flush=True)
    cases = [
        ("text", "devnull", signal.SIGTERM),
        ("text", "devnull", signal.SIGINT),
        ("text", "unread", signal.SIGTERM),
        ("text", "unread", signal.SIGINT),
        ("text", "unread", None),
        ("metadata", "devnull", signal.SIGTERM),
        ("follow", "devnull", signal.SIGTERM),
        ("text", "capture", signal.SIGTERM),
        ("metadata", "capture", signal.SIGTERM),
    ]
    passed = True
    for mode, output, signum in cases:
        row = await run_case(args.client, compression, mode, output, signum)
        # Follow emits full 60KB records and may hit the stdout budget before
        # the scheduled signal with this workload, even when using /dev/null.
        early_follow_limit = mode == "follow" and not row["signal_sent"]
        expected = 128 + signum if signum and not early_follow_limit else 1
        method = "server.websocket.id" if mode == "follow" else "server.gcode_store"
        clean = (
            not row["timed_out"] and row["exit_code"] == expected
            and "Traceback" not in row["stderr"] and row["rpc_methods"] == [method]
        )
        if not signum or early_follow_limit:
            clean &= "stdout buffer limit reached" in row["stderr"]
        if output == "unread":
            clean &= 0 < row["pipe_unread_bytes"] <= row["pipe_capacity_bytes"]
        if args.max_rss_mib:
            clean &= 0 < row["peak_sampled_rss_kib"] <= args.max_rss_mib * 1024
        if args.max_signal_seconds and mode == "text" and output == "devnull":
            latency = row["signal_latency_s"]
            clean &= latency is not None and latency <= args.max_signal_seconds
        if args.require_no_negotiation:
            clean &= row["client_extension_offer"] is None and row["negotiated_extensions"] is None
        if output == "capture":
            captured = row["captured_stdout"]
            clean &= captured["responses"] > 0 and captured["max_line_bytes"] <= 2048
            expected_text = captured["responses"] if mode == "text" else 0
            clean &= captured["messages_with_text"] == expected_text
        print(json.dumps(row | {"passed": clean}), flush=True)
        passed &= clean
    print(json.dumps({"passed": passed, "utc_finished": datetime.now(timezone.utc).isoformat()}))
    return 0 if passed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("client", type=Path, help="path to an installed klip in a disposable environment")
    parser.add_argument("--server-compression", choices=("deflate", "none"), default="deflate")
    parser.add_argument("--require-no-negotiation", action="store_true")
    parser.add_argument("--max-rss-mib", type=float, help="optional local empirical guardrail")
    parser.add_argument("--max-signal-seconds", type=float,
                        help="optional local --show-text signal guardrail with stdout to /dev/null")
    arguments = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("this resource probe requires Linux /proc")
    sys.exit(asyncio.run(main(arguments)))
