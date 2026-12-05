# Klipipe engineering journal

## 2026-12-05 20:34 UTC — Establish the baseline

The request is to turn the initialized repository into an installable Moonraker console CLI, qualify it against a mock, and leave local Git commits. Inspection found an unborn `main` branch, no tracked or untracked project files, no configured remote, and one worktree. There is no proof-of-concept code to preserve. The development host reports Linux x86-64, Python 3.14.4, and Bash 5.3.9.

I will use the submitted directory sketch where it fits and stage the work as protocol investigation, a qualified proof of concept, and prototype development. A loopback mock will test request and notification ordering without accessing a physical printer. The initial Git and toolchain checks passed after an expected `git log` failure on the unborn branch. Next, read Moonraker's docs and implementation and identify what a completion result can safely claim.

## 2026-12-05 20:35 UTC — Choose the protocol and outcome model

Moonraker exposes the same G-code script operation through HTTP `POST /printer/gcode/script` and WebSocket `printer.gcode.script`. The endpoint accepts one multiline string and returns `"ok"` on success. HTTP alone would need a second transport to display live output. The WebSocket at `/websocket` carries both the ID-correlated JSON-RPC reply and the unsolicited `notify_gcode_response` string. The notification has no origin or request ID. The prototype will end a one-shot capture at the matching reply, with earlier notifications presented as broadcasts and no attribution, marker injection, or trailing sleep. Follow mode will display future notifications on a persistent connection.

Klipper runs script lines under its G-code mutex and stops on a raised command error. Prior lines can have effects before an error, and a successful handler can schedule later work. A valid RPC error ordinarily confirms that the RPC failed. Moonraker can also return an error when its own link to Klipper drops or a write fails after dispatch. Those outcomes are ambiguous, as are local timeout, interrupted execution, lost connection, and malformed completion after send. The prototype will send each request once.

Moonraker permits trusted clients, `X-Api-Key`, or `Authorization: Bearer` on the upgrade. A native CLI can set those headers directly. Browser-style one-shot query tokens, login, and a separate identify RPC are unnecessary for supplied credentials. Upstream may allow an unauthenticated upgrade, then reply with `-32602` and `Unauthorized` on a protected RPC. Follow mode needs a protected, read-only check to catch that case. The client will disable proxy auto-discovery and redirects to keep G-code and headers on the explicit endpoint.

Klipper's `whconsole.py` speaks its local Unix socket protocol. [Moonriver](https://github.com/willpuckett/moonriver) is terminal-console prior art over Moonraker. Klipipe will emphasize script streams and exit status. Python 3.10 is the planned floor based on `websockets` 16. The dependency provides a pure-Python fallback for platforms without its optional native speedups. Using one library avoids implementing WebSocket framing, ping/pong, TLS, and closure in application code.

