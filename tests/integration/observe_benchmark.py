"""Measure a verified installed klip on disposable Linux loopback."""

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import re
import resource
import signal
import statistics
import sys
import time
import zipfile
from collections import deque
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from observe_flood import MODES, SAMPLE_SECONDS, rss


FRAME_LIMIT = 2**20
LIMIT = 128
TRIAL_S = 2.35
READY_S = 5.0
DRAIN_S = 5.0
CASES = {
    "idle-follow": ("follow",),
    "idle-metadata": ("metadata",),
    "idle-text": ("text",),
    "low-follow": ("follow",),
    "low-metadata": ("metadata",),
    "low-text": ("text",),
    "burst": ("text",),
    "slow": ("text",),
    "constrained": ("metadata",),
    "large": ("text",),
    "failure": ("metadata",),
    "concurrent": ("metadata", "text", "text"),
}


def dumps(value):
    return json.dumps(value, separators=(",", ":"))


def distribution(samples):
    values = sorted(samples)
    if not values:
        return None
    return {
        "n": len(values), "min": values[0], "p50": statistics.median(values),
        "p95": values[math.ceil(len(values) * 0.95) - 1], "max": values[-1],
    }


def wheel_identity(wheel):
    dist = metadata.distribution("klipipe")
    origin = json.loads(dist.read_text("direct_url.json") or "{}")
    if origin.get("url") != wheel.as_uri():
        raise ValueError("install the supplied wheel into this disposable environment first")
    package = Path(dist.locate_file("klipipe"))
    installed = {
        path.relative_to(package.parent).as_posix(): path.read_bytes()
        for path in package.rglob("*.py")
    }
    with zipfile.ZipFile(wheel) as archive:
        names = [name for name in archive.namelist() if name.startswith("klipipe/") and name.endswith(".py")]
        if len(names) != len(set(names)):
            raise ValueError("wheel has duplicate package modules")
        if not installed or installed != {name: archive.read(name) for name in names}:
            raise ValueError("installed Python modules differ from the wheel")
    return {
        "version": dist.version, "wheel_sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        "verified_python_modules": len(installed),
        "installed_python_module_sha256": {
            name: hashlib.sha256(installed[name]).hexdigest() for name in sorted(installed)
        },
    }


@contextmanager
def affinity(single_cpu):
    allowed = os.sched_getaffinity(0)
    if single_cpu:
        os.sched_setaffinity(0, {min(allowed)})
    try:
        yield len(os.sched_getaffinity(0))
    finally:
        if single_cpu:
            os.sched_setaffinity(0, allowed)


