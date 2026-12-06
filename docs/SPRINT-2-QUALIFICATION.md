# Klipipe Sprint 2 qualification

**Result.** The local v0.2.0 implementation passed native Linux and pinned upstream simulation qualification. ARM emulation results are listed separately below. No physical printer was used. The qualified implementation is commit `ca420e5c116892a9ce816f1dfea3cf37d6ad28b5`, starting from v0.1.0 at `788ddb5`.

## Findings disposition

| Finding | Assessment | Evidence and disposition |
| --- | --- | --- |
| F-1 · Nonstandard numbers in broadcasts | Defect, fixed | On v0.1.0, NaN in a status broadcast interrupted an active script despite the peer returning a matching success. The candidate accepts these numeric tokens in peer data and still validates the fields used for completion. Installed regression covers NaN and both infinities alongside a matching reply. |
| F-2 · Joined arguments | Defect, fixed | Baseline sent two separate command arguments as one line with conflicting parameters. The candidate rejects more than one positional argument before connecting. Pass one quoted script or use stdin for multiple lines. |
| F-3 · Redirected input after errors | Defect, fixed | Baseline submitted another line after a definitive error with piped stdin. Redirected interactive input now stops at the first error. A terminal operator can still continue after a definitive command error, with exit 5 retained on normal EOF. Both paths were tested. |
| F-4 · Default RPC deadline | Defect in the default, fixed | In the isolated simulator, baseline exited 6 at 30.14 s and a passive observer saw the final marker at 31.87 s. Candidate completed the same dwell at 31.90 s. G-code RPCs now have no default deadline. A separate five-second authorization probe remains bounded, and operators can specify a G-code deadline. |
| F-5 · Credential substitution | Tradeoff, made explicit | A synthetic short key coinciding with genuine console text produced a silent substitution. A credential echo is indistinguishable from coincidental text. Exact matching still masks potential echoes. JSON marks a masked event and text mode warns once. Tests preserve surrounding text and verify both data formats. |
| F-6 · Unencodable characters | Defect, fixed | A degree sign in ASCII output and a lone surrogate in UTF-8 previously masked valid replies. Plain output now escapes unsupported characters and JSON escapes them on the wire. Installed tests verified that a matching success still arrives. |
| F-7 · Oversize closure | Diagnostic defect, fixed | The baseline peer observed WebSocket status 1009 while the client reported generic closure. The candidate identifies a local 1 MiB receive-limit closure and avoids displaying an arbitrary peer close reason. A submitted request remains unknown after transport loss. |
| F-8 · Unrelated RPC traffic | Defect, fixed | A peer request with the same numeric ID and a null-ID parse error previously aborted an otherwise valid exchange. The candidate distinguishes direction and ignores uncorrelated messages. Malformed matching fields and ambiguous JSON remain errors. |
| F-9 · Closed stdout | Defect, fixed for detected write failure | In v0.1.0, a broken pipe could close the WebSocket before a delayed completion. The candidate waits for the active reply. Confirmed success with lost stdout exits 1 and reports completion on stderr. Known failure and unknown preserve their RPC/transport codes and stderr diagnostics. Follow stops on detected output failure. |
| F-10 · Console ordering | Protocol limit, empirically characterized | On the pinned pair, all 180 synchronous markers across 60 scripts preceded their corresponding replies. A scheduled marker arrived 250.6 ms after its reply. A passive peer received the broadcasts without request IDs. Retained one-shot cutoff at the matching reply. |
| F-11 · Classification and platforms | Coverage improved, partially open | Added direct tests for authorization mapping, explicit pre-dispatch rejection, and ambiguous internal/server error codes. The installed suite ran on five native Python versions. ARM emulation evidence is below. macOS and native ARM remain open. |
| F-12 · Cleartext credentials | Security defect, fixed by default | A local hostname fixture accepted a synthetic key without warning on v0.1.0. Credentials now require TLS or a literal loopback IP by default. An explicit override prints a warning before sending. Verified default rejection without a connection, override behavior, TLS trust, and real synthetic key and bearer authentication. |

