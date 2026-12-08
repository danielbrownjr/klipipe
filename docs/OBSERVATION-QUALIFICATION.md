# Klipipe v0.3.0 cross-client observation qualification

2026-12-08 · Candidate for [issue #7](https://github.com/danielbrownjr/klipipe/issues/7)

**Local disposition:** PASS for the scoped implementation and exact local software qualification. The exact implementation and test revision is `ed7ce1142d0115ab967b396689e67e5b38708a0d`, tree `65dbcbf4b42a036af1f3df11e12ddc5dc2b750d6`, based on released v0.2.0 at `75aa51afe4e140df8cb73b9b92bb16635abaf67f`. The journal and report are recorded in a subsequent documentation commit. The original discovery branch `adfced2f3e6f66ca17a9ac3022a5b56184315763` was verified against its delivered evidence and preserved. All four canonical engineering references resolved.

## Implemented contract

The separate `klip --observe` mode reads `server.gcode_store` with `count: 128` over the existing authenticated primary WebSocket. One query is outstanding at a time. The monotonic one-second schedule skips missed ticks, and the default five-second deadline terminates the session when a query cannot be resolved. No script or alternate mutating endpoint is called. An independent live response can arrive while a query is pending or before the first baseline. The matching reply is reconciled in the receive loop before any later buffered frame.

`--observe [--show-text] [--json]` emits independent version 1 observation events. Metadata mode omits message bodies. Text mode uses a bounded writer, masks matching configured credentials before clipping, and escapes controls before rendering. The observed UTC time and source appear on each event. Command events alone include the exact validated numeric store time and a continuity label. There are no client identities, cross-channel associations, G-code RPC results, or success fields. Existing follow output, Afterimage comparison and runtime dependencies are unchanged.

| Reconciliation case | Behavior |
| --- | --- |
| First valid store read | Fresh baseline, no retained command replay |
| Unchanged windows, including identical repeats | No new history events |
| Empty to nonempty | Retained command rows can be labeled `first_retained` |
| Unique positive ordered overlap | New suffix command rows labeled `inferred` |
| Missing or multiple overlaps after nonempty history | Explicit gap with unknown count, followed by a fresh baseline |
| Transport loss | Attempt terminating gap and exit 3. A new invocation starts fresh |
| Cached response rows | Used only as overlap anchors. Live notifications alone emit `response_observed` |

Observation exit statuses are 1 for local output/I/O, 2 for invalid arguments/configuration, 3 for transport/protocol/query failure, 4 for authorization, and 130/143 for the corresponding signals. A recoverable history gap carries no command execution implication. See the [observation guide](OBSERVATION.md) for exact JSON fields, usage, privacy, and limits.

## Installed host verification

| Check | Result |
| --- | --- |
| Released behavior control | PASS. All 122 previous tests on native Linux x86-64 CPython 3.11.18, 41.984 s against the initial installed preview. |
| Exact wheel | PASS. 152/152 on native Linux x86-64 CPython 3.11.18, 78.119 s. |
| Exact source distribution | PASS. 152/152 on native Linux x86-64 CPython 3.14.4, 87.176 s. |
| Package contents and integrity | PASS. Both installed environments had all ten modules byte-identical to the Git export, one runtime dependency declaration, the `klip` entry point, the exact shipped AGPL-3.0-only license, valid dependencies, and `klip 0.3.0`. Both reproduced all four shipped Afterimage comparisons including exit values 0, 10 and 11 and the exact-decimal rounding annotation. Both listed the observation flags and kept the existing unlisted terminal override out of help. |
| New observation cases | Exact-decision tests cover history windows, timestamp bounds and identity counterexamples, and escape/credential clipping. Installed loopback tests cover mode exclusivity, no stdin script consumption, explicit text, read-only RPC shape, slow and timed-out polls, frame limits, receive ordering, auth, disconnect/reconnect, blocked stdout and both signals. Existing PTY coverage checks the help layout at narrow widths. |

## Real upstream simulation

Both cases use fresh private rootless Bubblewrap network, user, mount and PID namespaces and the existing Linux-process MCU guard. Loopback is the sole network interface. Synthetic scripts reached only the disposable Klipper instance. Host printers and system buses were absent from the fixture. Probe subprocesses use the exact built wheel with verified module bytes. The committed runner can separately install the specified Git source revision with the same harness.

| Pair | Exact upstream commits | Result |
| --- | --- | --- |
| Pinned qualified pair | Moonraker `73e8d797660c157ba5740820bef4238c5537e731` and Klipper `f7e0207c4e82c1961476874aad070b1dfc76667e` | PASS, exit 0. 21:54:12–21:55:17 UTC. 72/72 timed command markers. |
| Named stable pair | Moonraker v0.11.0 `985c1d0bbeb90bc057d34a232c9dc3b05e0c6c8d` and Klipper v0.14.0 `c9559fa04ec6b11fb1a9a1610903546319fcf310` | PASS, exit 0. 21:55:17–21:56:21 UTC. 72/72 timed command markers. |

The preview exposed a fixture mismatch when it expected raw newlines from a multiline script. The expected observation text now uses visible escaped newlines and still checks the whole script as one row. Both exact runs verified ordinary WebSocket and HTTP scripts, silent and repeated commands, responding and multiline scripts, failed requests, a queued script seen before RPC completion, and an interrupted submitting client. Private PTY and bridge responses arrived without a command observation. A 1.25-second delayed history reply did not stop live response delivery and caused neither an overlapping read nor an immediate catch-up poll. A single script emitting 156 responses made the 128-row response lose its shared anchor, producing an unknown history gap and safe re-baselining. A Klippy `RESTART` in the software fixture left the same Moonraker observer and history available. Moonraker shutdown emitted `transport_lost` and exit 3 without reconnect. An independent observer on a fresh simulated instance saw new work after its fresh baseline. The benches used Linux x86-64, CPython 3.12.16, GCC 15.2.0, Bubblewrap 0.11.1, uv 0.13.6 and the committed dependency manifests, including websockets 16.0 for the CLI.

The observer relay measures uncompressed JSON application bytes and request-to-upstream-reply round-trip time, excluding WebSocket framing, LAN and TLS. It enforces one outstanding read and the exact observer method and count. Fixed-phase submitters introduce 24 uniquely labeled eligible script rows per run, at 0.37-second intervals and initial offsets of 0.10, 0.45 and 0.79 seconds. Lag is the local monotonic interval from submit to the installed observer's output. The p95 is the nearest-rank value at index `ceil(0.95 * 24)` (23rd of the ordered 24). The target is all 24 eligible markers in every phase with p95 below 1.5 seconds.

| Pair | Phase | Eligible observed | Lag p95 | Lag min / max | History polls |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pinned | 0.10 s | 24/24 | 943.609 ms | 50.739 / 986.442 ms | 10 |
| Pinned | 0.45 s | 24/24 | 899.924 ms | 6.285 / 963.701 ms | 10 |
| Pinned | 0.79 s | 24/24 | 934.927 ms | 44.472 / 1005.148 ms | 11 |
| Stable | 0.10 s | 24/24 | 948.656 ms | 51.018 / 986.823 ms | 10 |
| Stable | 0.45 s | 24/24 | 901.570 ms | 8.268 / 963.848 ms | 10 |
| Stable | 0.79 s | 24/24 | 932.865 ms | 40.322 / 998.612 ms | 11 |

Active history replies ranged from 10,765 to 11,223 bytes on the pinned pair and 10,759 to 11,206 bytes on the stable pair. The upstream application RTT extrema were 0.596–2.643 ms and 0.543–2.539 ms respectively. Idle histories were prefilled with synthetic records. The follow baseline uses its existing authorization probe and live notifications, while observation begins with a history read.

| Pair and idle mode | History queries | History reply bytes per poll | Query RTT min / median / max | CPU ticks CLI / Moonraker | Peak sampled RSS CLI / Moonraker |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pinned `--follow` | 0 | — | — | 0 / 1 | 27,324 / 57,400 KiB |
| Pinned `--observe` | 5 | 10,765 B | 0.541 / 2.220 / 2.365 ms | 0 / 3 | 27,536 / 57,404 KiB |
| Stable `--follow` | 0 | — | — | 1 / 0 | 27,224 / 57,560 KiB |
| Stable `--observe` | 5 | 10,759 B | 0.631 / 0.682 / 3.629 ms | 1 / 1 | 27,352 / 57,564 KiB |

Idle follow and observer windows ran for about 4.3 seconds per case. CPU counts are user and system ticks at 100 Hz. The probes sampled RSS at roughly 100 ms resolution. These coarse short samples include process background work and do not establish a universal load difference. A static observer history reply in this fixture cost about 10.8 kB at one poll per second, plus about 85 bytes for a typical query, before framing.

A supplementary pinned run bound the private fixture to one already permitted logical x86-64 CPU and verified the process affinity. Across three phases it recovered 24/24 markers each, with p95 of 943.825, 898.042 and 932.046 ms. Active sampled windows ran for 9.013, 9.030 and 10.030 seconds. CLI CPU use was 3 ticks per active window and Moonraker used 7, 10 and 9 ticks at 100 Hz. Peak sampled CLI RSS was 27,424, 27,500 and 27,508 KiB. Moonraker peaked at 57,324, 57,328 and 57,328 KiB. A scratch-side sampler collected these metrics without changing the tested wheel or committed probe. This constrains scheduler capacity in simulation. It leaves native low-powered platform behavior and link costs unqualified.

## Exact candidate package artifacts

Built from the Git archive of the implementation commit using CPython 3.13.18, build 1.6.1, setuptools 82.0.1, wheel 0.46.3, packaging 26.4 and pyproject-hooks 1.3.3. The Git source archive identifies the exact commit and has SHA-256 `bf9fd8ff861e661d5094e07a7bf8f39f4b516851ddcc9e21282e17a00b416b6d`. Verified 16 wheel RECORD entries and 61 tracked sdist files against a pristine export. The sdist includes the observation probe and executable isolated launcher. The distributions are local qualification artifacts.

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `klipipe-0.3.0-py3-none-any.whl` | 39,432 | `008e43579689f492a1ea305f3589dfae7ebc0183248af8faab09b37a44a52ad2` |
| `klipipe-0.3.0.tar.gz` | 157,061 | `9f574ee3ab6276e292378535abdcb9dba50904f210a74bd192d6195537d7ce7d` |
| `SHA256SUMS` | 184 | `99c20aed98a4c329e8b2f67f874eff802a29bffcb0d49ce53b04d411381198fb` |

## Limits and review focus

This is a diagnostic observation stream. Standard Moonraker script ingress can appear before execution or survive failure. Private Klippy ingress and the Moonraker bridge can bypass the history hook. Macros, delayed actions and virtual-SD lines can run without an individual command row. A 128-entry suffix and wall-clock times cannot establish completeness. Full rollover, coincident tuples or wall-clock changes can defeat exact overlap and loss detection. Larger Moonraker frames can fail the retained 1 MiB transport cap even at the bounded count. The plain and JSON opt-in text outputs can still carry unrelated sensitive content. No raw upstream history, credentials, or host data accompanies this report.

Review the receive-order and termination races, the false-overlap cases and exact timestamps, decoded renderer safety and clipping at credential boundaries, and session exit under backpressure and signals. Check the proposed cadence limits on a low-powered native host before extending support claims. Native low-powered hosts, the hosted cross-platform matrix, and independent review remain pending. WAN behavior and concurrent observer scale were outside this qualification. No physical printer was operated. Issue #7 remains open for owner-led acceptance.

## Historical provenance clarification

The simulator results above describe the previous implementation, `ed7ce1142d0115ab967b396689e67e5b38708a0d`. The recovered local launchers identify and hash the wheel, install that file into the isolated CLI environment, check the installation, and run the two pinned probes. The previous one-CPU run invoked a scratch-instrumented copy of the probe to sample resources. The independent reviewer reproduced the upstream behavior with the then-committed source installer. That independently qualifies the source revision. The reviewer's installed-distribution test used a separately built wheel.

The current launcher preserves the source mode and accepts a specific wheel digest for installed-distribution qualification. The repository-backed single-CPU sampler replaces the scratch procedure for subsequent runs. [Reproduction commands](UPSTREAM-SIMULATION.md) · [Remediation qualification](OBSERVATION-REMEDIATION-QUALIFICATION.md)
