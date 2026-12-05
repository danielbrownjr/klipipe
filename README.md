# Klipipe

`klip` is a Unix CLI for the Klipper G-code console through Moonraker. It supports shell pipelines, scripts, an interactive console, and live console monitoring.

## Install from this checkout

Use Bash, Python 3.10 or newer, and a Python environment with pip and venv. The first install typically downloads the build backend and the single runtime dependency, `websockets`.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
klip --version
klip --help
```

## Use

The default endpoint is `ws://127.0.0.1:7125/websocket`. The examples below send G-code to the named Moonraker instance.

```bash
klip "GET_POSITION"
echo "QUERY_ENDSTOPS" | klip
klip < diagnostics.gcode
set -o pipefail
klip "GET_POSITION" | tee position.log
klip --host printer.local "STATUS"
klip --host printer.local --port 7125 --connect-timeout 5 --timeout 60 "STATUS"
klip --follow
klip --interactive
```

In one-shot mode, arguments are joined with spaces. Quote a script to preserve internal spacing or newlines. With no arguments, `klip` reads redirected stdin through EOF and submits the entire input as one script. While following, it prints future console broadcasts until interrupted or disconnected. Interactive mode submits one non-blank line at a time and continues after ordinary command errors. It retains exit status 5 after any such error if the session then ends normally. Ctrl-D exits an interactive terminal session. Ctrl-C closes the local connection in either persistent mode.

`--connect-timeout` bounds the upgrade and defaults to 5 seconds. `--timeout` bounds each RPC, including its send, and defaults to 30 seconds. Follow mode has no overall duration limit. A timeout, lost reply, or interrupt can leave G-code running on the server. Each invocation sends a given request at most once.

### Authentication and TLS

Connections trusted by Moonraker can open without credentials. For protected connections, set either `MOONRAKER_API_KEY` or `MOONRAKER_ACCESS_TOKEN` in the process environment. The client sends an existing API key in `X-Api-Key` or an existing Moonraker JWT in `Authorization: Bearer`. Use a TLS endpoint for credentials across an untrusted network. An explicit URL also supports proxy path prefixes.

```bash
read -rs -p 'Moonraker API key: ' MOONRAKER_API_KEY
printf '\n'
MOONRAKER_API_KEY="$MOONRAKER_API_KEY" \
  klip --url wss://printer.example.net/moonraker/websocket "STATUS"
unset MOONRAKER_API_KEY
```

TLS certificates use Python's normal trust store and hostname verification. To use a private CA, set `SSL_CERT_FILE` to a trusted CA bundle. See [Moonraker authorization](https://moonraker.readthedocs.io/en/latest/external_api/authorization/).

### Output and exit status

By default, stdout carries console notification text. CLI diagnostics and interactive prompts go to stderr. Console messages are broadcasts from the printer and can include other clients' output. One-shot mode displays broadcasts received up to the matching RPC reply. Use follow mode for messages emitted later.

Use `--json` for newline-delimited JSON events on stdout. A console event has scope `broadcast` and no request identifier. A result event has the local JSON-RPC request ID and outcome. Result events can include a `message` and `rpc_code`. An outcome of `completed` means Moonraker replied with `"ok"`. A pre-submission connection failure is reported through stderr and exit status. Follow mode emits console events only.

```json
{"type":"console","scope":"broadcast","text":"// Klipper state: Ready"}
{"type":"result","request_id":1,"outcome":"completed"}
```

| Exit | Meaning |
| ---: | --- |
| 0 | Script completion confirmed, or clean interactive EOF with no RPC failures |
| 1 | Local I/O failure, including a closed stdout pipeline |
| 2 | Invalid arguments or configuration, or empty one-shot input |
| 3 | Session could not open or the persistent session failed outside a G-code request |
| 4 | Authentication or authorization rejected |
| 5 | Moonraker returned a definitive RPC failure. Earlier script lines may already have run |
| 6 | Execution outcome unknown. Check printer state before deciding whether to issue the command again |
| 130 / 143 | Interrupted by SIGINT / SIGTERM. An in-flight request can have an unknown outcome |

## Run the qualification suite

From the checkout, activate the same environment used to install `klip` and run:

```bash
python -m unittest discover -v
```

Tests launch an installed command from Bash and use ephemeral loopback listeners and a pseudo-terminal. The TLS case also uses the `openssl` command to generate a disposable certificate. It is skipped when that tool is unavailable. See the [architecture](docs/ARCHITECTURE.md), [qualification report](docs/QUALIFICATION.md), and [engineering journal](JOURNAL.md).

Original project code is available under [AGPL-3.0-only](LICENSE).
