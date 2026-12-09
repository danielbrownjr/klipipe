# Klipipe Supersprint WP2 · Qualification and reproducibility

The exact starting checkpoint is `b03c46084ef0f8fe8def960ceb5759c06712c62d`. The qualification candidate and build input is `c8b4bc26c8ab818316a824b4583bc3574f7cc49c`, tree `7b8146be9074cfb96ec592a397a512d9abda2162`. The branch stacks on the frozen `feature/observe` branch and keeps production package source byte-identical to WP1. PR #17 and released main stay at their authorized revisions.

## Disposition

| Issue | WP2 evidence |
| --- | --- |
| #12 | Added an opt-in portable recorder with explicit operator provenance. It records exact revision, artifact identity, installed metadata and dependency versions, OS/machine/bitness, interpreter, test outcomes, skips, UTC times, child CPU and normalized process RSS. Seven focused checks passed on both Python 3.10 and 3.14. A disposable real pip setup verified the archive identity requirement and the four recorder checks. The public contributor proposed a matrix and recorder. The owner accepted hosted native ARM64 evidence and no implementation PR was available. The owner’s ARMv7 v0.2.0 result remains an installation and feature smoke, with full ARMv7 and Linux ARM64 matrix rows unexecuted here. [Issue #12](https://github.com/danielbrownjr/klipipe/issues/12#issuecomment-7467494500) |
| #14 | Updated installation examples to the published v0.2.0 Afterimage beta. Both annotated release tag targets and all six downloaded assets verified against release metadata and retained bytes. The v0.1.1 hosted job logs record seven passes of 92 tests on `4845275d86bb7112d01b49218fce81e0ff663121`, with no Node deprecation match. Historical macOS failures remain on record. Blink 8/8 is owner-reported. The owner also observed external STATUS responses and silent-command absence in follow. Three-participant Afterimage acceptance is pending. [Final CI](https://github.com/danielbrownjr/klipipe/actions/runs/47682627214) · [v0.1.1](https://github.com/danielbrownjr/klipipe/releases/tag/v0.1.1) · [v0.2.0](https://github.com/danielbrownjr/klipipe/releases/tag/v0.2.0) |
| #15 | Six scripted and queue-boundary regressions, a slow-quantum probe and the resource benchmark. The pinned private software-MCU run passed the source-revision output checks on documentation checkpoint `57fe25e26cab2eed19cf12fe316ef5ff443a4931`. Both pipe and file carried all 4,096 rows and a completed result. Retained WP1 simulator evidence covers the named stable pair. Slow, abrupt and unread sinks, final partial records, reserve, fallback, deadlines, peer closure and signals were exercised. No product change warranted. [Drain findings](https://github.com/danielbrownjr/klipipe/blob/feature/qualification-infrastructure/docs/OUTPUT-DRAIN-QUALIFICATION.md) |

In three tiny-reader trials, 1,024-byte reads at 400 ms intervals made downstream progress, but the pending kernel write did not complete within the idle budget. Each session exited 1 in 3.077–3.290 s, sent a partial stdout record and preserved one completed/incomplete stderr result. A larger progressing reader delivered every record. Treat sub-write progress as an existing policy limit. A future pipe-quantum study could measure responsiveness against syscall cost, with whole-record delivery still constrained by the OS and the reader.

## Exact installed qualification

- Installed wheel, Linux x86-64 CPython 3.10.22, websockets 16.0. PASS, 172/172 in 79.147 s.
- Installed sdist, Linux x86-64 CPython 3.14.4, websockets 16.1.1. PASS, 172/172 in 84.004 s.

Both installations verified the runtime dependency count, AGPL-3.0-only license, entry point, ten module bytes, and installed help/version. A fixture invocation initially used the simulator verifier under CPython 3.10, which lacks `tomllib`. Reverification used a standard-library artifact/module comparison on both installed targets. No runtime dependency was added. Build tools were CPython 3.13.18, build 1.6.1, setuptools 82.0.1, wheel 0.46.3, packaging 26.4 and pyproject-hooks 1.3.3.

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| klipipe-0.3.0-py3-none-any.whl | 39,764 | `03a7eeaf47ec7c7413bd1f8a9fd86924e6006e604d18eb9b2d3ab5de8370b330` |
| klipipe-0.3.0.tar.gz | 200,568 | `81fc4abd843bb9bbd1738ca960246b556927a59df6647ebc6b59dd077c51f6e6` |
| SHA256SUMS | 184 | `b6f3fc0a23ca984def9a10b79ba9c1c37d558c8c67a8191ff889e756287979d7` |

The source archive embeds the qualified commit, SHA-256 `762950e9dad84210c9301dca9d18bd863475b92b30c7f705d34b4adaf3a945c6`.

## Benchmark

The same benchmark wheel supplied by WP1 was independently verified against all ten installed module bytes. The runtime files are unchanged in WP2. Two complete matrices ran. The first reached 36/36 but the output wrapper exited 1 on a reserved zsh variable after recording the final verdict. The stricter final run returned 0. A wrong-wheel control stopped before opening a loopback connection.

Final session 2026-12-09T00:08:42.654659+00:00 to 2026-12-09T00:09:59.802625+00:00. All 36/36 trials passed and the runner returned exit 0. Raw JSON Lines SHA-256 `413053f0dbcc8d0642cb06bf264aa5293d1b3cd72f14f7b513e6ee1b10d62c43`. Runner SHA-256 `f1c776003ed737a31b1cab914f64403bbb68f841d0d55df352179072abd67d21`.

