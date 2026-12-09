# Repeat the upstream simulation

This Linux x86-64 fixture runs real Moonraker, real Klippy, and Klipper's Linux-process MCU. It uses only a private pseudo-terminal and a printer configuration with no axes, heaters, or GPIO. The network namespace contains only loopback. Use a disposable workspace and stop if that isolation check fails. [Klipper Linux-process MCU](https://www.klipper3d.org/RPi_microcontroller.html)

## Run the committed qualification

From the Git checkout, with the preparation tools listed below installed:

```bash
tests/integration/run-upstream.sh HEAD
```

The launcher installs the requested Git revision into a disposable workspace using the version-pinned manifests in `tests/integration/`. It checks isolation before starting the software MCU and asserts console ordering, long operation deadlines, authorization, backend loss, partial script effects, and simulated shutdown behavior. A 4,096-marker burst must arrive in order before the terminal JSON result through both a pipe and a regular file. A passive peer independently confirms the marker count. For the Sprint 2 baseline use `tests/integration/run-upstream.sh --baseline d0249ec`. To reuse existing disposable source checkouts, set `KLIPIPE_KLIPPER_SOURCE` and `KLIPIPE_MOONRAKER_SOURCE`. The launcher still verifies the selected upstream commits. The manual procedure below reproduces the timing experiments.

## Qualify observation

```bash
tests/integration/run-upstream.sh --observe HEAD
tests/integration/run-upstream.sh --observe-stable HEAD
```

The observer probe is read-only and uses a relay on the private loopback interface. Separate clients make controlled submissions to the software MCU. The pinned pair matches the existing fixture. The named stable pair uses Moonraker v0.11.0 and Klipper v0.14.0. Both commands above verify the selected upstream commits and install the supplied Klipipe Git revision from source.

### Qualify a particular wheel

Set `wheel` to the local artifact path, `wheel_sha256` to its expected SHA-256 from the build record, and `revision` to the commit used to build it. Use a checkout containing the launcher and wheel verifier. To reproduce the single-CPU case, install `taskset` from util-linux as part of the bench setup.

```bash
tests/integration/run-upstream.sh --observe --wheel "$wheel" --wheel-sha256 "$wheel_sha256" "$revision"
tests/integration/run-upstream.sh --observe-stable --wheel "$wheel" --wheel-sha256 "$wheel_sha256" "$revision"
tests/integration/run-upstream.sh --observe --wheel "$wheel" --wheel-sha256 "$wheel_sha256" --single-cpu "$revision"
```

The launcher requires the digest, checks it again after copying the wheel into the disposable workspace, and verifies its package files against `git archive` of the selected revision. In this mode the probe and locked dependency manifests also come from that archive. The CLI venv installs the staged wheel with dependencies already synced. The verifier checks the installation's artifact URL, version, entry point and byte-for-byte package files before the simulator starts. The log records the wheel and probe digests. A rebuilt wheel may have a different digest even when its package files match the same Git source.

The original observation qualification installed the exact wheel using a separate local launcher, and the original single-CPU resource sampling used an instrumented copy of the probe. The commands here provide a repository-backed procedure for subsequent artifacts. [Original observation qualification](OBSERVATION-QUALIFICATION.md)

### Read the measurements

The probe checks the one-second, 128-row contract, then runs three phases of 24 controlled submissions. Each latency spans local submission through receipt of the corresponding command marker on CLI stdout. The nearest-rank p95 is the 23rd ordered sample in each phase. The relay measures uncompressed WebSocket application JSON bytes and upstream request latency. Transport framing and upgrade bytes sit outside those counters. The runtime checks also cover idle `--follow` versus `--observe`, a delayed reply, history rollover, and restarts.

Idle and active phases sample the CLI and Moonraker's process CPU ticks and resident set size every 100 ms. A resource row reports tick frequency, sampled peak RSS in KiB and process CPU affinity. With `--single-cpu`, the launcher binds only the sandbox process tree to the first CPU already permitted by the host and the probe checks the affinity of the harness, CLI and Moonraker. These measurements describe the tested workload on that host. Native low-powered target acceptance requires its own measurements.

