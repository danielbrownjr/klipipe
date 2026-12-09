"""Run a like-for-like Neon concept benchmark. Give each exact checkout and Python."""

import argparse
import datetime
import json
import platform
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="nonexistent JSON Lines output")
    for name in ("a", "b", "c"):
        parser.add_argument("--" + name, nargs=2, required=True, metavar=("CHECKOUT", "PYTHON"))
    args = parser.parse_args()
    capture = Path(__file__).with_name("capture.py")
    markers = {"a": "SCOPE / RANGE", "b": "PINNED", "c": "RETURN TO DECK"}
    profiles = [
        (f"{workload}-{repeat}", ["--scenario", workload, "--duration", "1.8"])
        for workload in ("idle", "ready", "burst") for repeat in range(1, 4)
    ]
    profiles.extend((
        ("rate-2", ["--fps", "2", "--duration", "1.35"]),
        ("rate-10", ["--fps", "10", "--duration", "1.35"]),
        ("one-cpu", ["--scenario", "burst", "--duration", "1.4", "--single-cpu"]),
        ("int", ["--quit", "int", "--duration", "1.0"]),
        ("term", ["--quit", "term", "--duration", "1.0"]),
    ))
    with args.output.open("x") as output:
        def emit(row):
            print(json.dumps(row, sort_keys=True), file=output, flush=True)
        emit({"type": "environment", "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "os": platform.system(), "arch": platform.machine(), "terminal": "xterm-256color",
              "sample_seconds": .02, "size": "120x36", "scenario_seed": 42})
        for label, opts in profiles:
            for name in ("a", "b", "c"):
                checkout, runtime = getattr(args, name)
                sha = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
                stimulus = []
                if label.startswith("burst") or label == "one-cpu":
                    stimulus = ["--key-hex", "66", "--visible", markers[name]]
                    if label.startswith("burst"):
                        stimulus.extend(("--resize", "80x24"))
                result = subprocess.run([sys.executable, str(capture), runtime,
                                         str(Path(checkout) / "experiments/neon/demo.py"),
                                         *opts, *stimulus], capture_output=True, text=True, timeout=16)
                evidence = json.loads(result.stdout)
                emit({"type": "trial", "concept": name, "workload": label,
                      "revision": sha, "driver_exit": result.returncode, **evidence})


if __name__ == "__main__":
    main()