| Case | Passed | Elapsed s p50 / max | Client CPU ms p50 / max | Harness CPU ms p50 / max | Highest sampled client RSS KiB | Max application bytes request / reply / notification | Local live lag ms p50 / p95 / max (n) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| idle-follow | 3/3 | 2.475 / 2.484 | 118.08 / 118.73 | 107.70 / 111.84 | 26,244 | 74 / 52 / 0 | — |
| idle-metadata | 3/3 | 2.491 / 2.494 | 128.95 / 129.26 | 114.15 / 115.52 | 26,392 | 255 / 24,729 / 0 | — |
| idle-text | 3/3 | 2.481 / 2.490 | 120.96 / 121.43 | 113.41 / 113.99 | 26,768 | 255 / 24,729 / 0 | — |
| low-follow | 3/3 | 2.476 / 2.481 | 124.24 / 131.76 | 116.89 / 123.06 | 26,224 | 74 / 52 / 3,468 | 1.73 / 1.86 / 1.95 (36) |
| low-metadata | 3/3 | 2.475 / 2.491 | 139.32 / 140.90 | 121.13 / 126.31 | 26,384 | 255 / 29,582 / 3,468 | 1.83 / 1.95 / 2.06 (36) |
| low-text | 3/3 | 2.487 / 2.492 | 149.64 / 156.56 | 120.44 / 122.86 | 26,304 | 255 / 29,582 / 3,468 | 2.26 / 2.42 / 2.42 (36) |
| burst | 3/3 | 2.481 / 2.499 | 183.13 / 200.90 | 118.71 / 123.13 | 27,476 | 255 / 78,745 / 110,976 | 31.65 / 49.82 / 54.06 (1152) |
| slow | 3/3 | 2.516 / 2.522 | 247.71 / 274.29 | 144.50 / 175.07 | 29,780 | 255 / 1,071,001 / 666,400 | 628.35 / 1029.37 / 1123.70 (480) |
| constrained | 3/3 | 2.496 / 2.510 | 148.04 / 161.63 | 56.07 / 120.76 | 26,320 | 255 / 29,582 / 3,468 | 1.27 / 3.28 / 3.67 (36) |
| large | 3/3 | 0.373 / 0.376 | 148.54 / 149.65 | 20.97 / 21.11 | 29,804 | 85 / 8,243 / 2,097,153 | 6.91 / 8.00 / 8.00 (3) |
| failure | 3/3 | 0.247 / 0.247 | 124.51 / 124.56 | 7.02 / 7.22 | 26,300 | 85 / 8,243 / 0 | — |
| concurrent | 3/3 | 2.710 / 2.745 | 474.65 / 600.04 | 212.36 / 219.49 | 26,404 | 765 / 88,113 / 10,404 | 1.90 / 2.47 / 3.26 (108) |

CPU is process user plus system. The concurrent client CPU figures sum all three clients. RSS is per process sampled at 20 ms, and app bytes exclude wire framing. Latency is from synthetic live response send to local stdout read, with the timed slow sink included. This measures a different path from Moonraker history detection. Startup and shutdown are included in elapsed and CPU measurements. Results characterize Linux x86-64 loopback. A single eligible CPU constrains scheduling, while native embedded performance remains untested. [Benchmark procedure](https://github.com/danielbrownjr/klipipe/blob/feature/qualification-infrastructure/docs/OBSERVATION-BENCHMARK.md)

## Handoff

Baseline exact-wheel and extra simulator runs are retained with their own provenance. Review the recorder’s evidence boundaries, drain limitations and benchmark reproduction independently of runtime behavior. Confirm hosted native Linux ARM64 and full native ARMv7 qualification later. No physical system, hosted run, release, merge or issue closure was performed for this package.

## Independent-review follow-up

Review head `5eba2f64051d6730128031d337ac2c454cd717b0` was accepted as an
evidence package. The follow-up preserves production source and the original
results above.

| Finding | Disposition |
| --- | --- |
| WP2-R-001 | Documented output-drain policy limit. No production change. The review reproduced the three tiny-reader cases and their completed/incomplete fallback. |
| WP2-R-002 | The benchmark labels the source revision as operator-reported and records the digest of each installed wheel module. A loopback smoke supplied an intentionally false all-zero source value. The configuration labeled it correctly, the ten independently calculated module digests matched, and the one selected trial passed. |
| WP2-R-003 | The recorder now emits a required-evidence `qualified` flag. Skipped, incomplete, emulated, and uncertain runs cannot set it. Existing exit codes are unchanged. Focused tests passed 8/8 on CPython 3.10.22 and 3.14.4. |
| WP2-R-004 | The qualified distribution bytes and digest manifest are identity evidence. Rebuilding from the same source can verify Git archive and module equivalence. [Build and retention procedure](QUALIFICATION-ARTIFACTS.md) |
| WP2-R-005 | Open platform gap. Native ARM64, ARMv7 and macOS recorder rows remain outstanding. Existing published ARMv7 smoke and emulation evidence keep their original scope. |

In the 2026-12-09T04:43:23Z–04:43:25Z reproducibility experiment, two clean
extractions of the recorded WP2 source archive used the existing pinned CPython
3.13.18 build environment and `SOURCE_DATE_EPOCH=1796774969`. The two wheels
matched at `b56d47894a6b85e55efa7a403b0c159a0a4dd669cc555bf94eb9d47b6be07030`.
The sdists differed at
`c6b35bd3e29920a488ed561b814b704569c6453f6504615180a6cd948b3977f1` and
`79dd4b3cd9308bb1b5088a9086b0392d6a19bc5d34e62dc97847561d145426fc`.
Their member names and file contents matched. The gzip header timestamps and
decompressed tar bytes differed. These were reproducibility experiments and
the originally qualified distribution identities above remain authoritative.
