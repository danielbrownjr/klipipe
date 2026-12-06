"""Exercise real upstream in the disposable namespace created by run-upstream.sh."""

import asyncio
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from websockets.asyncio.client import connect


ROOT = Path.cwd()
HOST = "127.0.0.1:17125"
WS = f"ws://{HOST}/websocket"
CLI = ROOT / "cli-env/bin/klip"
BURST_COUNT = 4096


def require_isolation(host_namespaces):
    names = ("net", "pid", "mnt", "user")
    current = [os.readlink(f"/proc/self/ns/{name}") for name in names]
    has_route = any(
        subprocess.check_output(command, text=True).strip()
        for command in (("ip", "route", "show"), ("ip", "-6", "route", "show", "default"))
    )
    if (
        len(host_namespaces) != len(current)
        or any(before == after for before, after in zip(host_namespaces, current))
        or {name for _, name in socket.if_nameindex()} != {"lo"}
        or has_route
        or any(Path(path).exists() for path in ("/dev/bus/usb", "/run/dbus/system_bus_socket", "/home"))
        or ROOT.parent != Path("/tmp")
        or not ROOT.name.startswith("klipipe-integration.")
    ):
        raise RuntimeError("Private simulator isolation could not be verified")
    print("Isolation verified: private network, PID, mount, and user namespaces; loopback only")


async def wait_until(predicate, seconds, description):
    try:
        async with asyncio.timeout(seconds):
            while not await asyncio.to_thread(predicate):
                await asyncio.sleep(0.05)
    except TimeoutError as exc:
        raise AssertionError(description) from exc


def printer_data(endpoint):
    try:
        with urllib.request.urlopen(f"http://{HOST}/{endpoint}", timeout=0.5) as response:
            return json.load(response)["result"]
    except OSError:
        return {}


async def stop(process):
    if process.returncode is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(process.wait(), 3)
    except TimeoutError:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.wait()


async def start_process(arguments, log, env=None):
    with log.open("wb") as output:
        return await asyncio.create_subprocess_exec(
            *arguments, stdout=output, stderr=asyncio.subprocess.STDOUT, env=env
        )


def prepare_stack(name, trusted, extra_printer_config):
    data = ROOT / name
    for directory in ("comms", "config", "logs"):
        (data / directory).mkdir(parents=True)
    (data / "config/printer.cfg").write_text(f"""\
[mcu]
serial: {data / 'comms/mcu-pty'}

[printer]
kinematics: none
max_velocity: 10
max_accel: 100

[respond]

[gcode_macro KLIPIPE_BURST]
gcode:
    {{% for index in range({BURST_COUNT}) %}}
    RESPOND MSG="klipipe-burst-{{ '%04d'|format(index) }}"
    {{% endfor %}}
""" + extra_printer_config, encoding="utf-8")
    auth = "trusted_clients:\n    127.0.0.1\n" if trusted else ""
    (data / "config/moonraker.conf").write_text(f"""\
[server]
host: 127.0.0.1
port: 17125
klippy_uds_address: {data / 'comms/klippy.sock'}

[machine]
provider: none
validate_service: False
validate_config: False

[announcements]
enable_moonlight: False

[file_manager]
file_system_observer: none

[authorization]
{auth}""", encoding="utf-8")
    return data


@asynccontextmanager
async def stack(name, *, trusted=True, extra_printer_config=""):
    data = prepare_stack(name, trusted, extra_printer_config)
    logs = data / "logs"
    comms = data / "comms"
    processes = []
    try:
        mcu = await start_process(
            [ROOT / "klipper/out/klipper.elf", "-I", comms / "mcu-pty"], logs / "mcu-stderr.log"
        )
        processes.append(mcu)
        await wait_until(lambda: (comms / "mcu-pty").exists(), 5, "Software MCU did not start")
        tty = (comms / "mcu-pty").resolve(strict=True)
        if tty.parent != Path("/dev/pts") or not stat.S_ISCHR(tty.stat().st_mode):
            raise RuntimeError("The software MCU did not expose a private pseudo-terminal")
        klippy = await start_process(
            [ROOT / "klippy-env/bin/python", ROOT / "klipper/klippy/klippy.py",
             data / "config/printer.cfg", "-I", comms / "gcode-pty",
             "-a", comms / "klippy.sock", "-l", logs / "klippy.log"], logs / "klippy-stderr.log"
        )
        processes.append(klippy)
        moonraker_log = logs / "moonraker-stderr.log"
        moonraker = await start_process(
            [ROOT / "moonraker-env/bin/python", "-m", "moonraker",
             "-d", data, "-c", data / "config/moonraker.conf",
             "-u", comms / "moonraker.sock"], moonraker_log,
            os.environ | {"PYTHONPATH": str(ROOT / "moonraker")}
        )
        processes.append(moonraker)
        await wait_until(
            lambda: "Klippy ready" in moonraker_log.read_text(encoding="utf-8"),
            12, f"Klippy did not become ready. See {moonraker_log}",
        )
        yield klippy
    finally:
        for process in reversed(processes):
            await stop(process)