Primary references include [Moonraker printer API](https://moonraker.readthedocs.io/en/latest/external_api/printer/#run-a-gcode-command), [authorization](https://moonraker.readthedocs.io/en/latest/external_api/authorization/), [notifications](https://moonraker.readthedocs.io/en/latest/external_api/jsonrpc_notifications/), [Moonraker source at 73e8d79](https://github.com/Arksine/moonraker/tree/73e8d797660c157ba5740820bef4238c5537e731/moonraker), [Klipper source at f7e0207](https://github.com/Klipper3d/klipper/tree/f7e0207c4e82c1961476874aad070b1dfc76667e), and [websockets 16](https://websockets.readthedocs.io/en/16.0/project/changelog.html). Inspection located the upstream auth error mapping, broadcast dispatch, and Klipper disconnect paths. Next, qualify a minimal JSON-RPC client against loopback before building the CLI.

## 2026-12-05 20:36 UTC — Qualify the WebSocket proof of concept

The protocol client and loopback mock now send Moonraker-shaped requests and route console text independently of replies. The test server interleaved unrelated console text and a response bearing a different ID. The client delivered both console broadcasts and completed on the matching OK reply. A separate case verified that a matching error carries its code and message.

Host tests on Python 3.13.18 with websockets 16.0 passed both cases. No printer was contacted. I chose a single receive task so interactive mode can later display idle broadcasts without competing readers. Next, add installed Bash entry point, stream handling, configuration, and outcome reporting.

## 2026-12-05 20:40 UTC — Build the Unix command interface

The qualified proof of concept is commit . Added an installed  command, one-shot scripts from arguments and stdin, interactive line input, follow mode, and JSON Lines. Batch input is submitted as a single script to preserve multiline semantics. Interactive input uses Unix descriptor readiness so Ctrl-C, idle console updates, and disconnect can be handled while waiting for a line. Prompts and transport/RPC diagnostics go to stderr. Credentials are read from environment variables and transmitted in upgrade headers, with the configured secret redacted from server-controlled diagnostics and output.

An installed wheel and  worked on Python 3.13.18. The two proof-of-concept tests still passed. Review of the initial design exposed two races to address before qualification. The receive task can process a later notification before the caller wakes up, so the one-shot capture now closes at receipt of the matching ID. Descriptor readiness callbacks are unregistered before waking the input coroutine so repeated readiness can safely wait for the next line. Next, run installed Bash and pseudo-terminal tests plus failure injection.

## 2026-12-05 20:41 UTC — Refine the loopback failure fixtures

Correction to the preceding entry. The proof-of-concept commit is `e211f50`. The installed command is `klip`, and the installation check was `klip --help`. The shell expanded those three literals while the entry was appended.

The first installed test run passed 22 of 23 cases. The failing fixture assumed a recently closed loopback port would yield an immediate TCP refusal. Short raw-socket and curl checks showed that unused loopback ports in this environment can time out instead. The application correctly used its open timeout. The deterministic fixtures now test two distinct failures using temporary listeners: an open TCP connection with no upgrade reply, and a peer that closes after reading the upgrade request. Added loopback TLS trust and custom-path coverage with a disposable certificate, and expanded the in-flight interruption test to SIGINT and SIGTERM. Next, rebuild, rerun, and qualify the wheel across the supported Python versions available here.

## 2026-12-05 20:45 UTC — Qualify the installed prototype

The CLI now covers shell arguments, echo and file input, tee, host/port selection, TLS URLs, terminal interaction, and follow mode. Structured results convey the request outcome separately from console broadcasts. I used explicit task deadlines to keep signal cancellation independent of timeout handling across the Python 3.10 floor and newer interpreters.

Built an sdist and a platform-independent wheel using the installed build backend. All 26 tests passed from the wheel on Linux x86-64 with CPython 3.10.22, 3.11.18, 3.12.16, 3.13.18, and 3.14.4 with websockets 16.0. Rebuilt websockets from its source distribution with `BUILD_EXTENSION=no`, confirmed its C speedups module was absent, and passed all 26 tests again on Python 3.14.4. The certificate test exercised explicit trust and default rejection with OpenSSL 3.5.5. These are loopback and packaging results. Linux ARM and macOS are pending platform checks. Next, commit the prototype, record qualification, and verify a clean source-distribution install.

## 2026-12-05 20:46 UTC — Record the completion evidence

Committed the implementation and tests as `41c2183`. Built from a fresh Git archive of that commit, installed its sdist with pip in a new Python 3.14.4 environment, and ran the suite from the extracted sdist. Bash invoked `klip --version` and `klip --help`, `pip check` passed, and all 26 tests passed. The built wheel contained the AGPL text and SPDX metadata, the Python floor, and the entry-point declaration. The qualification report records executed and pending targets.

The current Sara mode, GSO, Engineering Operations, and Engineering Continuity notes were unavailable through the current Mem tools. A folder search across the connected Drive accounts found no existing Klipipe or Klipper CLI report destination, so the report is in this repository. Recommend qualifying against pinned, real Moonraker and Klipper processes with a simulated printer, then running the installed suite on ARM and macOS.
