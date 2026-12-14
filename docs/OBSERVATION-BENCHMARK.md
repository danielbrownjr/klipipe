# Observation resource and latency benchmark

The Linux loopback benchmark exercises an installed wheel with a disposable
synthetic WebSocket peer. It accepts connections on a kernel-assigned IPv4
loopback port, answers only the authorized history or follow authorization
request, and sends only synthetic records. It cannot target a printer.
Use the [exact-wheel software-MCU procedure](UPSTREAM-SIMULATION.md) for
upstream compatibility and end-to-end command-observation latency. The
[WP1 flood evidence](OBSERVATION-REMEDIATION-QUALIFICATION.md) already covers
hostile continuous traffic, signal latency, and a permanently unread pipe.

## Reproduce the recorded candidate benchmark

The example pins the historical v0.3.0 observation candidate to reproduce
its measurements. For installation of the published beta, see the
[README](../README.md#install).

Requires Linux with readable `/proc`, process affinity support, CPython 3.10
or higher, and a disposable virtual environment. Install a locally verified
Klipipe wheel and the pinned `websockets==16.0` fixture dependency. Use the
whole [bench dependency manifest](../tests/integration/cli-requirements.txt)
to match the test environment.

```sh
wheel=/absolute/path/to/klipipe-0.3.0-py3-none-any.whl
revision=1f441840e7cbe8a35df021cc4d06c34a7b595e12
bench=$(mktemp -d)
uv venv --python 3.10.22 "$bench/venv"
uv pip install --python "$bench/venv/bin/python" \
  -r tests/integration/cli-requirements.txt "$wheel"
"$bench/venv/bin/python" tests/integration/observe_benchmark.py \
  --wheel "$wheel" --source-revision "$revision" --repeat 3 > "$bench/matrix.jsonl"
```

The runner checks that the installed distribution identifies the supplied
wheel and that every installed Klipipe Python module matches the wheel.
It records the actual wheel digest and a map of installed Python module
SHA-256 digests under `wheel.installed_python_module_sha256`. The input
`--source-revision` appears as `operator_reported_source_revision` in the
configuration record. The benchmark verifies distribution identity and trial
behavior. To verify the source binding, compare the module digests against
the named Git archive and use the [artifact retention procedure](QUALIFICATION-ARTIFACTS.md).
Treat `source_revision` in older configuration records as operator-reported.
`--case` can be
repeated to select a subset. This is a local benchmark with its own
behavior checks and empirical results. It adds no timing or RSS thresholds
to the normal automated suite.

## Workloads and measurements

The peer starts every trial with the same full 128-row synthetic history.
Idle runs establish follow, metadata observe, or text observe with zero
notifications. Sustained runs deliver 12 framed responses with matching
synthetic history additions at nominal 85 ms intervals. Concurrent trials
use the same sustained workload and a single history store with three
subscribers, one metadata and two text. The single-CPU trial gives the
loopback driver and the client one inherited eligible CPU to share.

The burst trial sends 384 short records. The paced-output trial sends 160
records containing 4 KiB source strings, starts consumption after 400 ms,
and pauses 5 ms after each output record. In both trials an entirely
replaced history window is expected to provoke a recoverable gap and direct
live response records remain observable. The size trial sends notifications
of 1,048,576 then 1,048,577 application bytes. Only the first should appear
on stdout as a response. Oversize frames and a separate peer restart close
exercise the transport exit and terminating gap. Healthy sessions exit via
SIGTERM. No scenario automatically reconnects.

A trial reports actual elapsed real time including launch and shutdown and
the reaped client user-plus-system CPU time for the trial. In concurrent
trials client CPU is the sum over all three children. Harness CPU includes
the peer, fixture scheduling and local sampling work. Both CPU measures
include startup costs. Linux `/proc` samples each client approximately
every 20 ms. The reported RSS values are per-process sampled peaks, with
the kernel high-water snapshots also retained in the JSON Lines. Brief
peaks can occur between samples.

Application byte counts cover UTF-8 JSON requests sent by the CLI, replies
sent by the mock peer, and mock-peer live notifications. They exclude TCP
and WebSocket framing. Output bytes are measured separately. Local response
lag is monotonic time from the mock peer's send invocation until the pipe
reader parses the corresponding output line. Ordered samples are matched
only when the expected response count is observed. This includes consumer
delay and local scheduling. It is a live response measurement. History
polling detection lag is measured in the prior software-MCU qualification.

Summaries report the sample count, minimum, ordinary median, nearest-rank
p95 and maximum. For three runs, the nearest-rank p95 is the maximum.
Compare like workloads. Short trial CPU values include interpreter startup,
and the concurrent subscriber total is not an estimate of one client's
consumption. Local affinity constrains runnable placement on x86-64 and
does not qualify a native low-powered ARM host.