## Verification

| Evidence | Configuration | Result |
| --- | --- | --- |
| Installed wheel and loopback mock | Linux x86-64, CPython 3.10.22, 3.11.18, 3.12.16, 3.13.18, 3.14.4, websockets 16.0 | **PASS.** 47 of 47 tests on each interpreter. Dependency checks passed. |
| Installed wheel without native WebSocket speedups | Linux x86-64, CPython 3.14.4, pure-Python websockets 16.0 wheel | **PASS.** 47 of 47 tests. Verified that the speedups module was absent. |
| Fresh source distribution install | Linux x86-64, CPython 3.14.4, websockets 16.0 | **PASS.** 47 of 47 tests from the extracted sdist, plus `pip check` and installed Bash help/version. |
| ARMv7 userspace emulation | Linux host kernel, QEMU 10.2.1, CPython 3.13.18, pure-Python websockets 16.0 | **PASS.** 47 of 47, zero skips, 155.922 s. |
| ARM64 userspace emulation | Linux host kernel, QEMU 10.2.1, CPython 3.13.18, pure-Python websockets 16.0 | **PASS.** 47 of 47, zero skips, 164.932 s. |
| Real upstream processes with a software MCU | Native Linux x86-64, CPython 3.12.16, Moonraker `73e8d79`, Klipper `f7e0207`, isolated loopback and private pseudo-terminal | **PASS.** Ordering, success, definite error, long dwell, short deadline, authentication, and loss of the Klippy connection. |
| Native ARMv7 and ARM64, macOS, physical printer | Native or physical targets | **SKIPPED.** No native ARM or macOS runner used. Physical hardware was outside scope. |

Both ARM guests used PRoot 5.4.0, OpenSSL 3.0.22, and a Bubblewrap namespace with loopback and a private device filesystem. Their installed entry points and dependency checks passed. The emulation used the Linux x86-64 host kernel.

The exact-commit upstream run verified STATUS exit 0, a Klipper parameter error with RPC code 400 and exit 5, UDS loss after submission with RPC code 503 and exit 6, and offline pre-dispatch rejection with RPC code 503 and exit 5. A 0.3-second deadline returned unknown. The completion marker later appeared on a passive connection, and Moonraker recorded one script submission. Restricted Moonraker accepted an unauthenticated upgrade, then denied protected RPCs with `-32602 Unauthorized`. The client exited 4 in both one-shot and follow mode. Synthetic API key and bearer JWT each succeeded. The pinned revisions are documented in the [simulation recipe](UPSTREAM-SIMULATION.md).

## Additional observations and next direction

- **Dual-stack TCP fallback was fixed.** Both emulated v0.1.0 runs stalled on an IPv4 fixture when the guest chose IPv6 first. A controlled ARM64 probe measured serial timeout at 2.012 s and successful IPv4 connection at 0.287 s with staggered attempts. The candidate uses the stagger within the existing upgrade deadline, with a deterministic test that stalls the first address.
- **A live but unread stdout pipe still stalls the event loop.** This reproduced on both the baseline and the exact candidate. With a 0.1-second deadline, the candidate was still blocked at 0.35 seconds and completed after the downstream reader drained 131,073 bytes. Sprint 2 recovers from a detected broken pipe. Decoupling writes from reception and defining bounded buffering remain separate work.
- **Console completeness and hardware outcome remain limited.** Broadcasts can include other clients. The pinned order sample provides interoperability evidence for synchronous messages and no guarantee for scheduled or later messages. An RPC success is a server completion result. It cannot validate physical behavior.
- **A healthy connection can remain idle indefinitely.** The new default accommodates long operations. Unattended workflows can set an explicit deadline, which bounds local waiting and cannot revoke a script already forwarded.

For the next iteration, prioritize bounded stdout handling and test it with a slow reader, readiness changes, signals, and late replies. Then run the installed suite on macOS and native ARM, and repeat the upstream simulator against a second Moonraker/Klipper version pair. Gate any later physical qualification separately.

The implementation and tests were committed locally. No implementation code was pushed, released, or deployed.