async def start_klip(script):
    return await asyncio.create_subprocess_exec(
        CLI, "--url", WS, "--json", "--timeout", "8", script,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )


@dataclass
class KlipResult:
    status: int
    event: dict
    console: list[str]
    diagnostics: str


async def collect(process):
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 10)
    except BaseException:
        await stop(process)
        raise
    events = [json.loads(line) for line in stdout.splitlines()]
    results = [event for event in events if event["type"] == "result"]
    assert len(results) == 1, (process.returncode, events, stderr)
    console = [event["text"] for event in events if event["type"] == "console"]
    return KlipResult(process.returncode, results[0], console, stderr.decode("utf-8"))


def expect(result, status, outcome, rpc_code=None):
    assert (result.status, result.event["outcome"], result.event.get("rpc_code")) == (
        status, outcome, rpc_code
    ), result


def expect_dispatch(result, baseline):
    assert result.event.get("dispatch") == (None if baseline else "rejected"), result


async def receive_until(peer, predicate):
    async with asyncio.timeout(5):
        while True:
            frame = json.loads(await peer.recv())
            if predicate(frame):
                return frame


async def wait_for_marker(peer, marker):
    await receive_until(
        peer, lambda frame: frame.get("method") == "notify_gcode_response"
        and frame.get("params") == [f"echo: {marker}"]
    )


async def gcode_and_dispatch(baseline):
    async with stack("gcode") as klippy:
        result = await collect(await start_klip(
            "KLIPIPE_NONEXISTENT_COMMAND\nRESPOND TYPE=error MSG=formatted-text\n"
            "RESPOND MSG=following-line"
        ))
        expect(result, 0, "completed")
        assert result.console == [
            '// Unknown command:"KLIPIPE_NONEXISTENT_COMMAND"',
            "!! formatted-text", "echo: following-line",
        ], result
        print("F-13 PASS: unknown command and explicit !! text preceded exit 0; later line executed")

        async with connect(WS, proxy=None) as observer:
            result = await collect(await start_klip(
                "RESPOND MSG=before-parameter-error\nSET_VELOCITY_LIMIT VELOCITY=0\n"
                "RESPOND MSG=after-parameter-error"
            ))
            expect(result, 5, "failed", 400)
            assert "echo: before-parameter-error" in result.console, result
            assert result.event.get("dispatch") != "rejected", result
            expect(await collect(await start_klip("RESPOND MSG=error-probe-barrier")), 0, "completed")
            async with asyncio.timeout(5):
                while True:
                    frame = json.loads(await observer.recv())
                    if frame.get("method") == "notify_gcode_response":
                        assert frame["params"] != ["echo: after-parameter-error"], frame
                        if frame["params"] == ["echo: error-probe-barrier"]:
                            break
        print("F-20 PASS: RPC 400 exited 5 after first line executed; later line was skipped")

        async with connect(WS, proxy=None) as observer:
            process = await start_klip("RESPOND MSG=in-flight\nG4 P5000\nM400")
            try:
                await wait_for_marker(observer, "in-flight")
                await stop(klippy)
                result = await collect(process)
            finally:
                await stop(process)
        expect(result, 6, "unknown", 503)
        assert result.event.get("dispatch") != "rejected", result

        result = await collect(await start_klip("STATUS"))
        expect(result, 5, "failed", 503)
        expect_dispatch(result, baseline)
        print("F-20 PASS: live Klippy loss exited 6; offline RPC 503 exited 5 before dispatch")

    async with stack("authorization", trusted=False):
        result = await collect(await start_klip("STATUS"))
        expect(result, 4, "failed", -32602)
        expect_dispatch(result, baseline)
        print("F-20 PASS: restricted Moonraker rejected STATUS with exit 4 before dispatch")