## Prepare the workspace

Use a merged-`/usr` Linux installation with Git, rootless Bubblewrap, iproute2, GCC, make, libffi development headers, and uv. Klipper's build uses the system `/usr/bin/gcc` and `/usr/bin/python3`. Both must resolve to executables under `/usr`. The committed launcher checks both commands within Bubblewrap before it prepares the bench. If either command resolves through `/etc/alternatives`, the launcher creates only the needed alias in the private filesystem and points it at the resolved executable in read-only `/usr`. Host alternatives configuration remains outside the sandbox.

The applications use uv's separate managed CPython 3.12.16 from inside the disposable workspace. The qualification used Tornado 6.5.8 and websockets 16.0. These commands provision the managed interpreter.

```bash
bench=$(mktemp -d /tmp/klipipe-simulation.XXXXXX)
export UV_CACHE_DIR="$bench/cache" UV_PYTHON_INSTALL_DIR="$bench/python"
uv python install 3.12.16 --no-bin
bench_python=$(uv python find --managed-python 3.12.16)

git clone https://github.com/Klipper3d/klipper.git "$bench/klipper"
git -C "$bench/klipper" checkout --detach f7e0207c4e82c1961476874aad070b1dfc76667e
git clone https://github.com/Arksine/moonraker.git "$bench/moonraker"
git -C "$bench/moonraker" checkout --detach 73e8d797660c157ba5740820bef4238c5537e731

mkdir -p "$bench/cli-src" "$bench/home" "$bench/printer/"{comms,config,logs}
git archive HEAD | tar -x -C "$bench/cli-src"
uv venv --python "$bench_python" "$bench/klippy-env"
uv venv --python "$bench_python" "$bench/moonraker-env"
uv venv --python "$bench_python" "$bench/cli-env"
uv pip install --python "$bench/klippy-env/bin/python" -r "$bench/klipper/scripts/klippy-requirements.txt"
(cd "$bench/moonraker" && uv pip install --python "$bench/moonraker-env/bin/python" \
    -r scripts/moonraker-requirements.txt 'tornado==6.5.8' 'websockets==16.0')
uv pip install --python "$bench/cli-env/bin/python" 'websockets==16.0' "$bench/cli-src"
```

Write the following configurations before entering Bubblewrap. Moonraker's machine provider and announcement fetching are disabled. [Moonraker configuration](https://moonraker.readthedocs.io/en/latest/configuration/)

```bash
cat > "$bench/printer/config/printer.cfg" <<EOF_CONFIG
[mcu]
serial: $bench/printer/comms/mcu-pty
[printer]
kinematics: none
max_velocity: 10
max_accel: 100
[respond]
[delayed_gcode ORDER_LATE]
gcode:
    RESPOND MSG=late-marker
EOF_CONFIG

cat > "$bench/printer/config/moonraker.conf" <<EOF_CONFIG
[server]
host: 127.0.0.1
port: 17125
klippy_uds_address: $bench/printer/comms/klippy.sock
[machine]
provider: none
validate_service: False
validate_config: False
[announcements]
enable_moonlight: False
[file_manager]
file_system_observer: none
[authorization]
trusted_clients:
    127.0.0.1
EOF_CONFIG
```

## Start the isolated processes

This manual example assumes the system GCC and Python3 links resolve within `/usr` directly. Use the committed launcher for a system that resolves them through `/etc/alternatives`. Only scratch is mounted writable. The sandbox gets its own network, PID space, temporary directory, and device filesystem.

```bash
bwrap --unshare-all --new-session --die-with-parent --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin \
  --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --dir /etc --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
  --ro-bind /etc/os-release /etc/os-release --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache \
  --proc /proc --dev /dev --tmpfs /tmp --dir /run --dir /sys \
  --bind "$bench" "$bench" --chdir "$bench" \
  --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 --setenv HOME "$bench/home" -- /bin/bash
```

