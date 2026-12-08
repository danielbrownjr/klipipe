"""Qualify the installed observation CLI inside run-upstream.sh's private simulator."""

import asyncio
import json
import math
import os
import signal
import stat
import statistics
import sys
import time
import urllib.request
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

import upstream_probe as fixture


LIMIT = 128
SAMPLES = 24
PHASES = (0.10, 0.45, 0.79)
SUBMISSION_PERIOD = 0.37
IDLE_SECONDS = 4.25


@dataclass
class Poll:
    sent: float
    request_bytes: int
    received: float = 0.0
    forwarded: float = 0.0
    response_bytes: int = 0


class Relay:
    """Forward the real Moonraker WebSocket and measure only uncompressed payloads."""

    def __init__(self, mode, *, delay=0.0):
        self.mode = mode
        self.delay = delay
        self.methods = []
        self.polls = []
        self.pending = {}
        self.request_bytes = 0
        self.response_bytes = 0
        self.errors = []
        self.reply_held = asyncio.Event()
        self.connections = 0

    async def to_moonraker(self, client, upstream):
        async for raw in client:
            assert isinstance(raw, str), raw
            frame = json.loads(raw)
            size = len(raw.encode())
            self.request_bytes += size
            method = frame["method"]
            self.methods.append(method)
            if self.mode == "follow":
                assert method == "server.websocket.id" and len(self.methods) == 1, frame
            else:
                assert method == "server.gcode_store" and frame["params"] == {"count": LIMIT}, frame
                assert not self.pending, "Overlapping history requests"
                poll = Poll(time.monotonic(), size)
                self.polls.append(poll)
                self.pending[frame["id"]] = poll
            await upstream.send(raw)

    async def to_client(self, upstream, client, group):
        async for raw in upstream:
            received = time.monotonic()
            frame = json.loads(raw)
            size = len(raw.encode())
            self.response_bytes += size
            poll = self.pending.get(frame.get("id"))
            if poll is None:
                await client.send(raw)
                continue
            result = frame.get("result", {}).get("gcode_store")
            assert isinstance(result, list) and len(result) <= LIMIT, frame
            poll.received = received
            poll.response_bytes = size
            if self.delay and len(self.polls) == 2:
                self.reply_held.set()
                group.create_task(self.forward_result(client, raw, frame["id"], self.delay))
            else:
                await self.forward_result(client, raw, frame["id"], 0.0)

    async def forward_result(self, client, raw, identifier, delay):
        await asyncio.sleep(delay)
        poll = self.pending.pop(identifier)
        poll.forwarded = time.monotonic()
        await client.send(raw)

    async def handle(self, client):
        try:
            self.connections += 1
            assert self.connections == 1, "Unexpected observer reconnection"
            async with connect(fixture.WS, proxy=None, compression=None, close_timeout=1) as upstream:
                async with asyncio.TaskGroup() as group:
                    outgoing = group.create_task(self.to_moonraker(client, upstream))
                    incoming = group.create_task(self.to_client(upstream, client, group))
                    await asyncio.wait((outgoing, incoming), return_when=asyncio.FIRST_COMPLETED)
                    outgoing.cancel()
                    incoming.cancel()
        except* ConnectionClosed:
            pass
        except* Exception as exc:
            self.errors.append(exc)


class Command:
    def __init__(self, process):
        self.process = process
        self.events = []
        self.output = asyncio.create_task(self.read())
        self.diagnostics = asyncio.create_task(process.stderr.read())

    async def read(self):
        while line := await self.process.stdout.readline():
            self.events.append((time.monotonic(), json.loads(line)))

    async def wait_for(self, predicate, description, seconds=6):
        try:
            async with asyncio.timeout(seconds):
                while True:
                    for received, event in self.events:
                        if predicate(event):
                            return received, event
                    if self.output.done():
                        await self.output
                        break
                    await asyncio.sleep(0.015)
        except TimeoutError:
            pass
        errors = self.diagnostics.result() if self.diagnostics.done() else b""
        raise AssertionError((description, self.process.returncode, self.events[-12:], errors))

    async def finish(self, expected, *, signum=None, seconds=7):
        async with asyncio.timeout(seconds):
            if signum is not None:
                self.process.send_signal(signum)
            status = await self.process.wait()
            await self.output
            errors = (await self.diagnostics).decode()
        assert status == expected, (status, expected, errors, self.events)
        return errors

    def typed(self, event_type):
        return [(when, event) for when, event in self.events if event["type"] == event_type]


