# Klipipe

`klip` is a Unix CLI for the Klipper G-code console through Moonraker. It supports shell pipelines, scripts, an interactive console, and live console monitoring. Afterimage captures settings for offline comparison. The v0.4.0 beta includes PHASEGLASS, a read-only terminal workbench.

## Install

Use Python 3.10 or newer on a Unix-like system. Download the **v0.4.0 beta** wheel and `SHA256SUMS` from [GitHub Releases](https://github.com/danielbrownjr/klipipe/releases/tag/v0.4.0). Compare the wheel's SHA-256 with the matching manifest line using `sha256sum klipipe-0.4.0-py3-none-any.whl` on Linux or `shasum -a 256 klipipe-0.4.0-py3-none-any.whl` on macOS. Run the install command in the download directory. Pip can resolve the required `websockets>=16,<17` dependency from its configured index. The release also provides a source distribution.

**With pip**

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install ./klipipe-0.4.0-py3-none-any.whl
klip --version
klip --help
phaseglass --help
```

**With pipx**

```bash
pipx install ./klipipe-0.4.0-py3-none-any.whl
klip --version
klip --help
phaseglass --help
```

For a source install of the same release, clone the tag over SSH and install from its repository root in a virtual environment. Pip can download the build backend for a source install.

```bash
git clone --branch v0.4.0 --single-branch git@github.com:danielbrownjr/klipipe.git
cd klipipe
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

The packaged v0.4.0 README still references v0.2.0. Use the v0.4.0 commands above or on the release page.

## Use

The default endpoint is `ws://127.0.0.1:7125/websocket`. The diagnostic examples below send G-code to the selected Moonraker instance. Use a controlled instance for the examples.

```bash
klip "GET_POSITION"
echo "QUERY_ENDSTOPS" | klip
klip < diagnostics.gcode
set -o pipefail
klip "GET_POSITION" | tee position.log
klip --host printer.example.local "STATUS"
klip --host printer.example.local --port 7125 --connect-timeout 5 --timeout 60 "STATUS"
klip --follow
klip --interactive
```

In one-shot mode, pass one quoted UTF-8 argument containing the entire script. Use newlines to separate commands. For larger scripts, use file redirection or a pipe to avoid the operating system's argument-size limit. With no arguments, `klip` reads redirected stdin through EOF, validates the whole script as UTF-8, and sends it in a single RPC. The script still needs to fit in memory and within the server's WebSocket limits. Follow mode prints future console broadcasts until interrupted or disconnected.

Interactive mode validates and submits one non-blank UTF-8 line at a time. An invalid line stops the session and leaves later lines unsent. Earlier lines can already have run. A terminal session continues after an ordinary command error and retains exit status 5 if it then ends normally. Redirected interactive input stops on the first error. At an empty prompt, Ctrl-D exits. Ctrl-C closes the local connection in either persistent mode.

`--connect-timeout` bounds the upgrade and defaults to five seconds. The initial authorization probe in follow and interactive modes has its own five-second deadline. G-code requests wait for a result by default, including long-running commands. Use `--timeout SECONDS` to bound a script's RPC, including its send. A timeout, lost reply, or interrupt can leave G-code running on the server. The client sends each request at most once.

### Cross-client observation

```bash
klip --observe
klip --observe --show-text
klip --observe --json
klip --observe --show-text --json
```

Use observation to look for newly retained script submissions alongside independent live responses. The default shows activity and timestamps with no message bodies. Text can reveal other clients' filenames, macro arguments, or private strings. Observation uses one read-only query per second for up to 128 command and response records, with no startup replay. It cannot provide a complete audit trail or prove command execution. Restart the command to reconnect with a fresh baseline. [Observation guide and JSON Lines schema](docs/OBSERVATION.md)

### Afterimage

Take a snapshot before and after a macro when you need to see which settings it left behind. Use a controlled development target and exercise the macro through your usual console between captures.

```bash
klip --snapshot modes > before.json
# Exercise the macro through your normal console before taking the second snapshot.
klip --snapshot modes > after.json
klip --compare before.json after.json
```

The `modes` preset reads `absolute_coordinates`, `absolute_extrude`, `speed_factor`, and `extrude_factor` from Klipper's `gcode_move` object. The first two are booleans. The factors are ratios, where 0.85 means 85%. Capture sends one read-only query and honors the same authentication and connection settings as the console. The query has a five-second default deadline that `--timeout` can override. A successful capture can contain unavailable fields when Klipper omits a setting or returns an invalid value. The JSON contains only the preset, schema version, local UTC capture time, and those four fields with their availability.

Comparison reads two local JSON files and reports known changes and unavailable fields in fixed order. Comparison is exact. Very small factor changes may carry a rounding annotation and still count as changed. Offline comparison requires only the two files. These two modes have their own output formats and cannot be combined with `--json` or a G-code argument.

| Compare exit | Meaning |
| ---: | --- |
| 0 | All four fields were available and equal |
| 10 | All four fields were available and at least one changed |
| 11 | At least one value was unavailable. The report still shows known changes |
| 2 | Invalid arguments, malformed snapshots, or unsupported schemas |
| 1 | Local file or output error |

Formal three-participant usability validation remains pending. The files record two observations. Other clients, delayed work, and restarts can affect the difference, and a temporary change can disappear before the second capture. [Worked simulator examples and usability exercise](docs/AFTERIMAGE.md)

### Terminal experience

Interactive sessions with terminal stdin and stderr display a KliPipe header after authorization, then use `klip> ` for input. Follow mode shows its connection header on terminal stderr. At 40 columns or fewer, the terminal uses a single startup line, a three-column `k> ` prompt, and compact help with keyboard guidance. A `~` marks a shortened destination in the compact header. The port stays visible when space permits. The active tty or tmux pane supplies the width for each new prompt. A shared editor terminal updates on resize. On the fallback terminal path, the new width takes effect at the next prompt.

On a supported shared terminal, Up and Down recall commands from this session and restore an unfinished draft. Left and Right move the cursor, Home and End move to the edges, Backspace and Delete edit, and Ctrl-U clears the line. Enter submits the current text. Long drafts scroll horizontally and live broadcasts redraw the pending input. Command history stays in memory. [Interactive editor behavior and limits](docs/INTERACTIVE-EDITOR.md)

At the end of a command prefix, press Tab to see names Moonraker reports. Ctrl-F inserts an offered unique suffix, and Ctrl-R refreshes the catalog for that prefix. Enter sends the draft. [Command completion controls and limits](docs/INTERACTIVE-EDITOR.md#command-completion)

With redirected streams, JSON, `--raw-console`, or a terminal without the needed capabilities, Klipipe uses the existing input path. The terminal controls input echo and editing where available, and live broadcasts can appear while you type. Redirect interactive stdout to a file to keep that pane clear, or use `--follow` in a second pane.

When stderr is a color-capable terminal, cyan marks the session and prompt, yellow marks warnings and uncertain outcomes, and red marks runtime errors. Set `NO_COLOR=1` to use plain text. Klipipe also uses plain text with `TERM=dumb`, an unavailable terminal capability description, or redirected stderr. Help stays plain and adapts to the output terminal width. On very narrow terminals, option names stay whole and may span more columns than the screen. [Historical desktop and narrow terminal captures](docs/TERMINAL-PREVIEWS.md) Console output on stdout stays suitable for files, pipes and `tee`. The `--json` option suppresses the header, prompt and styling. Human terminal RPC diagnostics use bounded excerpts and display control characters as escapes.

When plain console stdout is a terminal, Klipipe keeps printable characters and LF line breaks and displays other control and formatting characters as escapes. Files and pipes receive the credential-masked console text, and JSON events encode that text as data. Use `--raw-console` in plain one-shot, interactive, or follow mode only when you trust the upstream console and intend to let it send control characters to your terminal. Credential masking and terminal diagnostic escaping still apply. [Terminal output boundaries](docs/TERMINAL-DIAGNOSTICS.md)

### Authentication and TLS

Connections trusted by Moonraker can open without credentials. For protected connections, set either `MOONRAKER_API_KEY` or `MOONRAKER_ACCESS_TOKEN` in the process environment. The client sends an existing API key in `X-Api-Key` or an existing Moonraker JWT in `Authorization: Bearer`. Credentials require `wss://` or a literal loopback IP such as `127.0.0.1` or `::1`. The loopback exception sends credentials in cleartext to a local listener. Hostnames, including `localhost`, require TLS or an explicit `--allow-insecure-auth` override. The override attempts to print a warning on stderr before connecting. An explicit URL also supports proxy path prefixes.

```bash
read -rs -p 'Moonraker API key: ' MOONRAKER_API_KEY
printf '\n'
MOONRAKER_API_KEY="$MOONRAKER_API_KEY" \
  klip --url wss://printer.example.net/moonraker/websocket "STATUS"
unset MOONRAKER_API_KEY
```

TLS certificates use Python's normal trust store and hostname verification. To use a private CA, set `SSL_CERT_FILE` to a trusted CA bundle. See [Moonraker authorization](https://moonraker.readthedocs.io/en/latest/external_api/authorization/).

### PHASEGLASS workbench

Run `klip -pg`, `klip --pg` or `phaseglass` from the same v0.4.0 distribution. The workbench shows generic thermal and job telemetry, connection and Klippy health, metadata-first observations, a read-only command catalog, and optional local Afterimage comparisons. Use classic `klip --interactive` for explicit G-code execution. PHASEGLASS has no emergency-stop or printer safety function.

```bash
klip -pg --help
klip -pg --host 127.0.0.1 --port 7125
phaseglass --url wss://printer.example.net/moonraker/websocket --theme instrument
klip -pg --afterimage before.json after.json
```

Press `?` for navigation, `t` to cycle themes and `q` to exit. The workbench requires a foreground terminal with Python curses and usable terminfo. Resize to at least 31 columns by 15 rows to open the observer session. The distribution adds no Python dependency for the workbench. [Invocation, keys and terminal setup](docs/WORKBENCH-VIEWS.md)

If the Unicode display is malformed in Ghostty on Apple Silicon, try `TERM=xterm-256color phaseglass --host printer.example.local` or `phaseglass --ascii --host printer.example.local`. The override applies only to that launch. See [known beta limitations](docs/BETA-LIMITATIONS.md) for the observed configuration, qualification scope and caveats.

### Output and exit status

By default, stdout carries console notification text. Characters that the selected stdout encoding cannot represent are escaped. CLI diagnostics, connection headers and interactive prompts go to stderr. Console messages are broadcasts from the printer and can include other clients' output. One-shot mode displays broadcasts received up to the matching RPC reply. Use follow mode for messages emitted later.

Use `--json` for newline-delimited JSON events on stdout. A console event has scope `broadcast` and no request identifier. A result event has the local JSON-RPC request ID and outcome. RPC errors use the peer's message with credential masking and store the code separately in `rpc_code`. A failed result includes `"dispatch": "rejected"` when Moonraker explicitly rejected it before sending it to Klipper. Without that field, a failure can have partial effects. A pre-submission connection failure is reported through stderr and exit status. Follow mode emits console events only.

An outcome of `completed` means Moonraker replied with `"ok"`. Klipper can emit an unknown-command or error-formatted message and then continue with the next line. An OK reply can also coincide with printer shutdown. Scripts use the ordinary G-code queue, which can delay a shutdown command behind work already in progress. Klipipe has no dedicated emergency-stop function. [Moonraker printer API](https://moonraker.readthedocs.io/en/latest/external_api/printer/)

Console text that matches the configured credential is masked. JSON console events mark that substitution with `"redacted": true`. Text mode prints a notice to stderr on the first substitution.

```json
{"type":"console","scope":"broadcast","text":"// Klipper state: Ready"}
{"type":"result","request_id":1,"outcome":"completed"}
```

| Exit | Meaning |
| ---: | --- |
| 0 | Script completion confirmed, or clean interactive EOF with no RPC failures |
| 1 | Local I/O failure. If stdout fails after a successful submission, stderr reports confirmed completion |
| 2 | Invalid arguments or configuration, or empty one-shot input |
| 3 | Session could not open or the persistent session failed outside a G-code request |
| 4 | Authentication or authorization rejected |
| 5 | Moonraker returned a definitive RPC failure. Earlier script lines may already have run |
| 6 | Execution outcome unknown. Check printer state before deciding whether to issue the command again |
| 130 / 143 | Interrupted by SIGINT / SIGTERM. An in-flight request can have an unknown outcome |

Stdout and stderr are buffered independently, so a blocked reader leaves RPC reception, deadlines, and signals responsive. Output is batched by bytes. If stdout cannot keep up and reaches its 4 MiB backlog limit, Klipipe keeps the queued prefix, marks the output incomplete, and continues waiting for an active RPC. Normal stdout draining allows up to three seconds without write progress and twelve seconds total. Deadline and signal paths use a shorter best-effort wait.

In JSON mode, an incomplete stream gets `"output": "incomplete"` on the result when stdout can still deliver it. If stdout cannot deliver the result, Klipipe attempts a JSON result line on stderr alongside human diagnostics. The fallback can shorten unusually long error messages. Stdout can end mid-record if the destination stalls or closes during a write. A confirmed completion with incomplete stdout exits 1. RPC errors and unknown outcomes keep their usual exit status. If both descriptors are unavailable, the exit status may be all the caller receives.

## Run the qualification suite

From the checkout, activate the same environment used to install `klip` and run:

```bash
python -m unittest discover -v
```

Tests launch an installed command from Bash and use ephemeral loopback listeners and a pseudo-terminal. The TLS case also uses the `openssl` command to generate a disposable certificate. It is skipped when that tool is unavailable. Run the executable [upstream simulation](docs/UPSTREAM-SIMULATION.md) for pinned Moonraker and software MCU checks. See the [architecture](docs/ARCHITECTURE.md), [Sprint 4 qualification](docs/SPRINT-4-QUALIFICATION.md), and [engineering journal](JOURNAL.md) for protocol limits and decisions.

Original project code is available under [AGPL-3.0-only](LICENSE).

## Project history

The [field notes](FIELD-NOTES.md) record the experiment alongside the product. Its [historical archive](docs/history/README.md) includes the original documentation and both creative-control proposals.