async def stop_experiment(*, dedicated):
    name = "dedicated-stop" if dedicated else "queued-stop"
    async with stack(name):
        async with connect(WS, proxy=None) as observer:
            dwell = "RESPOND MSG=dwell-start\nG4 P2500\n"
            if dedicated:
                dwell += "RESPOND MSG=wait-start\nM400"
            else:
                dwell += "M400\nRESPOND MSG=dwell-finished"
            process = await start_klip(dwell)
            try:
                await wait_for_marker(observer, "wait-start" if dedicated else "dwell-start")
                began = time.monotonic()
                if dedicated:
                    await observer.send(json.dumps({
                        "jsonrpc": "2.0", "id": 1, "method": "printer.emergency_stop"
                    }))
                    reply = await receive_until(observer, lambda frame: frame.get("id") == 1)
                    assert reply.get("result") == "ok", reply
                    stop_seconds = time.monotonic() - began
                else:
                    result = await collect(await start_klip("M112"))
                    stop_seconds = time.monotonic() - began
                    expect(result, 0, "completed")
                result = await collect(process)
            finally:
                await stop(process)
        await wait_until(
            lambda: printer_data("server/info").get("klippy_state") == "shutdown",
            4, "Moonraker did not report the simulated shutdown",
        )
        expect(result, 0, "completed")
        if dedicated:
            assert stop_seconds < 0.8, stop_seconds
            print(f"F-23 PASS: dedicated stop returned in {stop_seconds:.3f}s; "
                  "interrupted M400 still returned success; Klippy reported shutdown")
        else:
            assert stop_seconds > 2.0, stop_seconds
            assert "echo: dwell-finished" in result.console, result
            print(f"F-23 PASS: M112 returned after {stop_seconds:.3f}s; "
                  "earlier dwell reached its final marker; Klippy reported shutdown")


async def receive_burst(peer):
    markers = []
    async with asyncio.timeout(15):
        while len(markers) < BURST_COUNT:
            frame = json.loads(await peer.recv())
            if frame.get("method") == "notify_gcode_response":
                message, = frame["params"]
                if message.startswith("echo: klipipe-burst-"):
                    markers.append(message)
    return markers


async def burst_output():
    messages = [f"echo: klipipe-burst-{index:04d}" for index in range(BURST_COUNT)]
    expected = [{"type": "console", "scope": "broadcast", "text": message} for message in messages]
    expected.append({"type": "result", "request_id": 1, "outcome": "completed"})
    async with stack("console-burst"):
        failures = []
        for destination in ("pipe", "file"):
            began = time.monotonic()
            with tempfile.TemporaryFile() as output_file:
                async with connect(WS, proxy=None) as peer:
                    process = await asyncio.create_subprocess_exec(
                        CLI, "--url", WS, "--json", "--timeout", "12", "KLIPIPE_BURST",
                        stdout=output_file if destination == "file" else asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    try:
                        outputs, observed = await asyncio.wait_for(
                            asyncio.gather(process.communicate(), receive_burst(peer)), 15
                        )
                    finally:
                        await stop(process)
                    stdout, stderr = outputs
                    if destination == "file":
                        output_file.seek(0)
                        stdout = output_file.read()
            events = [json.loads(line) for line in stdout.splitlines()]
            received = sum(event["type"] == "console" for event in events)
            completed = bool(events and events[-1] == expected[-1])
            summary = (
                f"{destination}: {received}/{BURST_COUNT} CLI console events, "
                f"{len(observed)} observer events, completed={completed}, "
                f"exit={process.returncode}, {time.monotonic() - began:.3f}s"
            )
            if process.returncode == 0 and not stderr and events == expected and observed == messages:
                print(f"F-24 PASS: {summary}")
            else:
                failures.append(f"{summary}; stderr={stderr.decode(errors='replace').strip()!r}")
        assert not failures, "F-24 burst output did not match: " + " | ".join(failures)


async def main(baseline):
    await gcode_and_dispatch(baseline)
    await stop_experiment(dedicated=False)
    await stop_experiment(dedicated=True)
    await burst_output()
    print("PASS: pinned Moonraker and Klipper private software MCU suite")


def build_mcu():
    with (ROOT / "mcu-build.log").open("wb") as output:
        source = ROOT / "klipper"
        (source / ".config").write_bytes((source / "test/configs/linuxprocess.config").read_bytes())
        for args in (("make", "olddefconfig"), ("make", "-j4")):
            subprocess.run(args, cwd=source, stdout=output, stderr=subprocess.STDOUT, check=True)
    print("Built Klipper CONFIG_MACH_LINUX native software MCU")


if __name__ == "__main__":
    require_isolation(sys.argv[2:])
    build_mcu()
    asyncio.run(main(sys.argv[1] == "1"))
