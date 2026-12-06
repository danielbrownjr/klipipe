# KliPipe terminal previews

Captured with the installed `klip 0.1.1` candidate on Linux x86-64, CPython 3.14.4 and websockets 16.1.1. The sessions used a loopback Moonraker mock. The transcript renders terminal erase characters, strips styling, and replaces the assigned port with `00000` to preserve its width. The notes identify the styling observed in the captures.

## Interactive at 80 columns

```text
KliPipe | ws://127.0.0.1:00000
Enter sends  |  Ctrl-D exits
klip> STATUS
// Klipper state: Ready
klip> PREVIEW_ERROR
klip: Moonraker RPC 400: mock command rejected
klip> ^C
```

The title and prompt rendered in bold cyan. The definitive RPC failure used a red `klip:` prefix. The mock rejects the synthetic `PREVIEW_ERROR` line. The first command was typed as `STATO`, then corrected with Backspace and `US` before Enter. The mock received one `STATUS` for that edit. Another prompt appeared after the rejection. Ctrl-C ended the local session with exit 130.

## Interactive in a 28 × 12 tmux pane

```text
KliPipe | 127.0.0.1:00000
Enter sends  |  Ctrl-D exits
klip> STATUS
// Klipper state: Ready
klip>
```

A private tmux 3.6 session rendered the same cyan title and prompt. The header kept the host and port, and all UI lines fit the pane. A separate 22-column capture used `KliPipe | connected` and omitted the shortcut hint. The local panes approximate narrow mobile SSH windows.

## Plain terminal and narrow help

With `NO_COLOR=1` on `xterm-256color`, or with `TERM=dumb`, the 38-column session produced identical bytes without ANSI styling. Ctrl-D finished the prompt line and exited 0.

```text
KliPipe | ws://127.0.0.1:00000
Enter sends  |  Ctrl-D exits
klip>
```

At 38 columns, plain `klip --help` groups options by Session, Connection and Output. The longest captured line was 37 columns. This excerpt shows the opening and Session sections.

```text
usage: klip [OPTIONS] [GCODE]

KliPipe opens the Klipper G-code
console through Moonraker.

…

Session:
  --interactive  send one command per
                 input line
  --follow       stream live console
                 broadcasts
  --timeout SECONDS
                 G-code RPC deadline
```

## Follow and deadline diagnostics

In follow mode, the mock broadcast one live status line. Ctrl-C ended the session with exit 130. The title rendered in bold cyan.

```text
KliPipe | ws://127.0.0.1:00000
Following  |  Ctrl-C exits
// Klipper state: Ready
^C
```

A separate one-shot request timed out, exited 6 and was observed once by the mock. The diagnostic used a yellow `klip:` prefix.

```text
klip: execution outcome unknown: Moonraker RPC timed out
```

## Bash and redirected streams

A Bash pipeline sent `STATUS` and `GET_POSITION` as one multiline script. Redirected stdout contained these console lines. Stderr was empty.

```text
// Klipper state: Ready
// X:7.000 Y:8.000 Z:9.000
```

With `--json`, the same pipeline emitted two broadcasts and one result. Stderr was empty.

```json
{"type": "console", "scope": "broadcast", "text": "// Klipper state: Ready"}
{"type": "console", "scope": "broadcast", "text": "// X:7.000 Y:8.000 Z:9.000"}
{"type": "result", "request_id": 1, "outcome": "completed"}
```

In an interactive `--json` session with stdout redirected, the terminal showed only its own `STATUS` input echo. Redirected stdout contained the records below. In a separate interactive text session with stderr redirected, the diagnostics file stayed empty and the terminal got the echoed command and the console response.

```json
{"type": "console", "scope": "broadcast", "text": "// Klipper state: Ready"}
{"type": "result", "request_id": 2, "outcome": "completed"}
```
