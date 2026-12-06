# Klipipe Sprint 3 qualification

## Scope and candidate

The local v0.3.0 implementation is commit `94fd87b3f7a5fee35ec7839477a4bf48195e315e`. Tests installed the exact Git archive. The starting documentation commit was `d0249eceb69351afa4f2e0997ac802601e03a9b5`, with Sprint 2 implementation `ca420e5c116892a9ce816f1dfea3cf37d6ad28b5`. The implementation and tests were identical across those Sprint 2 commits. This sprint used disposable environments, loopback, and a software MCU. No physical printer was used.

## Findings disposition

| Finding | Assessment | Evidence and disposition |
| --- | --- | --- |
| F-13 · Unknown command and successful RPC | Upstream semantics, documented | Exact simulator checks observed an unknown command, a separate error-formatted console message, a later script marker, and exit 0. JSON `completed` still means a matched RPC OK. Shared console text cannot prove the outcome of a particular script line. |
| F-14 · Output backpressure | Defect, remediated | The baseline missed deadline and signal expectations until the reader drained. Dedicated raw descriptor workers now isolate stdout and stderr from the WebSocket event loop without changing inherited flags. Bounded queues and drain deadlines prevent indefinite waits on termination. Installed tests cover deadline, signals, merged streams, peer closure, overflow, and result preservation. The separate real-process probe also passed with stdout unread. |
| F-15 · Keepalive attribution | Diagnostic defect, fixed | A real loopback peer withheld Pong. The exact candidate sent Close 1011 at 40.170 s, exited 3 at 41.206 s, and attributed the close to its own keepalive timeout. The baseline incorrectly blamed the peer. Remote and locally initiated closes and unframed transport loss now have separate diagnostics. |
| F-16 · Closed stdin | Defect, fixed | One-shot stdin input and interactive mode exit 1 before connecting when fd 0 is closed. Commands supplied in argv and follow mode still work with closed stdin. The installed test asserts that stdin-dependent modes send zero RPCs. |
| F-17 · Invalid input encoding | Defect, fixed | Baseline one-shot stdin and argv could forward surrogate-escaped data. Both now reject invalid UTF-8 before connecting. Interactive mode rejects an invalid line and withholds later lines. Earlier valid lines can already have executed. Tested with raw invalid bytes and a valid preceding non-ASCII line. |
| F-18 · JSON message inconsistency | Schema defect, fixed | Known and unknown upstream RPC errors carry the peer's message with credential masking in `message`, and the numeric code separately in `rpc_code`. The human-readable diagnostic retains the code prefix. |
| F-19 · IPv6 test portability | Fixture defect, fixed | Reproduced an environment with `socket.has_ipv6=True` and unsupported IPv6 socket creation where the original assertion failed despite successful IPv4 completion. The fixture now simulates failures at connection-attempt level and keeps real IPv4 RPC completion in both cases. Passed on CPython 3.10–3.14. |
| F-20 · Outcome granularity | Added explicit pre-dispatch evidence | Known authorization and offline Klippy rejections include `"dispatch": "rejected"` without changing exit codes. The simulator observed a definitive RPC 400 after an earlier marker and before a later one. Absence of the field provides no guarantee of a clean retry. In-flight backend loss continues to report unknown. |
| F-21 · Integration reproducibility | Qualification gap, addressed | Added an executable Git-checkout runner and three pinned dependency manifests. It verifies private network, mount, user and PID namespaces and the simulated MCU pseudo-terminal. The runner passed on exact Sprint 2 baseline and Sprint 3 candidate. |
| F-22 · Documentation | Addressed | Documented separate deadline and drain behavior, cleartext credentials to literal loopback and the hostname rule, and OS argument-size versus server and in-memory bounds. |
| F-23 · Emergency semantics | Upstream distinction, documented | In the simulator, ordinary queued shutdown waited 2.796 s, behind the active dwell. The separate upstream stop replied in 0.004 s and an active motion wait still completed its RPC as the simulator reached shutdown. Observed behavior depended on when the stop arrived. Klipipe retains the ordinary script interface and reports RPC outcomes independently of machine state. |

