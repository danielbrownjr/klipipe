# WP2 output-drain investigation

Scope is issue #15 against the frozen WP1 checkpoint `b03c46084ef0f8fe8def960ceb5759c06712c62d`, with product code `1f441840e7cbe8a35df021cc4d06c34a7b595e12`. The new fixtures exercise existing behavior. The investigation found no reason to change the production writer or public outcome contract.

## Loopback observations

The CLI talked to an ephemeral WebSocket mock on loopback. Its script stub counted every request, including extra requests on the original connection and requests on a replacement connection. Each scripted trial found exactly one `printer.gcode.script` for the literal `STATUS`. The fixture generated its own console row and synthetic RPC results. It used no printer endpoint.

| Condition | Evidence |
| --- | --- |
| Slow progress spanning a normal idle budget | Start reading after 1.5 s, then read 32 KiB at a time with 0.3 s pauses. The whole 256 KiB broadcast and completed JSON result arrive in order, with empty stderr and exit 0. The earlier two-second delayed-reader cases also pass. |
| Reader disappears after the reply starts draining | Close the pipe reader after receiving the start of a broadcast. Stderr discloses closed stdout and reports the known completed outcome with `output: incomplete`. Exit 1. |
| Peer closes after submitting a matching reply | Leave the pipe unread until exit. A close from the peer leaves the reply's completed outcome intact. Stdout ends inside a JSON record. Stderr discloses the drain failure and reports the completed outcome with `output: incomplete`. Exit 1. |
| Result reserve at the byte boundary | Hold the writer lock while filling the queue to 4 MiB. Ordinary output at that boundary is rejected. A result-tagged payload of exactly 64 KiB queues behind the admitted prefix and one more byte is rejected. The captured destination contains the whole prefix and reserved payload in order. |
| Repeated large bursts | The overflow regression's 48 large console records forced output saturation in three additional runs. All kept the admitted prefix and one ordered completed result marked incomplete. Exit 1 in every run. |
| Deadline intersects blocked stdout | A one-second RPC deadline with no reply retains exit 6. Stdout ends mid-record. Stderr contains timeout and output-loss diagnostics with one unknown/incomplete result. |
| Signals during a known failed result's final drain | Start the interrupt only after stderr confirms the matching RPC error. SIGINT and SIGTERM produce exits 130 and 143 respectively. Both preserve the known failed result, code 400, and the incomplete marker. Fallback JSON clips a synthetic long error at 1,024 characters and declares truncation. Redirected human stderr keeps the full diagnostic. The pre-existing merged-descriptor blocked-signal case also passes. |

Initial characterization used the retained, previously identified WP1 installations and the new WP2 fixture source on Linux 7.0.0-44-generic x86-64. The six new cases plus fourteen existing backpressure and volume cases passed, 20/20 in 26.501 s on CPython 3.10.22 with websockets 16.0 from the wheel. The six new cases passed in 9.882 s on CPython 3.14.4 with websockets 16.1.1 from the sdist. The three additional serial overflow repetitions passed in 0.455, 0.503 and 0.473 s, including loopback setup. These are invocation elapsed times and do not constitute throughput estimates.

## Progress below the blocking write quantum

On the same Linux CPython 3.10 wheel, a separate reader took at most 1,024 bytes every 0.4 s. The pipe reported `PC_PIPE_BUF=4096`, which is the atomic-write limit and does not measure pipe capacity. The client still exited 1 after 3.077, 3.088 and 3.290 s from the fixture enqueuing the successful RPC reply. It delivered 8 or 9 reads while running, and 73,728 total stdout bytes in every run after reading remaining pipe data. None contained a complete JSON record. Stderr delivered a drain timeout and one completed/incomplete result each time.

The writer observes a cumulative byte offset only after `os.write` returns. The code uses write requests of up to 16 KiB. A consumer can keep removing smaller amounts while a write stays inside the kernel long enough for the CLI's idle budget to expire. The accepted drain policy measures completed writes and has a twelve-second ceiling even when those writes make progress. This fixture establishes a limitation on one host. It leaves pipe capacity and scheduling to that host and makes no cross-platform timing assertion.

Keep the existing bounded writer and record integrity policies. If slower consumer support becomes a priority, compare smaller write quanta on pipes against the CPU cost on fast destinations. Take into account how inherited blocking flags are preserved and how oversized records can remain partial even with smaller writes. A guarantee of whole-record delivery to a consumer that abandons its stream would require a different protocol. Readers needing full output can drain promptly into a local file or bounded spool under their own control, then consume that result separately and check the exit status and completeness marker.

## Repeat

From the project checkout, activate the isolated environment that contains the elected Klipipe artifact. These tests resolve `klip` next to that environment's Python. Record which artifact the environment contains and install its declared dependency first.

```bash
python -m unittest -v tests.test_drain_boundaries tests.test_backpressure tests.test_output_volume
python -m unittest -v tests.test_output_volume.OutputVolumeTests.test_overflow_preserves_admitted_prefix_and_marks_completed_result
python -m tests.integration.drain_quantum_probe
```

The probe emits a compact result with monotonic read samples, exit status, received byte count and fallback metadata. It does not save console payloads. Repeat it serially when comparing host measurements. See the [bounded writer design](ARCHITECTURE.md) and [WP1 exact upstream pair evidence](OBSERVATION-REMEDIATION-QUALIFICATION.md) for the isolated Moonraker/Klipper coverage.