@asynccontextmanager
async def observe(*, mode="observe", text=True, delay=0.0):
    relay = Relay(mode, delay=delay)
    async with serve(relay.handle, "127.0.0.1", 0, compression=None, close_timeout=1) as server:
        port = server.sockets[0].getsockname()[1]
        args = [f"--{mode}", "--json", "--url", f"ws://127.0.0.1:{port}/websocket"]
        if mode == "observe" and text:
            args.append("--show-text")
        process = await asyncio.create_subprocess_exec(
            fixture.CLI, *args, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        command = Command(process)
        try:
            yield command, relay
        finally:
            await fixture.stop(process)
            await command.output
            await command.diagnostics
    if relay.errors:
        raise AssertionError("Read-only measurement relay failed") from relay.errors[0]


async def start(command, relay):
    _, event = await command.wait_for(lambda event: event["type"] == "observation_start", "observation start")
    assert event["schema_version"] == 1 and event["mode"] == "best_effort", event
    assert event["poll_interval_s"] == 1 and event["history_limit"] == LIMIT, event
    assert relay.polls and relay.polls[0].forwarded
    return relay.polls[0].forwarded


class Submitter:
    def __init__(self, socket):
        self.socket = socket
        self.request_id = 0

    async def call(self, method, params):
        self.request_id += 1
        identifier = self.request_id
        async with asyncio.timeout(8):
            await self.socket.send(json.dumps({
                "jsonrpc": "2.0", "id": identifier, "method": method, "params": params,
            }))
            async for raw in self.socket:
                frame = json.loads(raw)
                if frame.get("id") == identifier:
                    return frame
        raise AssertionError("Independent submitter disconnected")

    async def script(self, script):
        return await self.call("printer.gcode.script", {"script": script})


def print_metrics(name, relay, elapsed):
    polls = [poll for poll in relay.polls if poll.received]
    payloads = [poll.response_bytes for poll in polls]
    rtt = [(poll.received - poll.sent) * 1000 for poll in polls]
    payload_summary = [min(payloads), round(statistics.mean(payloads), 1), max(payloads)] if payloads else []
    rtt_summary = [round(min(rtt), 3), round(statistics.median(rtt), 3), round(max(rtt), 3)] if rtt else []
    print(json.dumps({
        "case": name, "elapsed_s": round(elapsed, 3), "history_requests": len(relay.polls),
        "client_payload_bytes": relay.request_bytes, "server_payload_bytes": relay.response_bytes,
        "history_request_payload_bytes": sum(poll.request_bytes for poll in relay.polls),
        "history_reply_payload_bytes": sum(payloads), "history_reply_bytes_min_mean_max": payload_summary,
        "upstream_rtt_ms_min_median_max": rtt_summary,
    }), flush=True)


def process_usage(pid):
    process = Path("/proc") / str(pid)
    stat = (process / "stat").read_text()
    fields = stat.rsplit(")", 1)[1].split()
    status = (process / "status").read_text()
    rss = next(int(line.split()[1]) for line in status.splitlines() if line.startswith("VmRSS:"))
    return int(fields[11]) + int(fields[12]), rss


def moonraker_pid():
    for proc in Path("/proc").iterdir():
        if proc.name.isdecimal():
            try:
                argv = (proc / "cmdline").read_bytes().split(b"\0")
            except FileNotFoundError:
                continue
            if argv[:3] == [os.fsencode(fixture.ROOT / "moonraker-env/bin/python"), b"-m", b"moonraker"]:
                return int(proc.name)
    raise AssertionError("Private Moonraker process not found")


@asynccontextmanager
async def measure_resources(command, name):
    pids = {"cli": command.process.pid, "moonraker": moonraker_pid()}
    masks = {process: sorted(os.sched_getaffinity(pid)) for process, pid in {"probe": 0, **pids}.items()}
    expected_cpu = os.environ.get("KLIPIPE_BENCH_CPU")
    if expected_cpu is not None:
        assert all(mask == [int(expected_cpu)] for mask in masks.values()), masks
    initial = {process: process_usage(pid) for process, pid in pids.items()}
    peak = {process: rss for process, (_, rss) in initial.items()}
    began = time.monotonic()
    done = asyncio.Event()

    async def collect():
        while True:
            current = {process: process_usage(pid) for process, pid in pids.items()}
            for process, (_, rss) in current.items():
                peak[process] = max(peak[process], rss)
            if done.is_set():
                return current
            try:
                await asyncio.wait_for(done.wait(), 0.1)
            except TimeoutError:
                pass

    sampler = asyncio.create_task(collect())
    try:
        yield
    except BaseException:
        sampler.cancel()
        await asyncio.gather(sampler, return_exceptions=True)
        raise
    done.set()
    final = await sampler
    print(json.dumps({
        "case": f"{name}-resources", "elapsed_s": round(time.monotonic() - began, 3),
        "tick_hz": os.sysconf("SC_CLK_TCK"),
        "cpu_ticks": {process: final[process][0] - initial[process][0] for process in pids},
        "peak_rss_kib": peak, "cpu_affinity": masks,
    }), flush=True)


async def idle(mode):
    async with observe(mode=mode, text=False) as (command, relay):
        if mode == "observe":
            await start(command, relay)
        else:
            async with asyncio.timeout(5):
                while not relay.methods or not relay.response_bytes:
                    await asyncio.sleep(0.01)
        began = time.monotonic()
        async with measure_resources(command, f"idle-{mode}"):
            await asyncio.sleep(IDLE_SECONDS)
        elapsed = time.monotonic() - began
        await command.finish(143, signum=signal.SIGTERM)
        if mode == "observe":
            assert len(relay.polls) >= 4 and not command.typed("command_observed"), command.events
        print_metrics(f"idle-{mode}", relay, elapsed)


async def performance(submitter, index, phase):
    async with observe() as (command, relay):
        began = await start(command, relay)
        submitted = {}
        async with measure_resources(command, f"profile-{index}"):
            for step in range(SAMPLES):
                deadline = began + phase + step * SUBMISSION_PERIOD
                await asyncio.sleep(max(0, deadline - time.monotonic()))
                script = f"RESPOND MSG=observe-profile-{index}-{step:02d}"
                submitted[script] = time.monotonic()
                assert "result" in await submitter.script(script), script
            await command.wait_for(lambda event: event.get("text") == script
                                   and event["type"] == "command_observed", script)
        await command.finish(143, signum=signal.SIGTERM)
        commands = command.typed("command_observed")
        assert [event["text"] for _, event in commands] == list(submitted), commands
        assert len(command.typed("response_observed")) == SAMPLES, command.events
        assert not command.typed("observation_gap"), command.events
        lags = sorted(received - submitted[event["text"]] for received, event in commands)
        p95 = lags[math.ceil(0.95 * len(lags)) - 1]
        print(json.dumps({
            "case": f"profile-{index}", "samples": len(lags), "initial_phase_s": phase,
            "submission_period_s": SUBMISSION_PERIOD, "nearest_rank_p95_ms": round(p95 * 1000, 3),
            "min_ms": round(lags[0] * 1000, 3), "max_ms": round(lags[-1] * 1000, 3),
        }), flush=True)
        print_metrics(f"profile-{index}-traffic", relay, time.monotonic() - began)
        assert p95 < 1.5, lags


def http_script(script):
    request = urllib.request.Request(
        f"http://{fixture.HOST}/printer/gcode/script", data=json.dumps({"script": script}).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


async def ingress(submitter, directory):
    http = "RESPOND MSG=observe-http"
    silent = "M220 S97"
    multiline = "RESPOND MSG=observe-line-one\nRESPOND MSG=observe-line-two"
    failed = "RESPOND MSG=observe-before-failure\nSET_GCODE_OFFSET Z=bad"
    rendered_multiline = multiline.replace("\n", r"\n")
    rendered_failed = failed.replace("\n", r"\n")
    async with observe() as (command, relay):
        await start(command, relay)
        assert "result" in await asyncio.to_thread(http_script, http)
        for script in (silent, silent, multiline):
            assert "result" in await submitter.script(script), script
        assert "error" in await submitter.script(failed)
        port = directory / "comms/gcode-pty"
        assert port.resolve(strict=True).parent == Path("/dev/pts"), port
        assert stat.S_ISCHR(port.stat().st_mode), port
        descriptor = os.open(port, os.O_WRONLY | os.O_NONBLOCK | os.O_NOCTTY)
        try:
            os.write(descriptor, b"RESPOND MSG=observe-private-pty\n")
        finally:
            os.close(descriptor)
        async with connect(f"ws://{fixture.HOST}/klippysocket", proxy=None) as bridge:
            await bridge.send(json.dumps({
                "method": "gcode/script", "params": {"script": "RESPOND MSG=observe-bridge"}, "id": 1,
            }))
            assert "result" in json.loads(await asyncio.wait_for(bridge.recv(), 5))
        await command.wait_for(lambda event: event["type"] == "command_observed"
                               and event.get("text") == rendered_failed, "failed script was stored")
        await expect_response(command, "observe-private-pty")
        await expect_response(command, "observe-bridge")
        await command.finish(143, signum=signal.SIGTERM)
        assert [event["text"] for _, event in command.typed("command_observed")] == [
            http, silent, silent, rendered_multiline, rendered_failed,
        ], command.events
        assert not command.typed("observation_gap") and not command.typed("result"), command.events
    print("PASS: HTTP, duplicate silent, multiline and failed submissions; private PTY and bridge emit responses only")


async def expect_response(command, marker):
    return await command.wait_for(
        lambda event: event["type"] == "response_observed" and event.get("text") == f"echo: {marker}", marker,
    )


async def concurrent_and_interrupted(submitter):
    holder = "RESPOND MSG=observe-held\nG4 P2200\nM400\nRESPOND MSG=observe-released"
    queued = "RESPOND MSG=observe-queued"
    interrupted = "RESPOND MSG=observe-interrupted-early\nG4 P900\nM400\nRESPOND MSG=observe-interrupted-late"
    async with observe() as (command, relay):
        await start(command, relay)
        async with asyncio.TaskGroup() as group:
            holding = group.create_task(submitter.script(holder))
            await expect_response(command, "observe-held")
            waiting = group.create_task(asyncio.to_thread(http_script, queued))
            await command.wait_for(lambda event: event["type"] == "command_observed" and event.get("text") == queued,
                                   "retained queued script", seconds=1.8)
            assert not holding.done() and not waiting.done(), command.events
        assert "result" in holding.result() and "result" in waiting.result()
        await expect_response(command, "observe-released")
        await expect_response(command, "observe-queued")
        async with connect(fixture.WS, proxy=None) as peer:
            await peer.send(json.dumps({
                "jsonrpc": "2.0", "method": "printer.gcode.script", "id": 1,
                "params": {"script": interrupted},
            }))
            await expect_response(command, "observe-interrupted-early")
            await peer.close()
        await expect_response(command, "observe-interrupted-late")
        await command.wait_for(lambda event: event["type"] == "command_observed"
                               and event.get("text") == interrupted.replace("\n", r"\n"), "retained interrupted script")
        await command.finish(143, signum=signal.SIGTERM)
        commands = [event["text"] for _, event in command.typed("command_observed")]
        assert commands == [script.replace("\n", r"\n") for script in (holder, queued, interrupted)], commands
        assert not command.typed("result") and not command.typed("observation_gap"), command.events
    print("PASS: a queued script is observed before either RPC completes; interrupted submitter still has one retained script and live output")


async def slow_and_metadata(submitter):
    async with observe(text=False, delay=1.25) as (command, relay):
        first = await start(command, relay)
        await asyncio.wait_for(relay.reply_held.wait(), 5)
        assert "result" in await submitter.script("RESPOND MSG=observe-held-poll-secret-marker")
        response_time, _ = await command.wait_for(lambda event: event["type"] == "response_observed", "live metadata")
        await command.wait_for(lambda event: event["type"] == "command_observed", "history metadata")
        await command.finish(143, signum=signal.SIGTERM)
        first_poll, held, following = relay.polls[:3]
        assert response_time < held.forwarded < following.sent, (response_time, relay.polls)
        assert following.sent - held.sent >= 1.8 and held.sent - first_poll.sent >= 0.9, relay.polls
        assert all("text" not in event for _, event in command.events), command.events
        print_metrics("delayed-history", relay, time.monotonic() - first)
    print("PASS: delayed history yields to live metadata; no overlapping reads or immediate catch-up")


async def rollover(submitter):
    async with observe() as (command, relay):
        await start(command, relay)
        script = "\n".join(f"RESPOND MSG=observe-overflow-{index:03d}" for index in range(LIMIT + 28))
        assert "result" in await submitter.script(script)
        _, gap = await command.wait_for(lambda event: event["type"] == "observation_gap", "rollover discontinuity")
        assert (gap["reason"], gap["missing"], gap["action"]) == ("history_no_overlap", None, "new_baseline"), gap
        marker = "RESPOND MSG=observe-after-rollover"
        assert "result" in await submitter.script(marker)
        await command.wait_for(lambda event: event["type"] == "command_observed" and event.get("text") == marker,
                               "observation after rollover")
        await command.finish(143, signum=signal.SIGTERM)
        assert [event["text"] for _, event in command.typed("command_observed")] == [marker], command.events
        assert len(command.typed("response_observed")) == LIMIT + 29, command.events
    print("PASS: retained window rollover reports unknown gap, then resumes without replay")


async def klippy_restart(submitter, directory):
    async with observe() as (command, relay):
        await start(command, relay)
        moonraker_log = directory / "logs/moonraker-stderr.log"
        ready = moonraker_log.read_text().count("Klippy ready")
        assert "result" in await submitter.script("RESTART")
        await fixture.wait_until(lambda: moonraker_log.read_text().count("Klippy ready") > ready,
                                 10, "Klippy did not return after an isolated RESTART")
        marker = "RESPOND MSG=observe-after-klippy-restart"
        assert "result" in await submitter.script(marker)
        await command.wait_for(lambda event: event["type"] == "command_observed" and event.get("text") == marker,
                               "same observer after Klippy restart")
        await command.finish(143, signum=signal.SIGTERM)
        assert [event["text"] for _, event in command.typed("command_observed")] == ["RESTART", marker], command.events
        assert not command.typed("observation_gap"), command.events
    print("PASS: isolated Klippy restart leaves Moonraker observation session and its retained history continuous")


async def main():
    async with fixture.stack("observe"):
        async with connect(fixture.WS, proxy=None) as socket:
            submitter = Submitter(socket)
            preload = "\n".join(f"RESPOND MSG=observe-preload-{index:03d}" for index in range(LIMIT))
            assert "result" in await submitter.script(preload)
            await idle("follow")
            await idle("observe")
            for index, phase in enumerate(PHASES, start=1):
                await performance(submitter, index, phase)
            await ingress(submitter, fixture.ROOT / "observe")
            await concurrent_and_interrupted(submitter)
            await slow_and_metadata(submitter)
            await rollover(submitter)
            await klippy_restart(submitter, fixture.ROOT / "observe")
        async with observe() as (command, relay):
            await start(command, relay)
            os.kill(moonraker_pid(), signal.SIGTERM)
            await command.finish(3)
            gaps = [event for _, event in command.typed("observation_gap")]
            assert len(gaps) == 1 and (gaps[0]["reason"], gaps[0]["action"]) == ("transport_lost", "terminate"), gaps
            assert not command.typed("command_observed"), command.events
    async with fixture.stack("observe-restart"):
        async with observe() as (command, relay):
            await start(command, relay)
            async with connect(fixture.WS, proxy=None) as socket:
                marker = "RESPOND MSG=observe-after-restart"
                assert "result" in await Submitter(socket).script(marker)
                await command.wait_for(lambda event: event["type"] == "command_observed" and event.get("text") == marker,
                                       "fresh session")
            await command.finish(143, signum=signal.SIGTERM)
            assert [event["text"] for _, event in command.typed("command_observed")] == [marker], command.events
    print("PASS: Moonraker shutdown yields transport loss; fresh observer on a fresh simulator sees new work only")


if __name__ == "__main__":
    fixture.require_isolation(sys.argv[1:])
    fixture.build_mcu()
    asyncio.run(main())
