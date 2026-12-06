"""Qualify Afterimage against the pinned, isolated software-MCU simulator."""

import asyncio
import json
import sys
from datetime import datetime, timedelta

from upstream_probe import (
    CLI,
    ROOT,
    WS,
    build_mcu,
    collect,
    expect,
    printer_data,
    require_isolation,
    stack,
    start_klip,
    stop,
)


SEED = "G91\nM83\nM220 S85\nM221 S97"
LEAK = "AFTERIMAGE_DEMO_LEAK"
RESTORE = "AFTERIMAGE_DEMO_RESTORE"
BASELINE = {
    "absolute_coordinates": False,
    "absolute_extrude": False,
    "speed_factor": 0.85,
    "extrude_factor": 0.97,
}
MACROS = """\

[gcode_macro AFTERIMAGE_DEMO_LEAK]
gcode:
    M220 S50

[gcode_macro AFTERIMAGE_DEMO_RESTORE]
gcode:
    SAVE_GCODE_STATE NAME=afterimage_demo
    M220 S50
    RESTORE_GCODE_STATE NAME=afterimage_demo MOVE=0
"""


async def run(*args):
    process = await asyncio.create_subprocess_exec(
        CLI, *args, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 10)
        return process.returncode, stdout, stderr
    finally:
        await stop(process)


async def send(script):
    result = await collect(await start_klip(script))
    expect(result, 0, "completed")


async def snapshot(path, expected):
    status, stdout, stderr = await run("--url", WS, "--snapshot", "modes")
    assert status == 0 and not stderr, (status, stdout, stderr)
    document = json.loads(stdout)
    assert set(document) == {"schema_version", "preset", "captured_at", "fields"}, document
    assert document["schema_version"] == 1 and document["preset"] == "modes", document
    stamp = datetime.fromisoformat(document["captured_at"])
    assert document["captured_at"].endswith("Z"), document
    assert stamp.utcoffset() == timedelta(0), document
    fields = {key: {"available": True, "value": value} for key, value in expected.items()}
    assert document["fields"] == fields, document
    for key, value in expected.items():
        assert document["fields"][key]["available"] is True, document
        assert type(document["fields"][key]["value"]) is type(value), document

    keys = ",".join(expected)
    peer = await asyncio.to_thread(printer_data, f"printer/objects/query?gcode_move={keys}")
    assert peer["status"] == {"gcode_move": expected}, peer
    path.write_bytes(stdout)


async def compare(directory, name, expected_exit, expected_output):
    status, stdout, stderr = await run(
        "--compare", directory / f"{name}-before.json", directory / f"{name}-after.json",
    )
    assert status == expected_exit and not stderr, (status, stdout, stderr)
    assert stdout.decode().splitlines() == expected_output.splitlines(), stdout
    (directory / f"{name}-compare.txt").write_bytes(stdout)
    print(f"{name} comparison (exit {status}):")
    print(expected_output, end="")


async def main():
    evidence = ROOT / "afterimage-evidence"
    evidence.mkdir()
    async with stack("afterimage", extra_printer_config=MACROS):
        await send(SEED)
        await snapshot(evidence / "leaked-before.json", BASELINE)
        await send(LEAK)
        await snapshot(evidence / "leaked-after.json", BASELINE | {"speed_factor": 0.5})

        await send(SEED)
        await snapshot(evidence / "restored-before.json", BASELINE)
        await send(RESTORE)
        await snapshot(evidence / "restored-after.json", BASELINE)

        store = await asyncio.to_thread(printer_data, "server/gcode_store")
        commands = [entry["message"] for entry in store["gcode_store"] if entry["type"] == "command"]
        assert commands == [SEED, LEAK, SEED, RESTORE], commands
    print("Moonraker saw only the two explicit seed scripts and two demo macros")

    # Stop the entire stack before running the offline comparisons.
    await compare(
        evidence, "leaked", 10, "gcode_move.speed_factor: 0.85 -> 0.5\n1 changed, 3 equal, 0 unavailable\n",
    )
    await compare(evidence, "restored", 0, "0 changed, 4 equal, 0 unavailable\n")
    print(f"PASS: snapshots and comparison transcripts saved under {evidence}")


if __name__ == "__main__":
    require_isolation(sys.argv[1:])
    build_mcu()
    asyncio.run(main())
