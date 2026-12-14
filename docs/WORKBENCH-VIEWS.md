# PHASEGLASS presentation contract

The workbench consumes immutable snapshots. Curses and
input belong to the foreground main thread. The observer thread owns
its dedicated WebSocket and processes lifecycle updates independently.
The shell uses the Stage 3 `window.refresh()` path for blocking
presentation output. Color and keypad initialization use the shell's
private nonblocking terminal output descriptor.

## Invocation

One Klipipe installation provides `klip` and `phaseglass`. Start the
read-only workbench with `klip -pg`, `klip --pg`, or `phaseglass`.
Both selectors use ASCII hyphens. Use the exact selector as the first
argument to `klip`, then give whole workbench option names. The selector
has no meaning after `--` or inside a classic script. Use classic
`klip --interactive` for explicit G-code execution. PHASEGLASS has no
emergency-stop function.

| Option | Meaning |
| --- | --- |
| `--url URL` | Full `ws://` or `wss://` endpoint, including the WebSocket path |
| `--host HOST`, `--port PORT` | Construct a `ws://` endpoint at `/websocket`. Defaults to `127.0.0.1:7125`. |
| `--theme` | Starting theme, one of `neon`, `instrument`, or `mono`. Defaults to Neon. |
| `--fps FPS` | Presentation ceiling, an integer from 1 to 10. Defaults to 5. |
| `--ascii` | Use ASCII presentation glyphs |
| `--afterimage BEFORE AFTER` | Explicitly select two local snapshot files. Press `a` to compare them. |
| `--help`, `--version` | Print help or the installed distribution version and exit |

Use either `--url` or the host/port options. URLs exclude credentials,
query strings and fragments. Set either `MOONRAKER_API_KEY` or
`MOONRAKER_ACCESS_TOKEN` in the environment for protected endpoints.
A connection carrying credentials requires `wss://` or a literal
loopback IP address. Standard certificate verification applies.
`SSL_CERT_FILE` can point to a trusted CA bundle. Use
`--afterimage ./before.json ./after.json` if a relative filename needs
to be distinguished from an option. The comparison itself is local.

PHASEGLASS requires a foreground TTY for both input and output, Python
curses and a full-screen terminfo entry. The observer stays idle at
startup until the terminal reaches 31 columns by 15 rows. `NO_COLOR`
selects monochrome styling, and limited terminfo color support falls
back to a smaller palette or monochrome. Python diagnostic color
settings are separate from curses presentation. The launcher prints
plain help and argument diagnostics. The local qualification scope
is Linux x86-64 PTYs. Native ARM64, Apple Silicon, Ghostty and Blink/SSH
acceptance are separate.

## Layout and provenance

The title, themed rounded panels, thermal scope grid, focus, Braille
graphs, sparklines, theme names, navigation and comparison presentation
are adapted from the selected Neon experiment at
`1929580dd8954a6616f26422e54c135ce3de5117`. The reference files are
`experiments/neon/concept.py`, `experiments/neon/graphs.py` and
`experiments/neon/workbench_views.py`. Production views use the
accepted generic capabilities and typed fields. Job details distinguish
file and display progress. Commanded extruder is a reported identity.
Link and Klippy state are distinct and neither implies machine safety.

The Deck pages through admitted instruments. The development build starts
in Auto, which uses three columns by two rows from 77 columns by 30 rows.
The wide tier starts at 68 columns by 20 rows. When space is limited in
that tier, the Deck keeps the preferred column count and uses one row.
The compact tier has one scope and a paged reading index. Below 31 columns
by 15 rows the reduced cover asks for a resize, and observer startup waits
for a supported viewport. Expanding restores the preferred grid. The Deck
shows the preferred and effective layouts when they differ.

The selected instrument keeps its focus by object identity during resize
and when switching to the focused scope. If it is temporarily unavailable,
the view focuses the first eligible instrument. An explicit selection
replaces that anchor. The focused scope supports all admitted identities.
Static internal panel specifications declare capability requirements,
minimum dimensions and priorities for the lower band. Narrow job details
can be scrolled. Color is optional.

Missing or invalid readings get state labels and graph gaps. Stale
last values are explicitly identified and kept separate from current
generations. Field age is the last valid field receipt age. Link
activity is tracked separately, so a healthy unchanged subscription
field remains current. Graph arithmetic uses checked finite ranges.
The rendering boundary escapes terminal controls and limits cell use.
Credential masking occurs in upstream normalization before clipping.

