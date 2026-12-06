# Afterimage v0.2.0 beta remediation qualification

2026-12-06 · Local qualification for [draft PR #16](https://github.com/danielbrownjr/klipipe/pull/16)

The implementation, tests, fixtures, and runner qualified here are revision `1fae8ab9044f2314364184a87112ff0fe78dc200`, tree `5e22813c06df3a40cb956297174a5212870f01bf`. This revision follows the reviewed branch head `b3e5524f3dcfc670c90c0264d679e4b172a9b477`. The separate report and journal commit carries the handoff record. [Offline schema and comparator](https://github.com/danielbrownjr/klipipe/issues/4) · [Live capture](https://github.com/danielbrownjr/klipipe/issues/5) · [Simulator and usability](https://github.com/danielbrownjr/klipipe/issues/6)

## Review dispositions

| Finding | Disposition and evidence |
| --- | --- |
| AI-01 | Implemented Dan's Option B. The comparison displays both exact decimal values, then annotates a factor change when the same-sign normal binary64 projections are zero, one, or two representable steps apart. Zero and subnormal observations are excluded from the hint. Step counts handle unequal spacing at exponent boundaries. Counts, comparison status, and incomplete evidence precedence retain their existing meanings. The fixture compares 0.55 with 0.5500000000000002, reports one change and three equal fields, and exits 10. The annotation indicates compatibility with rounding. Cause and practical effect require separate evidence. |
| AI-02 | Clarified provenance. The original exact-wheel simulator runs used a scratch launcher and a verified wheel installation. The committed runner installs a Git archive from source. See the recovered evidence and procedure below. |
| AI-03 | Non-authorization snapshot RPC rejections report the code and an ASCII-escaped message excerpt on stderr with exit 3 and empty stdout. Configured credentials are masked before the 256-character message cap and escape conversion. Tests cover useful message text, an embedded secret crossing the clip boundary, control characters, and a bounded RPC code. Authorization retains its generic diagnostic and exit 4. An observed rejection still produces one read-only query and no G-code or retry. |
| AI-04 | The simulator runner resolves the system GCC and Python3 aliases. If a required alias crosses `/etc/alternatives`, the runner synthesizes only that path to its resolved executable already beneath read-only `/usr`. A preflight invokes both tools in the isolated mount view. The prerequisites document uv 0.13.6 and the required managed Python 3.12.16 capabilities. Synthetic toolchain verification and full pinned-stack evidence are below. |
| AI-05 | Accepted as reviewed. Exit 2 still covers invalid snapshots and invalid arguments. |

## Local verification

| Check | Result |
| --- | --- |
| Focused Afterimage and CLI preview tests | PASS. 30 tests in 9.590 seconds with a preview wheel on Linux x86-64 CPython 3.11.18. |
| Exact wheel, Linux x86-64 CPython 3.11.18 | PASS. 122 of 122 tests in 55.539 seconds. |
| Exact sdist, Linux x86-64 CPython 3.14.4 | PASS. 122 of 122 tests in 61.448 seconds. |
| Install and metadata | PASS. Both installed environments used websockets 16.1.1 and passed `uv pip check`. Both displayed help and `klip 0.2.0`. Each installed command reproduced all four example transcripts and their expected exit statuses with empty stderr. The wheel declares Python 3.10+, a single runtime dependency `websockets>=16,<17`, the `klip` entry point, and AGPL-3.0-only licensing. Both distributions contain the license. |
| Regression scope | The installed suites exercise offline comparison with network calls prohibited, one-query capture, validation, authentication and TLS, deadline and interruption behavior, narrow-terminal and hidden mobile behavior, PTYs, stream separation, execution outcomes, bounded output and no automatic replay. The existing macOS PTY corrections are inherited and exercised locally on Linux. |
| Alternatives-shaped environment | PASS on Linux x86-64. A synthetic read-only toolchain overlay reproduced exit 127 for both aliases under the old mount view. The corrected view resolved exactly the needed GCC and Python3 aliases, compiled and ran a C program, imported Python's standard library, and hid an unrelated alternatives file. The native host resolves the two paths directly. An actual Ubuntu host with both alternatives configured remains untested. |

## Isolated software-MCU qualification

Pinned revisions: Moonraker `73e8d797660c157ba5740820bef4238c5537e731` and Klipper `f7e0207c4e82c1961476874aad070b1dfc76667e`. Environment: non-root Ubuntu 26.04.1 Linux x86-64, CPython 3.12.16, GCC 15.2.0, Bubblewrap 0.11.1 and uv 0.13.6. Upstream environments use the repository's three `tests/integration/*-requirements.txt` manifests. The CLI simulator uses websockets 16.0. Both probes check distinct network, PID, mount and user namespaces, loopback-only interfaces, no external routes, and no host home, USB, or system bus access before starting the pinned stack.

The first attempt passed toolchain preflight and stopped at a local fetch because of the host's per-user `/tmp` quota. For both retries a disposable shell wrapper redirected only the runner's scratch allocation to disk-backed storage via a symlink under the expected `/tmp` path. The committed runner, probe code, namespace guards, and source revision were unchanged. The runner's recorded exit was 0 in both cases. The enclosing tool session separately surfaced exit 1. Both probe logs contain their final PASS records, and the independent post-run audit verified the frozen dependency lists and all nine installed module bytes against the exact Git revision.

- **Afterimage PASS, 26.170 seconds including setup.** The seeded state used relative coordinates and extrusion, speed factor 0.85 and extrusion factor 0.97. The leaking macro left speed factor 0.5, with exit 10 and one changed field. The corrected macro preserved all four original observations, with exit 0. Each capture matched independently queried Moonraker status. The command store held only the two deliberate seed scripts and the two macros. Both offline comparisons ran after shutdown.
- **Core upstream regression PASS, 35.146 seconds including setup.** Unknown command and explicit error-like console text, partial script effects, backend loss, pre-dispatch rejection, authorization and software emergency stop behavior satisfied the existing assertions. Both pipe and file each delivered 4,096 ordered console records and the matching completed result. The passive observer received all 4,096 events in each case. Pipe delivery took 0.504 seconds and file delivery took 0.482 seconds.

These two remediation runs establish source-revision qualification through the committed runner. The separately installed wheel and sdist suites establish artifact qualification.

### Recovered evidence for the original qualification

The earlier product candidate was `d7176e3f288ecbfcf72343c68958c13f4a5d314b`. A fresh disposable CPython 3.12.16 environment installed the SHA-256-verified wheel through `uv pip install --offline --python "$bench/cli-env/bin/python" --no-deps 'websockets==16.0' "$wheel"`. The retained launch script, install output, distribution `direct_url.json`, interpreter path and manifests establish which artifact the two earlier probes used. The wheel SHA-256 is `3b5394b307df9fd6b101140c9cf9548a1da12fa539db3cb53124df4249522bf1`. All nine installed modules also match the wheel and that revision byte for byte. The earlier Afterimage and core probes passed via the scratch launcher in 11.937 and 16.172 seconds respectively. Independent review separately reproduced simulator behavior. It provided the arithmetic restoration observation used in the rounding fixture.

## Candidate artifacts

Built from the exact candidate's Git archive with CPython 3.13.18, build 1.6.1, setuptools 82.0.1, wheel 0.46.3, packaging 26.4, and pyproject-hooks 1.3.3. Recomputed and verified all 15 wheel RECORD entries, compared the nine installed-code modules against the Git export, and confirmed 56 sdist files match that export, including 11 example files. The examples ZIP contains those fixtures and the updated exercise from the same archive. The Python distributions remain local.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `klipipe-0.2.0-py3-none-any.whl` | 35,689 | `cdf1ad5350aa59fede2b036b862961c32a57a35485be86aec8eede12d0f5ed4d` |
| `klipipe-0.2.0.tar.gz` | 133,955 | `376a637a5937a9eee5e65bfe33b0f40ae6a58781ebf3e3dc2cd3f723a1b6d2fb` |
| `SHA256SUMS` | 184 | `eccfc5e6391483c6bb9b3db5e057feea4bdc9905201d9fe730e0c96f85df1dad` |
| Examples ZIP | 5,695 | `c3ee938ec6a22e244e1d5e4bb1677fd5f208528b7fd29d58187d8510dfdcdc9e` |

## Pending acceptance

The [three-participant exercise](https://github.com/danielbrownjr/klipipe/blob/1fae8ab9044f2314364184a87112ff0fe78dc200/docs/AFTERIMAGE.md) still targets two accurate unaided reports within five minutes. The timed task now explicitly asks for the limits of causal attribution. The rounding pair is an optional follow-up. No participants were run. The final hosted matrix, including native macOS for this revision, remains pending. Simulation covers one pinned upstream pair and native Linux x86-64. Native ARM and physical printer operation remain unqualified. The snapshots sample four fields twice. A comparison cannot isolate other clients or delayed actions, recover changes between samples, or establish physical safety.

All four applicable canonical engineering references were retrieved. Complete the owner-coordinated hosted run and human usability exercise before considering promotion.
