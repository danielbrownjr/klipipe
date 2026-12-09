# Klipipe Supersprint WP4 · Interactive editor

WP4 starts at WP3 draft #19 head `7afb8a85b4b165bf5bc2ce22f5f29ebb54f15db2`. The provisional v0.4.0 product, fixture and artifact build input is `827905355a0dddc95cb631485b310b65fc30d1ec`, tree `81bf03b0a3f48c37e7e13397bfef7c0d6c844a2c`. The editor branch is stacked. The frozen v0.3.0 observation checkpoint remains separate.

## Design and compatibility

Canonical input provides ordinary echo and local terminal edits, but the CLI cannot read and repaint its pending draft. Python's readline interface is tied to `input()`, depends on optional platform support and configuration, and lacks a portable asynchronous redraw contract. A worker around blocking input would also have to address cancellation and terminal ownership. The chosen design keeps a pure bounded model, uses the existing asyncio input readiness path, and orders CLI-owned stderr cursor controls with unchanged stdout broadcasts in the existing bounded output worker. The tty still generates signals. [Python readline](https://docs.python.org/3/library/readline.html) · [Python termios](https://docs.python.org/3/library/termios.html) · [XTerm bracketed paste](https://invisible-island.net/xterm/ctlseqs/ctlseqs.html#h2-Bracketed-Paste-Mode)

History is session-only, with both 100-entry and 64 KiB UTF-8 limits. The editor preserves a 16 KiB active draft and its cursor during history navigation. Repeated and failed explicit submissions are recallable. The viewport scrolls horizontally and updates on resize without altering the source text. Enter alone submits. Multiline or over-limit bracketed paste is refused, and supported terminal response framing does not enter commands. Shared tty editing requires foreground stdin, stdout and stderr on one terminal with appropriate terminfo. Redirection, machine-readable and unrelated modes keep their prior paths.

The initial integrated soak exposed malformed UTF-8 later in a read suppressing a valid earlier Enter. Ordered incremental error handling now preserves the earlier explicit line and fails before subsequent submissions. Both invalid-before and invalid-after orderings were exercised. The optional test harness still drains the PTY during exit. The test-only retained slave provides an exact termios comparison before and after the child.

## Local verification

- Installed wheel, Linux x86-64 CPython 3.10.22 and websockets 16.0. PASS, 203/203 in 92.109 s.
- Installed sdist, Linux x86-64 CPython 3.14.4 and websockets 16.1.1. PASS, 203/203 in 108.496 s.
- Unmodified v0.2.0 suite against the exact 3.10.22 wheel. PASS, 122/122 in 51.674 s.

An initial concurrent wheel-suite process ended with status 143 during an inherited resize test and produced no suite verdict. Its partial log is retained. The serial retry used the same artifact and unchanged tests.

- Model cases passed on CPython 3.10 and 3.14, including 4,200 seeded operations checked against an independent reference. The full PTY preview passed 29/29 on Python 3.10 and all 11 new PTY tests on 3.14.
- Mock requests checked exact bytes and counts across recall, draft restoration, cursor edits, rapid broadcasts, long Unicode drafts, resize, bracketed paste, unsupported reply sequences, slow output, malformed UTF-8, peer closure and signals. EOF, SIGINT, SIGTERM, SIGHUP and SIGQUIT restored terminal settings in the observed PTYs. Readable sinks also showed balanced private paste controls.
- Both packages passed install/version, help, AGPL-3.0-only license, entry point, dependency and twelve module-byte checks. The toolchain stays pinned and the runtime still has one dependency.

A synthetic 32-column transcript showed an unfinished command still present with its cursor after an independent broadcast. The operator inserted the final character and pressed Enter, the mock saw exactly one `GET_POSITION`, and exit was 0. On the inherited build the corresponding mock PTY trace showed a broadcast appended directly to the draft with no corrective repaint.

## Pinned software MCU

The exact wheel passed using Moonraker `73e8d797660c157ba5740820bef4238c5537e731` and Klipper `f7e0207c4e82c1961476874aad070b1dfc76667e` from 00:28:00 to 00:28:20 UTC. The launcher verified archive and installed module bytes, the wheel digest, private network, PID, mount and user namespaces, and loopback-only access. Tools were CPython 3.12.16, Bubblewrap 0.11.1, uv 0.13.6 and GCC 15.2.0. The probe used an independent loopback sender and a relay measuring the editor's one authorization probe and exactly three distinct explicitly submitted `RESPOND` scripts, with replies. It confirmed the live redraw, edited recall, draft restoration, exit 0 on Ctrl-D and exact terminal attributes after exit. It used a software MCU with synthetic text traffic. The inherited WP3 source control reached the deliberately failing redraw assertion. The named stable upstream pair was qualified for observation in WP1 and was not run for this editor gate.

Repeat with `tests/integration/run-upstream.sh --interactive-editor --wheel "$wheel" --wheel-sha256 "$sha" "$revision"` and the committed pinned manifests.

## Exact artifact integrity

| Artifact | Size (bytes) | SHA-256 |
| --- | ---: | --- |
| SHA256SUMS | 184 | `50866f46cfa08208420bbe55987e85833b7e347ede9733e83f13458b0f7362dd` |
| klipipe-0.4.0-py3-none-any.whl | 46,453 | `302adb5389cfbcd4a9394924ef0427b9cdcc3234584f59e526661bbcb245b1dd` |
| klipipe-0.4.0.tar.gz | 229,447 | `52278832131b4bdc8b0b0bc771142992c865068c6f35818cf113f9eb6e3b0376` |

The exact Git source archive embeds the qualified commit, SHA-256 `2ffea183ff72979080ed7ddf9ec4692e83fdc4ab0f0f3a125f17aa8102629eca`.

## Known limits and review targets

Native macOS, ARM and real mobile-terminal behavior remain outstanding. Logical commands are Unicode code-point sequences and cell calculations are approximations. Terminal control payloads on raw stdout retain the pre-existing trust boundary. Abrupt process loss or unusable terminal output can prevent cosmetic cleanup, and the ordinary script outcome guarantees are unchanged.

Review the two-descriptor queue ordering, terminal ownership and restoration, key decoder reply boundaries, and exact-submission state races together. The larger editor merits its own independent review after WP3. Issue #8 and #9 remain open. Completion is not part of this candidate. No release, merge, hosted CI, deployment or physical equipment operation occurred.
