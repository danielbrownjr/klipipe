# Klipipe v0.1.1 terminal and mobile qualification

2026-12-06 · Final local candidate · Hosted CI and owner acceptance pending

The exact final product and test candidate is `198741309e82d86c9b550c25ea466d3a8bd947f6` on `feature/terminal-experience`. The documentation follow-up records these results. The independent review at `483dec273f5319afc7a46b870e07870f9df84973` approved with nonblocking recommendations. [Draft PR #3](https://github.com/danielbrownjr/klipipe/pull/3) · [Desktop and mobile previews from the prior sprint qualification](https://drive.google.com/file/d/1G2hOG061snMlY-q0JpSFoM4DjwDrb6RA/view)

## Final remediation and verification

| Finding | Final candidate evidence |
| --- | --- |
| T-2 · Compact endpoint identity | **PASS.** The reviewed build dropped a long endpoint from compact headers. The final candidate preserves a printable hostname prefix marked with ASCII `~` and retains the explicit port when a useful prefix fits beside it. It brackets shortened IPv6 addresses and preserves short authorities in full. If the masked authority will not fit, it uses the complete `[redacted]` marker where possible. Redaction happens before shortening. Focused tests cover literal IPv6 formatting and port fallback, a numeric hostname without a port, path exclusion and nonprintable authorities. Loopback-only mock PTYs cover long hosts at 24, 32, 40 and forced compact 60 columns, desktop at 80, short hosts, separate follow stdout, and redaction at 18 and 24. |
| T-4 · Echoed interrupt | **PASS.** The baseline controlling PTY reproduced `^Cklip:` during a pending request. The final candidate starts the warning on a new line after `^C` on human terminal stderr. The mock observed exactly one submission and exit 130 with an unknown outcome. Redirected stderr and JSON diagnostics retained their exact bytes, the JSON result stayed unknown, and the human-terminal SIGTERM case kept the original line format and exit 143. |
| Complete installed wheel suite | **PASS.** Native Linux x86-64, CPython 3.11.18, 91 of 91 in 34.104 seconds. |
| Complete installed source distribution suite | **PASS.** Native Linux x86-64, CPython 3.14.4, 91 of 91 in 36.193 seconds. |

Both installs used websockets 16.1.1, passed `pip check`, reported `klip 0.1.1`, and produced help with the override unlisted. The suites cover redirects, JSON, signals, protocol outcomes, bounded output and no automatic replay. Earlier real tmux and isolated software-MCU evidence remains attached to its previous candidate below. This final pass used isolated loopback mocks and PTYs. Actual iPhone/Blink, native macOS and ARM, and physical printer verification remain outside the final local pass.

## Final artifacts

Built from a Git archive of `198741309e82d86c9b550c25ea466d3a8bd947f6` on CPython 3.13.18 using build 1.6.1, setuptools 82.0.1, wheel 0.46.3, packaging 26.4 and pyproject-hooks 1.3.3. The distributions and manifest are retained locally under `archives/release-v0.1.1-candidate-1987413/`. Both distributions matched `SHA256SUMS` after archival.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `klipipe-0.1.1-py3-none-any.whl` | 31,365 | `b39b635ca153b4e40badb530aaa5e98174d642f5787a24b18f1196e847a97ff2` |
| `klipipe-0.1.1.tar.gz` | 103,378 | `8777235ff5395aea3e95ddfa10a3bef983599d23ec79da94e2cf6796762348cf` |
| `SHA256SUMS` | 184 | `74d249f989e263c67b177d484d36a8b2b336a6f261fb3a6056fdecd244b6f8e6` |

All 14 wheel RECORD entries verified. Its eight Python modules matched the Git archive, along with the included AGPL-3.0-only license. Metadata identifies the universal wheel, Python 3.10 or newer, the `klip` entry point and a single runtime dependency, `websockets>=16,<17`. All 39 tracked sdist files matched the candidate, including the new terminal identity tests.

## Review dispositions and remaining gates

- **T-1 deferred.** Asynchronous broadcasts can visually interrupt a prompt. Terminal editing stays with the tty.
- **T-3 deferred.** The unlisted override's abbreviated forms can differ between a session and help. Ordinary help and usage documentation keep the override unlisted.
- **T-5 deferred.** Help may exceed the available width below the qualified 24 columns.
- **O-2 deferred.** Peer-supplied terminal control characters in diagnostic text require a separate presentation decision.
- **O-1 accepted as intentional.** Redirected stderr, including combined-stream logging, excludes interactive prompts.
- Sara and Dan will coordinate the single exact-head hosted CI run and owner terminal acceptance. The PR remains a draft and v0.1.1 remains unreleased.

## Earlier terminal sprint design and evidence

The sprint started from published v0.1.0, `ee59e097a7bf848c8ec5236c638a2bff19de8010`. The prior mobile product candidate `0c5c5a5c7c778ec44f79d5576b7ac59d005398c9` underlies the original preview, simulator and earlier artifact records below.

- Authenticated interactive and follow sessions display connection information on terminal stderr. Desktop has a connection line, a shortcut hint, and a six-column `klip> ` prompt. At 40 columns or fewer, mobile uses one startup line, a three-column `k> ` prompt, and a live label in follow mode. Mobile help gives a compact key reference. Both layouts use the KliPipe wordmark. The mobile layout shortens an authority when needed. The header omits proxy paths and credentials.
- The unlisted override selects mobile presentation at any terminal width. It remains absent from help and ordinary usage documentation. The override leaves redirected help identical. Width comes from the tty and is checked again at the next prompt. This handles resizing without clearing or redrawing the line being edited.
- Cyan identifies the session and prompt, yellow marks warnings and uncertain outcomes, and red identifies runtime errors. Styling requires a terminal with color-capable terminfo and honors a nonempty `NO_COLOR`. Plain environments retain the text of the diagnostics. Help remains plain on every Python version.
- Console payloads stay on stdout and wrap in the terminal without a mobile character or line cap. Human presentation goes to terminal stderr and is disabled in JSON mode. Prompts require terminal input and terminal stderr. The v0.1.0 baseline put prompts into redirected stderr and could break parsing when stdin, stdout and stderr shared a terminal in interactive JSON mode. The candidate passed both reproductions.
- The tty owns erase, line kill, input echo, EOF and the interrupt key. The selector-based reader keeps processing the socket while waiting for input. A raw-mode editor or blocking readline replacement would require coordinating line buffers and asynchronous broadcasts. The sprint retains kernel editing and adds no command history, completion, replay behavior or runtime package dependency. Optional standard-library curses reads terminfo.

## Prior sprint verification

| Evidence | Actual result |
| --- | --- |
| Exact wheel, native Linux x86-64 CPython 3.11.18 | **PASS.** 81 of 81 tests in 32.228 s. Installed help, `klip 0.1.1`, and `pip check` passed with websockets 16.1.1. |
| Exact sdist, native Linux x86-64 CPython 3.14.4 | **PASS.** 81 of 81 tests in 34.170 s. Installed help, `klip 0.1.1`, and `pip check` passed with websockets 16.1.1. |
| PTY layout and help matrix | **PASS.** 24, 32 and 40 columns selected mobile. 60 and 80 selected desktop. The 41-column boundary used desktop, and the unlisted override forced mobile at 80. Every tested help line fit the five requested widths. A 25-column key hint found in the first 24-column candidate was split, then remeasured at a maximum of 24. Both override orderings produced the same terminal help with the flag hidden. |
| PTY editing, resize and outcomes | **PASS.** During 80 → 24 → 80 direct PTY resizes, Delete and Ctrl-U edited two partial commands. Both reached Moonraker exactly once with the expected bytes. The next prompts changed layout. Foreground Ctrl-C returned 130 after one in-flight submission, with an unknown outcome. A forced-mobile timeout produced the same JSON result and redirected diagnostic, exited 6 and was submitted once. Confirmed failure with redirected output retained exit 5. |
| Streams and mock terminal previews | **PASS.** Exact text and JSON records survived Bash multiline input, redirection, shared PTY, and mobile/desktop selection. A follow broadcast wider than its 32-column pane arrived intact on stdout. Captured an 80-column desktop PTY, 28 × 12 tmux 3.6 pane, compact follow, the plain NO_COLOR and TERM=dumb cases, red RPC failure and yellow deadline diagnostics. |
| Real tmux resize with pending input | **PASS.** Two drafts survived an 80 → 32 → 60 resize and each was submitted once. The prompts switched desktop → mobile → desktop after the tty reported its new width. During growth, tmux's pane metadata briefly showed 60 columns while the pane tty still reported 32. The next prompt after the tty update was desktop. |
| Pinned Moonraker/Klipper software MCU | **PASS.** Moonraker `73e8d797660c157ba5740820bef4238c5537e731`, Klipper `f7e0207c4e82c1961476874aad070b1dfc76667e`, CPython 3.12.16, websockets 16.0, GCC 15.2.0 and Bubblewrap 0.11.1. Existing command, dispatch, shutdown and authorization cases passed. Pipe and file each received 4,096 ordered records and a completed result, exit 0, in 0.513 s and 0.487 s. Each passive observer also received 4,096 records. Process, network, mount and user namespaces were verified before the simulator ran. |
| Additional mobile simulator checks | **PASS.** At automatic 40 and forced 80 columns, the mobile heading and prompt stayed on stderr, erase corrected `STATUS`, one script was observed per session, stdout was plain, and EOF exited 0. With all streams redirected, forced mobile returned exact JSON records and empty stderr. Follow at 40 columns produced a single stderr header, broadcast-only stdout and SIGTERM exit 143. |
| iPhone/Blink application, native macOS and ARM, physical printer | **Not run.** The local PTYs and real tmux sessions characterize app-side width and input. The sprint used a single pinned software-MCU upstream pair. No hosted CI was dispatched. |

The tests continue to cover bounded backpressure, exit-status meanings and no automatic replay. RPC success describes the matching reply from Moonraker. It cannot establish physical printer behavior or attribute broadcast messages to a particular G-code request.

## Prior distribution evidence

The wheel and source distribution were built from the exact Git archive on CPython 3.13.18 with build 1.6.1, setuptools 82.0.1, wheel 0.46.3, packaging 26.4 and pyproject-hooks 1.3.3. The wheel metadata identifies `klipipe` 0.1.1, Python 3.10 or newer, AGPL-3.0-only, `websockets>=16,<17` and the `klip` entry point. The sdist includes the terminal module, tests, preview and license. All eight Python modules in the exact archive wheel matched the wheel used for the preview and simulator. The separately built wheels have different distribution hashes.

| Local artifact | SHA-256 |
| --- | --- |
| `klipipe-0.1.1-py3-none-any.whl` | `c2253d49eb0bc3fd5bd3a7a0ab7aec638fe69581dec97bf83b11493dfee4121c` |
| `klipipe-0.1.1.tar.gz` | `24d046450b3a82792605e56a6da275115ef39c5bfb167ff3aa48dbda21b1c76d` |
| Preview and simulator wheel | `10adfb6191ac963419ae9aaf6cb18eca562f0d0e0b87e7851440c403e1cae649` |

## Review limits

Live broadcasts may mix with terminal echo. The local tty controls wrapping and editing while a draft is active. The next useful acceptance check is opening the draft on the intended iPhone/Blink setup and checking portrait and landscape width, Control keys and readability in the existing tmux configuration. The original proposal histories and Afterimage branch remain separate from this sprint.

The canonical Sara modes, General Standing Orders, Engineering Operations and Engineering Continuity references were retrieved. Design sources include the [NO_COLOR specification](https://no-color.org/), [Python argparse](https://docs.python.org/3/library/argparse.html), [Python curses](https://docs.python.org/3/library/curses.html), [Blink Quick Start](https://docs.blink.sh/), and the [tmux manual](https://man.openbsd.org/tmux#window-size).
