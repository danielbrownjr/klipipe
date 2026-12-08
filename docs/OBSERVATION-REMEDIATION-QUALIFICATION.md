# Klipipe v0.3.0 observation remediation qualification

[Draft PR #17](https://github.com/danielbrownjr/klipipe/pull/17) · [Issue #7](https://github.com/danielbrownjr/klipipe/issues/7)

**Local disposition:** PASS for the scoped remediation and exact local software qualification. The reviewed draft began at `b93190e54a2c80894f85ad147354e8de7d9aeaf7`. The prior tested implementation was `ed7ce1142d0115ab967b396689e67e5b38708a0d`, tree `65dbcbf4b42a036af1f3df11e12ddc5dc2b750d6`. The remediation code, tests and build input are `1f441840e7cbe8a35df021cc4d06c34a7b595e12`, tree `93265a9b7e7a44eda0a16107249172d1502d8898`, against released main `75aa51afe4e140df8cb73b9b92bb16635abaf67f`. A follow-up documentation commit records qualification. All four canonical references resolved.

## Finding dispositions

| Finding | Disposition and evidence |
| --- | --- |
| OBS-R-001 | Disabled WebSocket compression on the common direct connection. No mode offered or negotiated deflate in the five-mode regression. The exact wheel passed the nine Linux loopback stress cases, with both controlled signal latencies below 2 s and every sampled peak below 64 MiB. The 1 MiB incoming message and 4 MiB stdout backlog limits are unchanged. |
| OBS-R-002 | Established-session timeouts, protocol failures and RPC rejections emit a final `observation_gap` with `reason: session_failed`, `missing: null`, and `action: terminate` when output is usable. Closed transport keeps `transport_lost` and exit 3. A query authorization rejection emits the payload-free marker and generic stderr with exit 4. A rejected HTTP upgrade has no in-band observation. The marker is idempotent, and admitted earlier events retain receive order. Observable output failure takes precedence over simultaneous upstream failure. Signals preserve 130 and 143 and follow the existing shutdown path. |
| OBS-R-003 | Observation and snapshot share the bounded RPC diagnostic formatter. Credentials are masked before the 256-character message clip and ASCII-safe JSON escaping. Codes outside the signed 32-bit range are represented as `out-of-range`. Malformed error codes give a protocol diagnostic. Generic authentication messages and snapshot behavior are preserved. Raw peer error text stays out of observation events. |
| OBS-R-004 | A single ordinary decode still classifies every frame and matches replies by ID. Only a successful matched history reply is decoded again with Decimal. The ordinary decoded object is discarded before that pass. Exact time equality and display, duplicate-key rejection, bounds and receive order remain intact. Extreme exponents in unrelated frames retain ordinary behavior. The matched-history equivalent is rejected when invalid. |
| OBS-R-005 | Documented `redacted: true` as a match in the original unabridged text, even when the match is outside the emitted excerpt. Regression cases cover clipping boundaries, repeats, and the hidden tail. Configured-credential masking does not cover unrelated secrets. |
| OBS-R-006 | Documented empty-to-full ambiguity. A full 128-entry window after an empty baseline can yield `first_retained` commands without a gap. Exactly 128 arrivals and a larger burst with evictions both fit those observations. No unknown count is estimated and reconciliation is unchanged. |
| OBS-R-007 | Recovered the former wheel and sampler procedures, clarified the historical record, and added an exact-wheel mode and active resource sampler to the committed isolated runner. It verifies the digest before staging and again after copying, verifies wheel and installed module bytes against the source archive, and records version, entry point and artifact origin. The one-CPU mode verifies inherited affinity for the probe, CLI and Moonraker. |

The accepted observer still polls one 128-row history window per second, with one outstanding bounded read, metadata-only output by default, independent live responses, and manual fresh-baseline reconnect. A history record does not establish client identity or command execution. No observation absence or gap pattern proves completeness.

## Review evidence and regression results

The complete independent review and journal were read. The supplied ZIP matched SHA-256 `e334a77604ca6302ab0aabe72a4549bb79418e215c18e1187fe158a2244f33ac`. The three directory markers and 58 regular files passed structural and ZIP CRC checks. All 57 payload digests match the internal manifest. The manifest's listed self-digest does not match the shipped manifest, so that entry was excluded from the payload check. The supplied Python scripts were inspected as text. Independent reproduction below refers only to the reviewer's reported source and package results. The new stress and simulator measurements come from the local remediation run.

| Check | Actual result |
| --- | --- |
| Preview targeted remediation | PASS, 37/37 on installed CPython 3.11.18 preview, 25.449 s. This includes the five-mode compression handshake, malformed or extreme numbers, gap ordering and failure precedence, redaction, and first-retained boundaries. |
| Exact wheel, Linux x86-64 CPython 3.10.22 and websockets 16.0 | PASS, 159/159, 150.027 s. |
| Exact sdist, Linux x86-64 CPython 3.14.4 and websockets 16.1.1 | PASS, 159/159, 88.299 s. |
| Released v0.2.0 suite unchanged, run against the exact wheel on CPython 3.10.22 | PASS, 122/122, 98.320 s. |
| Packaging and Afterimage | PASS on both installs. `klip 0.3.0`, visible observation flags, narrow terminal tests, installed entry point and ten byte-identical runtime modules. AGPL-3.0-only license and one runtime dependency `websockets>=16,<17` preserved. Both installed dependency checks passed. The four Afterimage examples match golden stdout with empty stderr and exits 10, 0, 11 and 10, including the rounding annotation. |

## Loopback flood qualification

The same committed Linux stress fixture used both the previously approved wheel and the exact remediation wheel on CPython 3.11.18 and websockets 16.0. It sent identical synthetic 60,000-character notifications as fast as the peer and loopback accepted them. The uncompressed WebSocket application payload was 60,069 bytes per notification. RSS was sampled every 20 ms, and signals were scheduled three seconds from the start of the flood. Latency is monotonic signal-to-process-exit time. The probe measures application size, not compressed wire size. The original candidate offered and negotiated `permessage-deflate` when the peer supported it. The exact candidate's offer and negotiation were absent even with the same server setting.

| Text output and termination | Compressed baseline peak KiB | Baseline elapsed / after signal | Remediation peak KiB | Remediation elapsed / after signal | Exit |
| --- | ---: | ---: | ---: | ---: | ---: |
| /dev/null, SIGTERM | 131,776 | 7.754 s / 4.752 s | 30,568 | 4.063 s / 1.059 s | 143 |
| /dev/null, SIGINT | 131,840 | 7.809 s / 4.790 s | 30,836 | 4.070 s / 1.058 s | 130 |
| Unread stdout, SIGTERM | 135,920 | 6.130 s / 3.110 s | 35,344 | 3.090 s / 0.081 s | 143 |
| Unread stdout, SIGINT | 136,008 | 6.010 s / 3.008 s | 35,572 | 3.172 s / 0.169 s | 130 |
| Unread stdout, no signal | 136,660 | 9.264 s | 35,276 | 5.962 s | 1 |

The separate old-wheel reference with server compression disabled measured 30,656 and 30,388 KiB peak RSS, and 1.057 and 1.075 s to exit after SIGTERM and SIGINT with stdout to /dev/null. The exact wheel passed all nine cases. Captured text JSON Lines peaked at 1,188 bytes per record. Metadata capture peaked at 169 bytes with zero text fields across 15,721 received response events. The no-reader case kept the pipe unread, reported the output budget on stderr and exited 1. The two signaled no-reader cases exited 143 and 130. Frame limits and deterministic transport tests remain part of the regular suite, and empirical RSS and timing limits stay in this standalone fixture.

These controlled local results meet the proposed 64 MiB and 2 s text-to-/dev/null thresholds. They show material improvement versus the compressing baseline and are consistent with its plain-peer reference. They do not assert production throughput or a bound for arbitrary CPU and output conditions.

## Exact upstream software-MCU qualification

| Upstream pair | Exact Moonraker / Klipper commits | Local result |
| --- | --- | --- |
| Pinned | `73e8d797660c157ba5740820bef4238c5537e731` / `f7e0207c4e82c1961476874aad070b1dfc76667e` | PASS, exit 0. 72/72. 23:38:04–23:39:16 UTC. |
| Stable | `985c1d0bbeb90bc057d34a232c9dc3b05e0c6c8d` / `c9559fa04ec6b11fb1a9a1610903546319fcf310` | PASS, exit 0. 72/72. 23:39:16–23:40:31 UTC. |
| Pinned, one CPU | `73e8d797660c157ba5740820bef4238c5537e731` / `f7e0207c4e82c1961476874aad070b1dfc76667e` | PASS, exit 0. 72/72. 23:40:31–23:41:50 UTC. |

The committed isolated runner verified the artifact SHA, archive source bytes, installed source bytes and installed entry point before starting each upstream bench. It ran rootless Bubblewrap 0.11.1 with separate network, PID, mount and user namespaces, loopback only, CPython 3.12.16, GCC 15.2.0 and uv 0.13.6. It used the existing pinned dependency manifests and published no captured command history. No physical printer or production peer was contacted.

Each configuration ran three phases with 24 eligible submissions at 0.37-second spacing. The phases start 0.10, 0.45 and 0.79 seconds after the initial baseline. Delay is the local monotonic interval from submission to receipt of CLI stdout. The nearest-rank p95 is item 23 of 24. The relay measures uncompressed application JSON and upstream query RTT without framing, transport upgrades, LAN or TLS overhead. Every phase met the 1.5-second p95 target and recovered all 24 markers.

| Pair and phase | Markers | Nearest-rank p95 | Query RTT median | CPU ticks CLI / Moonraker | Peak RSS CLI / Moonraker |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pinned, 0.10 s | 24/24 | 936.438 ms | 0.724 ms | 2 / 5 | 32,764 / 62,484 KiB |
| Pinned, 0.45 s | 24/24 | 897.038 ms | 0.774 ms | 4 / 5 | 32,624 / 62,496 KiB |
| Pinned, 0.79 s | 24/24 | 922.665 ms | 0.737 ms | 2 / 5 | 32,804 / 61,996 KiB |
| Stable, 0.10 s | 24/24 | 941.649 ms | 0.704 ms | 2 / 5 | 33,312 / 63,036 KiB |
| Stable, 0.45 s | 24/24 | 897.865 ms | 0.675 ms | 3 / 5 | 33,332 / 63,040 KiB |
| Stable, 0.79 s | 24/24 | 928.777 ms | 2.173 ms | 5 / 10 | 33,396 / 63,040 KiB |
| Pinned, one CPU, 0.10 s | 24/24 | 949.145 ms | 1.291 ms | 3 / 9 | 32,760 / 62,552 KiB |
| Pinned, one CPU, 0.45 s | 24/24 | 895.056 ms | 0.617 ms | 3 / 5 | 32,624 / 62,556 KiB |
| Pinned, one CPU, 0.79 s | 24/24 | 932.459 ms | 2.371 ms | 4 / 11 | 32,808 / 62,556 KiB |

Pinned measured 10,766–11,224 reply bytes and 0.528–2.369 ms upstream RTT through the timed windows. Stable measured 10,770–11,215 reply bytes and 0.508–2.358 ms upstream RTT through the timed windows. Pinned, one CPU measured 10,763–11,219 reply bytes and 0.523–3.616 ms upstream RTT through the timed windows.

The short idle control uses the same bench with `--follow` and `--observe` over a prefilled store. CPU counters are process user plus system ticks at 100 Hz. Peak RSS is the largest 100 ms sample, so brief spikes may be missed. The CPU and RSS values include background work and are comparative samples, not per-feature allocation measurements.

| Workload | History reads | Reply application bytes | CPU ticks CLI / Moonraker | Peak RSS CLI / Moonraker |
| --- | ---: | ---: | ---: | ---: |
| Pinned, follow | 0 | 0 B | 0 / 2 | 32,400 / 62,472 KiB |
| Pinned, observe | 5 | 53,830 B | 1 / 2 | 32,764 / 62,476 KiB |
| Stable, follow | 0 | 0 B | 0 / 1 | 32,996 / 63,024 KiB |
| Stable, observe | 5 | 53,850 B | 1 / 2 | 33,144 / 63,028 KiB |
| Pinned, one CPU, follow | 0 | 0 B | 0 / 0 | 32,400 / 62,540 KiB |
| Pinned, one CPU, observe | 5 | 53,815 B | 1 / 2 | 32,664 / 62,544 KiB |

All three runs also passed controlled HTTP and WebSocket ingress, untracked bridge and PTY responses, silent/repeated/multiline/failing scripts, concurrent and interrupted submitters, delayed history with independent live output, rollover and re-baseline, and restart paths. Qualification retained the required exact marker threshold without claiming native embedded accuracy.

## Package hashes and reproduce

Source archive SHA-256 `8d29d5783f3783d2a1c5f401ad8b5da1e500b929cf949a6f7b16d531125df94b`. The archive identifies the exact commit. The wheel RECORD verified all 16 entries. The sdist has 64 matching tracked files including the isolated probe, verifier, and stress fixture, plus eight generated metadata files.

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| `klipipe-0.3.0-py3-none-any.whl` | 39,668 | `4d9a1de60047809e7ae260cf73bde01bd2a0c5a6e5da6a290d7743850184f578` |
| `klipipe-0.3.0.tar.gz` | 172,146 | `76a50f08cb6124ccb0a6da06887ee8dc3f1eb8c449f6cc0d0c1d6b9ee7410e6c` |
| `SHA256SUMS` | 184 | `481d2afa13b432832ff69840ae51592b6be5ad598125ae27cbec4e3428d69ec5` |

To repeat the procedure on the inspected development host, prepare a disposable scratch directory and a CPython 3.13.18 build environment. Pin build 1.6.1, setuptools 82.0.1, wheel 0.46.3, packaging 26.4 and pyproject-hooks 1.3.3 in that environment. Export the exact revision with `git archive REV`, verify its embedded commit with `git get-tar-commit-id`, and extract it into the disposable source path. Run `python -m build --no-isolation --outdir DIST SOURCE`. Generate and check SHA256SUMS over the wheel and sdist. Rebuilt bytes can differ even with identical source, so record the digest for the particular build.

From a checkout of the candidate, run the committed source or exact installed-wheel procedure as appropriate.

```bash
tests/integration/run-upstream.sh --observe "$revision"
tests/integration/run-upstream.sh --observe --wheel "$wheel" --wheel-sha256 "$wheel_sha256" "$revision"
tests/integration/run-upstream.sh --observe-stable --wheel "$wheel" --wheel-sha256 "$wheel_sha256" "$revision"
tests/integration/run-upstream.sh --observe --wheel "$wheel" --wheel-sha256 "$wheel_sha256" --single-cpu "$revision"
```

The previous independent review used the source command on the prior product SHA. The previous implementation's installed-wheel and one-CPU sampler runs were reconstructed from the retained local launchers and logs. This remediation reruns the exact new wheel using the committed path. Those are separate provenance claims. [Full prerequisites and measurement procedure](UPSTREAM-SIMULATION.md)

To reproduce local flood measurements, use a disposable Linux Python 3.11.18 environment with websockets 16.0 and an installed `klip` next to it. Run the standalone probe first on the approved wheel with `--server-compression deflate`, and again with `--server-compression none` as a plain-peer control. Use the same probe on the exact candidate wheel with the limits enabled.

```bash
python tests/integration/observe_flood.py "$candidate_klip" \
  --server-compression deflate --require-no-negotiation \
  --max-rss-mib 64 --max-signal-seconds 2
```

## Remaining acceptance

Exact-head hosted qualification, native low-powered Linux qualification and owner-led promotion assessment remain outstanding. The constrained x86-64 run exercises logical CPU affinity, not native embedded hardware or WAN conditions. The changes disable compression and narrow exact decoding at an already matched reply. They add a final failure event without changing request scheduling, history overlap, or the observer's data scope. Exact local tests cover the changed termination and receive-order boundaries. There is no evidence here of a material architecture change requiring a new independent review. Sara and Dan retain that decision. Issue #7 stays open.