class Frontend:
    def __init__(self, mode):
        self.mode = mode
        self.ready = asyncio.Event()
        self.application = {"request": 0, "reply": 0, "notification": 0}
        self.calls = 0
        self.sent = []
        self.received = []
        self.commands = 0
        self.gaps = []
        self.output_bytes = 0
        self.invalid_output = False
        self.text_events = 0
        self.max_rss = 0
        self.max_hwm = 0
        self.samples = 0

    async def send(self, message):
        frame = dumps({"jsonrpc": "2.0", "method": "notify_gcode_response", "params": [message]})
        self.sent.append(time.monotonic())
        await self.socket.send(frame)
        self.application["notification"] += len(frame)

    async def read(self, *, paced):
        if paced:
            # Permit an actual pipe backlog. The subprocess stream's pause
            # threshold is reduced separately rather than pre-draining the pipe.
            await asyncio.sleep(0.40)
        while True:
            try:
                line = await self.process.stdout.readline()
            except ValueError:
                # StreamReader discards an over-limit line. Keep draining so
                # a malformed record cannot make process cleanup block.
                self.invalid_output = True
                continue
            if not line:
                return
            received = time.monotonic()
            self.output_bytes += len(line)
            try:
                event = json.loads(line)
            except ValueError:
                self.invalid_output = True
                continue
            kind = event.get("type") if isinstance(event, dict) else None
            if kind in ("console", "response_observed"):
                self.received.append(received)
                self.text_events += "text" in event
            elif kind == "command_observed":
                self.commands += 1
            elif kind == "observation_gap":
                self.gaps.append((event.get("reason"), event.get("action")))
            elif kind != "observation_start":
                self.invalid_output = True
            if paced:
                await asyncio.sleep(0.005)

    async def sample(self):
        while self.process.returncode is None:
            current, high = rss(self.process.pid)
            self.max_rss = max(self.max_rss, current)
            self.max_hwm = max(self.max_hwm, high)
            self.samples += 1
            await asyncio.sleep(SAMPLE_SECONDS)

    @asynccontextmanager
    async def start(self, client, port, *, paced):
        self.process = await asyncio.create_subprocess_exec(
            client, "--url", f"ws://127.0.0.1:{port}/websocket", *MODES[self.mode], "--json",
            env={"PATH": os.defpath, "LC_ALL": "C.UTF-8"}, limit=2048 if paced else 2 * FRAME_LIMIT,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        stdout = asyncio.create_task(self.read(paced=paced))
        stderr = asyncio.create_task(self.process.stderr.read())
        sampler = asyncio.create_task(self.sample())
        try:
            yield
            await asyncio.wait_for(self.process.wait(), DRAIN_S)
            await asyncio.wait_for(asyncio.shield(stdout), DRAIN_S)
            errors = await stderr
            self.stderr_bytes = len(errors)
            self.clean_diagnostic = b"Traceback" not in errors
            self.frame_diagnostic = b"incoming Moonraker WebSocket message exceeded" in errors
        finally:
            if self.process.returncode is None:
                self.process.kill()
                await self.process.wait()
            await asyncio.gather(stdout, stderr, sampler, return_exceptions=True)

    def stats(self, received_count):
        # Metadata deliberately omits content. Pair ordered stores from one
        # peer only when the observed count matches the known eligible count.
        lag = []
        if len(self.received) == received_count:
            lag = [1000 * (received - sent) for sent, received in zip(self.sent, self.received)]
        return {
            "mode": self.mode, "exit": self.process.returncode, "calls": self.calls,
            "application_bytes": self.application, "stdout_bytes": self.output_bytes,
            "stderr_bytes": self.stderr_bytes, "response_lines": len(self.received),
            "command_lines": self.commands, "text_lines": self.text_events, "gaps": self.gaps,
            "sampled_rss_kib": self.max_rss, "sampled_high_water_kib": self.max_hwm,
            "rss_samples": self.samples, "response_lag_ms": lag,
        }


class Peer:
    def __init__(self, frontends):
        self.frontends = deque(frontends)
        self.connections = 0
        self.errors = []
        self.next_row = 0
        self.history = deque(maxlen=LIMIT)
        for _ in range(LIMIT):
            self.record("initial window")

    def record(self, message):
        self.history.append({
            "type": "command", "time": 1_700_000_000 + self.next_row, "message": message,
        })
        self.next_row += 1

    async def handle(self, socket):
        self.connections += 1
        if not self.frontends:
            self.errors.append("unexpected extra connection")
            return
        end = self.frontends.popleft()
        end.socket = socket
        try:
            async for raw in socket:
                end.application["request"] += len(raw.encode())
                request = json.loads(raw)
                expected = "server.websocket.id" if end.mode == "follow" else "server.gcode_store"
                params = {} if end.mode == "follow" else {"count": LIMIT}
                if request["method"] != expected or request.get("params", {}) != params:
                    self.errors.append("unexpected method or request parameters")
                    return
                end.calls += 1
                result = {"websocket_id": 7} if end.mode == "follow" else {"gcode_store": list(self.history)}
                reply = dumps({"jsonrpc": "2.0", "id": request["id"], "result": result})
                await socket.send(reply)
                end.application["reply"] += len(reply)
                end.ready.set()
        except ConnectionClosed:
            pass


def notification_size(text_length):
    return len(dumps({
        "jsonrpc": "2.0", "method": "notify_gcode_response", "params": ["x" * text_length],
    }))


async def workload(name, peer, frontends):
    await asyncio.sleep(0.10)
    if name == "failure":
        await frontends[0].socket.close(code=1012, reason="synthetic service restart")
        return 0
    if name == "large":
        end = frontends[0]
        fixed_size = notification_size(0)
        await end.send("x" * (FRAME_LIMIT - fixed_size))
        await asyncio.sleep(0.10)
        await end.send("x" * (FRAME_LIMIT + 1 - fixed_size))
        return 1
    if name.startswith("idle"):
        return 0
    if name == "burst":
        count, size, period = 384, 220, 0
    elif name == "slow":
        count, size, period = 160, 4096, 0
    else:
        count, size, period = 12, 220, 0.085
    for index in range(count):
        message = f"{index:04d} " + "x" * size
        peer.record(message)
        for frontend in frontends:
            await frontend.send(message)
        if period:
            await asyncio.sleep(period)
    return count


def verdict(case, peer, frontends, expected_count):
    expected_exit = 3 if case in {"large", "failure"} else 143
    expected_commands = 0 if case in {"burst", "slow", "large", "failure"} else expected_count
    expected_gaps = []
    if case in {"large", "failure"}:
        expected_gaps = [("transport_lost", "terminate")]
    elif case in {"burst", "slow"}:
        expected_gaps = [("history_no_overlap", "new_baseline")]
    checks = {
        "peer_requests": not peer.errors and peer.connections == len(frontends),
        "expected_exit": all(end.process.returncode == expected_exit for end in frontends),
        "output_integrity": not any(end.invalid_output for end in frontends),
        "response_count": all(len(end.received) == expected_count for end in frontends),
        "command_count": all(end.commands == (0 if end.mode == "follow" else expected_commands)
                             for end in frontends),
        "no_traceback": all(end.clean_diagnostic for end in frontends),
        "frame_limit": case != "large" or frontends[0].frame_diagnostic,
        "text_policy": all(end.text_events == (0 if end.mode == "metadata" else expected_count)
                           for end in frontends),
        "expected_gaps": all(end.gaps == expected_gaps for end in frontends),
    }
    return checks


def child_cpu_time():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


async def run_case(client, case, repetition):
    frontends = [Frontend(mode) for mode in CASES[case]]
    peer = Peer(frontends)
    started_cpu, started_client = time.process_time(), child_cpu_time()
    started = time.monotonic()
    with affinity(case == "constrained") as cpu_count:
        async with serve(peer.handle, "127.0.0.1", 0, compression=None,
                         close_timeout=1, ping_interval=None) as server, AsyncExitStack() as stack:
            port = server.sockets[0].getsockname()[1]
            for frontend in frontends:
                await stack.enter_async_context(frontend.start(client, port, paced=case == "slow"))
                await asyncio.wait_for(frontend.ready.wait(), READY_S)
            active = time.monotonic()
            received_count = await asyncio.wait_for(workload(case, peer, frontends), DRAIN_S)
            if case not in {"large", "failure"}:
                await asyncio.sleep(max(0.0, active + TRIAL_S - time.monotonic()))
                for frontend in frontends:
                    frontend.process.send_signal(signal.SIGTERM)
    checks = verdict(case, peer, frontends, received_count)
    return {
        "record": "trial", "case": case, "repeat": repetition, "passed": all(checks.values()),
        "checks": checks, "logical_cpus": cpu_count, "elapsed_s": time.monotonic() - started,
        "client_cpu_ms": (child_cpu_time() - started_client) * 1000,
        "harness_cpu_ms": (time.process_time() - started_cpu) * 1000,
        "clients": [frontend.stats(received_count) for frontend in frontends],
    }


def summarize(case, rows):
    clients = [client for row in rows for client in row.get("clients", ())]
    return {
        "record": "summary", "case": case, "attempts": len(rows),
        "passed": sum(row["passed"] for row in rows),
        **{key: distribution([row[key] for row in rows if key in row])
           for key in ("elapsed_s", "client_cpu_ms", "harness_cpu_ms")},
        "process_peak_rss_kib": distribution([client["sampled_rss_kib"] for client in clients]),
        "local_response_lag_ms": distribution([lag for client in clients for lag in client["response_lag_ms"]]),
        "application_bytes": {
            kind: distribution([sum(client["application_bytes"][kind] for client in row["clients"])
                                for row in rows if "clients" in row])
            for kind in ("request", "reply", "notification")
        },
    }


async def main(args, identity):
    print(dumps({
        "record": "configuration", "started_utc": datetime.now(timezone.utc).isoformat(),
        "wheel": identity, "operator_reported_source_revision": args.source_revision,
        "system": platform.system(),
        "machine": platform.machine(), "python": platform.python_version(),
        "websockets": metadata.version("websockets"), "sample_period_s": SAMPLE_SECONDS,
        "active_period_s": TRIAL_S, "requested_repetitions": args.repeat,
    }), flush=True)
    passed = True
    client = Path(sys.executable).with_name("klip")
    for case in args.case or CASES:
        rows = []
        for repeat in range(1, args.repeat + 1):
            try:
                row = await run_case(client, case, repeat)
            except (OSError, TimeoutError, ValueError, ConnectionClosed, RuntimeError) as exc:
                # Preserve the attempt without serializing paths, process
                # environments or untrusted payloads from an exception.
                row = {"record": "trial", "case": case, "repeat": repeat,
                       "passed": False, "fixture_error": type(exc).__name__}
            rows.append(row)
            passed &= row["passed"]
            print(dumps(row), flush=True)
        print(dumps(summarize(case, rows)), flush=True)
    print(dumps({"record": "finish", "finished_utc": datetime.now(timezone.utc).isoformat(),
                 "passed": passed}), flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True, help="wheel installed in this interpreter's environment")
    parser.add_argument("--source-revision", required=True, help="operator-reported full source SHA for the wheel")
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--case", action="append", choices=CASES, help="repeat to run a subset")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("this benchmark requires Linux /proc and local CPU affinity")
    if not re.fullmatch(r"[0-9a-f]{40}", args.source_revision):
        parser.error("--source-revision requires a full SHA-1")
    try:
        identity = wheel_identity(args.wheel.resolve(strict=True))
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.error(str(error))
    sys.exit(asyncio.run(main(args, identity)))