Run the remaining commands inside that shell. Check for `lo` as the only interface, no IP routes out of the namespace, and no access to host printer devices, sockets, or home directories.

```bash
set -e
ip -br address
test "$(ip -o link show | cut -d: -f2 | tr -d ' ')" = lo
test -z "$(ip route show)"
test -z "$(ip -6 route show default)"
test ! -e /dev/bus/usb
test ! -e /run/dbus/system_bus_socket
test ! -e /home

(cd klipper && cp test/configs/linuxprocess.config .config && make olddefconfig && make -j4)
klipper/out/klipper.elf -I "$PWD/printer/comms/mcu-pty" >printer/logs/mcu-console.log 2>&1 &
mcu_pid=$!
cleanup() {
    kill "$mcu_pid" ${klippy_pid:+"$klippy_pid"} ${moonraker_pid:+"$moonraker_pid"} 2>/dev/null || true
}
trap cleanup EXIT
for attempt in {1..40}; do
    if test -c printer/comms/mcu-pty; then break; fi
    sleep 0.1
done
test -c printer/comms/mcu-pty

klippy-env/bin/python klipper/klippy/klippy.py printer/config/printer.cfg \
  -I "$PWD/printer/comms/gcode-pty" -a "$PWD/printer/comms/klippy.sock" \
  -l "$PWD/printer/logs/klippy.log" >printer/logs/klippy-console.log 2>&1 &
klippy_pid=$!
PYTHONPATH="$PWD/moonraker" moonraker-env/bin/python -m moonraker -d "$PWD/printer" \
  -c "$PWD/printer/config/moonraker.conf" -u "$PWD/printer/comms/moonraker.sock" \
  >printer/logs/moonraker-console.log 2>&1 &
moonraker_pid=$!
```

Wait for `GET http://127.0.0.1:17125/server/info` to report `result.klippy_state` as `ready`.

## Check ordering and elapsed time

From the same isolated shell, run the installed command. A normal `STATUS` reports readiness. Klipper's velocity parameter validation returns a definitive failure. The queued dwell followed by `M400` takes more than 30 seconds and completes with the default of no G-code RPC deadline.

```bash
expect_status() {
    expected=$1
    shift
    actual=0
    "$@" || actual=$?
    test "$actual" -eq "$expected"
}
url=ws://127.0.0.1:17125/websocket
cli-env/bin/klip --url "$url" --json STATUS
expect_status 5 cli-env/bin/klip --url "$url" --json 'SET_VELOCITY_LIMIT VELOCITY=0'
time cli-env/bin/klip --url "$url" --json $'G4 P31500\nM400\nRESPOND MSG=long-finished'
expect_status 6 cli-env/bin/klip --url "$url" --json --timeout 0.3 $'G4 P1000\nM400\nRESPOND MSG=short-finished'
```

For the short deadline, open a separate WebSocket before submission. Confirm it eventually sees `short-finished`, and check that `GET /server/gcode_store` has exactly one `type: command` entry containing the marker. To compare the 30-second deadline in v0.1.0, prepare a separate environment from Git commit `788ddb5` and repeat the long dwell while observing through a separate connection.

For the console-ordering measurement, open two raw WebSockets on `$url`. On the first, call `printer.gcode.script` with a unique numeric ID and a script containing three `RESPOND MSG=…` lines with distinct markers. Count markers on the requesting socket before and after the matching result. Check receipt on the second socket and verify that its console notifications omit the request ID. Repeat across 60 scripts. Finally send `RESPOND MSG=immediate-marker` followed by `UPDATE_DELAYED_GCODE ID=ORDER_LATE DURATION=0.25` in one script and measure the difference between the matching reply and the `late-marker` broadcast on the first connection. These observations characterize the pinned pair. A reply still cannot guarantee capture of all console output or identify its source. [Moonraker G-code RPC](https://moonraker.readthedocs.io/en/latest/external_api/printer/#run-a-gcode-command), [G-code broadcasts](https://moonraker.readthedocs.io/en/latest/external_api/jsonrpc_notifications/#gcode-responses)
