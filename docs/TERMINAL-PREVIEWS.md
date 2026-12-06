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

## Mobile layout and width changes

At 24, 32 and 40 columns Klipipe used a one-line connection header and `k>`. At 60 and 80 columns it used the desktop header, shortcut hint and `klip>`. The unlisted override produced the compact layout at 80 columns as well. Ctrl-D exited 0 in each capture.

A private 28 × 12 tmux 3.6 pane showed this compact session. The title and prompt rendered in bold cyan.

```text
KliPipe  127.0.0.1:00000
k> STATUS
// Klipper state: Ready
k>
```

In a separate tmux session, a draft `STAT` stayed visible at the original `klip>` prompt when the pane shrank from 80 to 32 columns. Completing the draft produced `STATUS` and the next prompt was `k>`. The pane then grew to 60 columns while `GET_` was being typed. The mock again observed one complete command, and the next prompt returned to `klip>`.

```text
KliPipe | ws://127.0.0.1:00000
Enter sends  |  Ctrl-D exits
klip> STATUS
// Klipper state: Ready
k> GET_POSITION
// X:7.000 Y:8.000 Z:9.000
klip>
```

On the second resize, tmux reported a 60-column pane while the kernel terminal still reported 32. The replay waited for the kernel width to reach 60 before pressing Enter. The local panes exercise PTY sizing and resize handling. An iPhone running Blink was unavailable. [tmux window sizing](https://github.com/tmux/tmux/wiki/Advanced-Use#window-sizes) · [Blink terminal gestures](https://docs.blink.sh/)

## Plain terminal and narrow help

With `NO_COLOR=1` on `xterm-256color`, or with `TERM=dumb`, the 38-column session produced identical bytes without ANSI styling. Ctrl-D finished the prompt line and exited 0.

```text
KliPipe  127.0.0.1:00000
k>
```

At 24 columns the longest help line measured 24 columns. At 38 columns it measured 37. Compact help keeps the option groups and adds the following key reference.

```text
Keys:
  Enter sends
  ^U clears the line
  ^D exits if empty.
  ^C disconnects.
```

## Follow and deadline diagnostics

In follow mode, the mock broadcast one live status line. Ctrl-C ended the session with exit 130. The title rendered in bold cyan.

```text
KliPipe | ws://127.0.0.1:00000
Following  |  Ctrl-C exits
// Klipper state: Ready
^C
```

The same follow session at 32 columns used the compact header.

```text
KliPipe live  127.0.0.1:00000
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