## Controls

| Key | Action |
| --- | --- |
| `d` / `f` / `j` | Deck / focused scope / job and link detail |
| `l` in Deck | Open in-session Deck layout settings |
| `i` in Deck | Open in-session instrument settings |
| `1`–`3`, arrows, `[` and `]` | Select one of the first three instruments, step through instruments across Deck pages, or navigate the current view |
| `s` / Space | Change scale / hold the current snapshot for inspection |
| `o` / `c` | Observation timeline / live responses |
| `v` / `x` | Opt into future observation excerpts / change timeline source filter |
| `p` / `r` / `/` | Catalog / refresh current catalog / bounded local filter |
| `a` | Compare the two explicitly selected local Afterimage files |
| `t` / `?` / `q` | Cycle Neon, Instrument and Monochrome / context help / quit |

Deck layout settings show the proposed grid and what fits the current
terminal. Press `1`–`3` to set the column count, `r` to toggle one or two
rows, and `a` to select Auto. Enter applies the pending choice and
returns to Deck. Esc discards the choice and returns to Deck. Settings
apply to the current workbench session. Auto changes only the grid.

Instrument settings show one full object ID at a time, with its
position, availability, visibility and pin state. Press arrows or
`[` / `]` to choose an instrument, `-` / `+` to move it earlier or
later within its pin group, `p` to toggle its thermal pin, or `x` to
hide or restore it. Fans can be moved, hidden and restored. Missing
instruments with saved preferences remain editable. Press `r` to
stage a full reset of the grid, order, pins and hidden set. Enter
applies all pending changes and Esc discards them. Use `?` for help.

Pins precede ordinary instruments and continue onto later pages when
needed. Hiding an instrument retains its saved position and pin.
Hiding the focused instrument moves focus to the first remaining
eligible instrument. Restoring an instrument preserves the current
focus, or supplies one when the Deck was empty. If all instruments are
hidden, reopen instrument settings to restore them or reset the Deck.
The editor reports when a change would exceed 32 preferred identities,
including saved preferences for missing instruments.

Observation starts in metadata-only mode. The timeline distinguishes
live responses, inferred commands recovered from history, continuity
gaps and connection/lifecycle generations. When disclosure is turned
off, excerpts are cleared from the event ring and any held snapshot is
released. A later opt-in discloses only new eligible events. Existing
terminal scrollback is outside the application's ownership. The
transport ordering limitation in the Stage 2 contract still applies.

Catalog opening requests one current catalog when the observer is ready.
Use `r` after readiness if the page was opened during startup. The
catalog has at most 512 validated names and marks limited results.
The one catalog projection is `printer.objects.query` for
`{"objects":{"gcode":["commands"]}}`. It shares the single observer RPC
slot, includes queue time in its absolute one-second deadline, and
expires after 30 seconds or a generation change. Filtering is local.
Enter ends filter editing and has no dispatch action. Paste mode remains
unchanged by the workbench. Clipboard bytes outside the filter may be
interpreted as ordinary navigation keys. Every observer operation is
read-only.

Afterimage opens only the explicitly selected local files, applies the
classic parsing limits and uses the same structured comparison as the
classic formatter. Exact reported decimal differences and rounding
annotations are retained. A finding marks changes beyond the visible
digit bound. No network request or new snapshot write is involved.

## Cadence and restoration

Visible state changes, user interaction, applicable age labels, resize
and theme changes determine refresh eligibility. Refreshes coalesce at
a default maximum of 5 fps and a hard ceiling of 10 fps. There is no
network await on the presentation path. Terminal and watchdog behavior
remain as described in [the terminal contract](WORKBENCH-TERMINAL.md).
Kernel termios restoration, visible screen reset, orderly worker close
and forced process termination are separate outcomes.
Ctrl-Z hands the terminal back to the shell, and `fg` resumes the view.
The workbench disables IXON while in the foreground, so Ctrl-S does not
pause output. If the reader remains blocked during shutdown, the
watchdog can restore kernel attributes and exit even when a visible
screen reset cannot reach the terminal. After return to the shell,
`reset` can reinitialize the display if it remains garbled.
