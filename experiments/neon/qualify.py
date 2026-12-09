"""Reproduce selected PHASEGLASS captures and assert real PTY contracts."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--runtime", default=sys.executable)
    parser.add_argument("--quick", action="store_true", help="skip the optional animated tour")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    args.output.mkdir(parents=True, exist_ok=True)
    records = []

    def run(name, options=(), texts=(), without=(), requests=0, exit_code=0, duration=".9"):
        path = args.output / name
        result = subprocess.run(
            [sys.executable, str(root / "capture.py"), args.runtime, str(root / "demo.py"),
             "--duration", duration, "--capture", str(path), *options],
            capture_output=True, text=True, timeout=16,
        )
        if not result.stdout:
            raise RuntimeError(result.stderr)
        record = json.loads(result.stdout)
        data = path.with_suffix(".txt").read_text()
        for expected in texts:
            assert expected in data, (name, expected, data)
        for restricted in without:
            assert restricted not in data, (name, restricted, data)
        assert record["exit"] == exit_code and record["terminal_restored"], (name, record)
        assert record["mock_requests"] == requests, (name, record)
        if exit_code != 2:
            assert result.returncode == 0 and record["alternate_exited"], (name, record)
        record["case"] = name
        records.append(record)
        print(name, "PASS", flush=True)

    for size in ("160x48", "120x36", "100x30", "80x24", "60x24", "40x20", "32x16"):
        run("dashboard-" + size, ("--size", size), ("PHASEGLASS", "SYNTHETIC"))
    run("reduced", ("--size", "28x14"), ("Resize", "Exit"))
    run("focus", ("--key-hex", "66"), ("SCOPE / RANGE",))
    run("resize", ("--resize", "40x20", "--scenario", "burst", "--key-hex", "66"),
        ("SCOPE / RANGE",))
    run("console", ("--key-hex", "63695354415455530a07", "--quit", "term"),
        ("SIMULATED reply", "1 request"), requests=1, exit_code=143)
    run("unbracketed-paste", ("--key-hex", "63695354415455530a524553504f4e440a", "--quit", "term"),
        ("STATUSRESPOND", "0 requests"), exit_code=143)
    run("bracketed-paste", ("--key-hex", "63691b5b3230307e5354415455530a524553504f4e44071b5b3230317e",
                               "--quit", "term"), ("0 requests",), ("SIMULATED reply",), exit_code=143)
    run("palette", ("--key-hex", "70695155", "--quit", "int"),
        ("QUERY_ENDSTOPS", "QUERY_PROBE", "COMMAND INDEX"), ("SHOW_TOOL",), exit_code=130)
    run("palette-copies-only", ("--key-hex", "706951550a"), ("QUERY_ENDSTOPS", "0 requests"))
    run("observation", ("--key-hex", "6f"), ("METADATA ONLY", "inferred", "history gap"),
        ("QUERY_ENDSTOPS", "synthetic firmware response"))
    run("observation-disclosed", ("--key-hex", "6f76"),
        ("BODIES VISIBLE", "synthetic firmware response"))
    run("afterimage", ("--key-hex", "61"), ("0.5500000000000002", "rounding"))
    run("afterimage-32x16", ("--key-hex", "61", "--size", "32x16"),
        ("0.5500000000000002",))
    run("afterimage-incomplete", ("--key-hex", "615d"), ("unavailable",))
    run("instrument", ("--theme", "instrument"), ("INSTRUMENT",))
    run("theme-switch", ("--key-hex", "74"), ("INSTRUMENT",))
    run("monochrome-16-color", ("--theme", "mono", "--ascii", "--no-color", "--term", "xterm-16color"),
        ("MONO",))
    run("indexed-16-color", ("--term", "xterm-16color"), ("PHASEGLASS", "NEON"))
    run("stale", ("--scenario", "stale"), ("STALE", "14.7"))
    run("stale-catalog", ("--scenario", "stale", "--key-hex", "70"), ("STALE",), ("QUERY_PROBE",))
    run("missing", ("--scenario", "missing"), ("UNAVAILABLE", "Chamber".upper()))
    run("disconnect", ("--scenario", "disconnected"), ("OFFLINE", "UNAVAILABLE"))
    run("signal-int", ("--quit", "int"), ("SYNTHETIC",), exit_code=130)
    run("signal-term", ("--quit", "term"), ("SYNTHETIC",), exit_code=143)
    run("dumb-terminal", ("--term", "dumb"), ("lacks full-screen",), exit_code=2)
    run("missing-terminfo", ("--term", "klipipe-neon-absent-terminal-description"),
        ("no terminfo description",), ("Traceback",), exit_code=2)
    if not args.quick:
        run("tour-last", ("--size", "100x30", "--animation", str(args.output / "phaseglass-tour.gif"),
            "--step", ".8:66", "--step", "1.6:6f", "--step", "2.4:70", "--step", "3.2:61"),
            ("AFTERIMAGE",), duration="4.1")
    (args.output / "qualification.json").write_text(json.dumps(records, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
