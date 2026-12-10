# PHASEGLASS presentation contract

The internal Stage 4 workbench consumes immutable snapshots. Curses and
input belong to the foreground main thread. The observer thread owns
its dedicated WebSocket and processes lifecycle updates independently.
The shell uses the Stage 3 `window.refresh()` path for blocking
presentation output. Color and keypad initialization use the shell's
private nonblocking terminal output descriptor. No runtime package,
entry point, or public CLI option was added in Stage 4.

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

The deck pages through discovered entities with three scopes in the
wide layout. The compact tier has one scope and a paged reading index.
The focused scope supports all admitted identities. Static internal
panel specifications declare capability requirements, minimum dimensions
and priorities for the lower band. Narrow job details can be scrolled.
Color is optional. The 31-column by 15-row minimum has a reduced cover
below it, with no observer startup until there is a supported viewport.

Missing or invalid readings get state labels and graph gaps. Stale
last values are explicitly identified and kept separate from current
generations. Field age is the last valid field receipt age. Link
activity is tracked separately, so a healthy unchanged subscription
field remains current. Graph arithmetic uses checked finite ranges.
The rendering boundary escapes terminal controls and limits cell use.
Credential masking occurs in upstream normalization before clipping.

## Operation within the internal session

| Key | Action |
| --- | --- |
| `d` / `f` / `j` | Deck / focused scope / job and link detail |
| `1`–`3`, arrows, `[` and `]` | Direct scope selection, paging or context navigation |
| `s` / Space | Change scale / hold the current snapshot for inspection |
| `o` / `c` | Observation timeline / live responses |
| `v` / `x` | Opt into future observation excerpts / change timeline source filter |
| `p` / `r` / `/` | Catalog / refresh current catalog / bounded local filter |
| `a` | Compare the two explicitly selected local Afterimage files |
| `t` / `?` / `q` | Cycle Neon, Instrument and Monochrome / context help / quit |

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
