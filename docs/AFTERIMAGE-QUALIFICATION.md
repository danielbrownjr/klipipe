# Afterimage v0.2.0 candidate qualification

2026-12-06 · Klipipe Afterimage · Local and simulator qualification

The exact implementation, fixtures and test revision is `d7176e3f288ecbfcf72343c68958c13f4a5d314b` on `feature/afterimage`, based on released v0.1.1 at `ccbdb241fc9be5050c67df459300bf5397867928`. The subsequent commit records qualification and delivery. v0.2.0 is provisional. [Offline schema and comparator](https://github.com/danielbrownjr/klipipe/issues/4) · [Live capture](https://github.com/danielbrownjr/klipipe/issues/5) · [Simulator and usability](https://github.com/danielbrownjr/klipipe/issues/6)

## Observed qualification

| Evidence | Result |
| --- | --- |
| Installed wheel, native Linux x86-64 CPython 3.11.18 | **PASS.** 115 of 115 tests in 44.480 seconds. |
| Installed source distribution, native Linux x86-64 CPython 3.14.4 | **PASS.** 115 of 115 tests in 46.735 seconds. |
| Offline validation and comparison | **PASS.** Tests distinguish 0, 10 and 11 from invalid documents and I/O errors. They cover malformed and truncated JSON, unsupported version, wrong types, duplicate keys, nonfinite and out-of-range numbers, exact small decimal differences, stable order, bounded files, and mixed change and missing data. A socket audit hook forbids networking in offline CLI tests; invalid endpoint settings and conflicting credential variables were ignored. |
| Live query and output boundary | **PASS.** The loopback mock observed exactly one authenticated `printer.objects.query` with the four projected fields and no script RPC. Tests verify status shape, missing and ill-typed fields, interleaved console broadcasts, extra peer fields, authorization, timeouts, disconnect, interruption, and omission of credentials, scripts and peer content from the artifact. |
| Existing product regressions | **PASS.** Installed suites retain one-shot and multiline scripts, follow, interactive, PTY resize and interrupt handling, JSON Lines, exit outcomes, auth/TLS and masking, buffering and no replay. The unlisted terminal override remains unlisted and tested. |
| Human usability | **Pending.** The exercise for three macro authors or maintainers is ready. No participants ran it during this sprint. The acceptance target remains two accurate unaided reports within five minutes. |

Both local installs used websockets 16.1.1, passed `pip check`, and reported `klip 0.2.0`. The existing v0.1.1 macOS PTY corrections are inherited. This candidate had no hosted CI, native macOS or native ARM run during the sprint.

## Exact-wheel simulator

The pinned bench used Moonraker `73e8d797660c157ba5740820bef4238c5537e731`, Klipper `f7e0207c4e82c1961476874aad070b1dfc76667e`, a Linux-process software MCU, Linux x86-64, CPython 3.12.16, websockets 16.0, GCC 15.2.0, Bubblewrap 0.11.1 and uv 0.13.6. The bench checked the pinned dependency manifests and verified separate network, PID, mount and user namespaces, with loopback as the only network interface. Both probes used the exact built wheel below through a scratch launcher. The retained installation log and the disposable environment's `direct_url.json` identify the same checksum-verified wheel. The installed entry point's interpreter came from that environment, which the scratch Bubblewrap command mounted read-only. All nine installed module files also match the wheel and the pinned Git revision byte for byte.

The retained procedure used a fresh CPython 3.12.16 environment. It ran `uv pip install --offline --python "$bench/cli-env/bin/python" --no-deps 'websockets==16.0' "$wheel"`, checked the install, then invoked both committed probe scripts through the scratch launcher. The committed `run-upstream.sh` workflow instead installs the requested Git archive from source. Source installation confirms behavior against a revision, while installed module equality confirms code equivalence. The verified wheel checksum and installation record establish the distribution identity for the scratch runs.

- **Afterimage PASS, 11.937 seconds.** The same non-default starting state was set before both runs. Both absolute-mode booleans were false, speed factor was 0.85 and extrusion factor was 0.97. The leaking macro changed the speed factor to 0.5, producing exit 10 and `1 changed, 3 equal, 0 unavailable`. The corrected macro restored all observations, producing exit 0 and `0 changed, 4 equal, 0 unavailable`. Independent Moonraker status matched each capture. Its G-code store contained only the two intentional seed scripts and two demo macros. Comparisons ran after the stack stopped, with empty stderr.
- **Existing upstream probe PASS, 16.172 seconds.** Authorization, rejected versus interrupted execution, simulated shutdown and unknown-command behavior passed. Both the pipe and file received all 4,096 ordered records and the matching completed result. Each passive observer also received 4,096 records. Pipe and file delivery took 0.507 and 0.517 seconds respectively.

The repository examples include captures from the rehearsal on the pinned bench, plus a clearly labeled synthetic incomplete pair. The exact candidate repeated the simulator outcome above. Use the [worked examples and exercise](AFTERIMAGE.md) to reproduce or facilitate the pending human acceptance check.

## Package evidence

Built from a Git archive with CPython 3.13.18, build 1.6.1, setuptools 82.0.1, wheel 0.46.3, packaging 26.4 and pyproject-hooks 1.3.3. All 15 RECORD entries, nine wheel modules and 52 tracked sdist files matched the built and archived source. The sdist includes eight example files and the executable simulator runner. The package remains AGPL-3.0-only with the `klip` entry point, Python 3.10 or newer, and `websockets>=16,<17` as the single runtime package. The qualified artifacts remained local.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `klipipe-0.2.0-py3-none-any.whl` | 35,173 | `3b5394b307df9fd6b101140c9cf9548a1da12fa539db3cb53124df4249522bf1` |
| `klipipe-0.2.0.tar.gz` | 125,368 | `9c6e30fcfad6abe70496602f907ad6a60fc2cdd3a47102d565a08fa445ff90dc` |
| `SHA256SUMS` | 184 | `1e0c992a496afea486e4789339b5d7ba435c04b793e4393febae3c38ccdbb741` |
| Examples ZIP | 4,407 | `4bb625d644ab0c7e766039aa2849ddfd31471d1d250c183e6bcf2ff82414ca10` |

## Acceptance limits

Capture samples four values once. Manual bracketing does not establish causality, exclude a transient change, account for other clients, or certify motion or physical safety. The simulator covers one pinned upstream version pair. No physical printer was operated. Independent review, human usability, and the consolidated hosted qualification remain pending for Sara and Dan. All four applicable canonical engineering references were retrieved.