## Verification

| Evidence | Configuration | Result |
| --- | --- | --- |
| Installed wheel and loopback mocks | Linux x86-64, CPython 3.10.22, 3.11.18, 3.12.16, 3.13.18 and 3.14.4, websockets 16.0 | **PASS.** 60 of 60 per interpreter. Dependency checks passed. |
| Pure-Python transport | Linux x86-64, CPython 3.14.4, pure websockets 16.0 | **PASS.** 60 of 60. Verified the native speedups module was absent. |
| Installed source distribution | Linux x86-64, CPython 3.14.4, isolated version-pinned build/install | **PASS.** 60 of 60, installed Bash help/version and dependency check. The sdist included the runner and manifests. |
| ARMv7 and ARM64 userspace | CPython 3.13.18, pure websockets 16.0, QEMU 10.2.1 plus PRoot 5.4.0, loopback-only Bubblewrap | **PASS in serial.** ARMv7 60 of 60 in 171.339 s, ARM64 60 of 60 in 179.552 s, zero skips. |
| Committed real upstream harness | Linux x86-64, CPython 3.12.16, Moonraker `73e8d797660c157ba5740820bef4238c5537e731`, Klipper `f7e0207c4e82c1961476874aad070b1dfc76667e`, Linux-process software MCU | **PASS.** Exact Sprint 3 candidate and Sprint 2 baseline. |
| Supplemental real-process unread pipe | Same exact Sprint 3 installation and private simulator. 4,096-byte pipe, 16,384-character broadcast. | **PASS.** Matching success exited 1 in 1.531 s with completion known. A 0.2 s RPC deadline returned unknown/6 in 1.624 s including cleanup and drain. A passive peer received later markers and Moonraker recorded one submission in each case. |
| Native ARM, macOS, other upstream pairs and physical equipment | Native, additional upstream, and physical targets | **SKIPPED.** Outside executed coverage. |

The initial parallel ARM runs recorded output-readiness timeouts and an ARMv7 child signal 11 in the cleartext fixture. That child’s cause was not established. Focused repeats and the full serial runs passed with the same wheel, fixtures, and timeout guards. The serial environment enabled Python faulthandler. Both guests reported OpenSSL 3.0.22. These are emulated userspace results on the Linux x86-64 host kernel.

Build tools were build 1.3.0, packaging 26.4, setuptools 82.0.1 and wheel 0.46.3. The integration toolchain used Bubblewrap 0.11.1, GCC 15.2.0, uv 0.13.6, CPython 3.12.16, Tornado 6.5.8 and websockets 16.0. Package versions are recorded in the [runner's manifests](../tests/integration/) and the [simulation procedure](UPSTREAM-SIMULATION.md). The upstream runs used disposable local clones containing the same verified Git objects as the pinned public revisions. Package manifests are version-pinned for the tested environment.

## Remaining limits and next direction

- Console broadcasts can include other clients and lack correlation IDs. The exact candidate rerun observed 180 of 180 immediate markers before the matching replies across 60 scripts. The second review's 600-marker sample corroborated this on the same pair. A scheduled response can arrive after the matching reply. One-shot capture stops at that reply.
- Exact credential masking still substitutes legitimate console text if it coincides with the secret. JSON marks a redacted event and text mode warns. This remains an explicit tradeoff.
- Output buffering is bounded. A stalled consumer can receive a truncated final record or no diagnostics, particularly with stdout and stderr merged. Exit status is the fallback. After output fails, an active RPC without an explicit deadline can still wait while the transport remains responsive.
- Input validation is UTF-8 syntax only. It cannot validate commands against configuration, qualify emergency behavior, or undo a previous line. The simulator lacks hardware and does not test emergency response timing outside the observed phases.
- Native ARM and macOS, other supported upstream versions, and physical acceptance remain separate gates. The local implementation was committed. No implementation code was pushed, published, or deployed.

Next, qualify another upstream version pair and native platforms using the committed harness. Then explore separate, explicit machine-state queries for automation that needs stronger completion evidence. Keep state observations separate from script RPC results and leave retry decisions to the caller.
