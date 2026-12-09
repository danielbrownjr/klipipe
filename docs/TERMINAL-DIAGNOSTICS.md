# Terminal diagnostic boundary

Matched RPC rejections can include a message supplied by the peer. Klipipe masks its configured credential and safely renders that detail in the `klip:` diagnostic when stderr is a terminal. The same protection applies to the stderr terminal in JSON mode. JSON mode keeps diagnostics free of CLI-added styling.

The terminal excerpt preserves printable Unicode, including ordinary accented and right-to-left text. It renders newlines and carriage returns as `\n` and `\r`, backslashes as `\\` and other nonprintable characters as visible escapes. That covers ANSI and OSC introducers, C0 and C1 controls, bidirectional formatting characters, Unicode line separators and lone surrogates. The message is bounded to 512 rendered characters and the RPC code to 32, with a trailing `...` on a clipped field. Clipping preserves complete escapes. These limits count displayed code points before terminal layout, so they do not promise that a narrow terminal will show a single physical row.

Redirected stderr carries the credential-masked diagnostic bytes. Structured stderr fallback records use JSON. A viewer that interprets controls can apply bytes from a saved diagnostic log to its terminal.

## Console text on stdout

Plain console output written directly to a terminal preserves printable text, literal backslashes, and LF line breaks. Klipipe renders other nonprinting characters as visible escapes, including tabs, carriage returns, C0 and C1 controls, bidirectional formatting characters and Unicode line and paragraph separators. This boundary uses stdout's terminal status independently of stderr, color settings, and terminfo.

Pipes and files receive the credential-masked payload with the usual line delimiter. JSON Lines encode the masked payload as data. Use `--raw-console` in plain one-shot, interactive, or follow mode to allow a trusted upstream to supply terminal controls directly. Credential masking and the separate stderr diagnostic policy still apply. The display can still contain misleading printable text, and masking one configured credential leaves unrelated secrets in the payload.

The loopback PTY fixtures compare emitted bytes with redirected and JSON controls and exercise a missing terminfo entry, `NO_COLOR`, a dumb terminal, and the ordinary configured terminal. Console fixtures also check the raw opt-in on a private PTY and verify that it does not expose active controls from a separate RPC diagnostic. The PTY helper drains the controlling terminal concurrently with child exit, as required by the existing Darwin exit behavior. Local results are Linux PTY evidence. See [Darwin qualification history](TERMINAL-QUALIFICATION.md).
