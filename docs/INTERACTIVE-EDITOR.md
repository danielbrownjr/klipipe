# Interactive editing and session history

Run `klip --interactive` with stdin, stdout and stderr on the same
foreground terminal. The editor requires terminfo entries for erase and
cursor movement. It uses the existing compact prompt as the terminal gets
narrower and redraws it when the window changes. The plain setting disables
color and leaves editing available on compatible terminals.

Up and Down browse the last 100 submitted nonblank lines, with a second
limit of 64 KiB of UTF-8 history. The oldest entries are dropped to meet
both limits. Repeated lines and lines rejected by the peer remain valid
history entries. Navigating back to the current line restores its prior
text and cursor. Editing a recalled line leaves the saved entry intact.
Enter sends the current line once. Recall, cursor movement, a redraw and
bracketed paste do not submit a line. Klipipe creates no history file.
Exiting ends both the draft and its history.

Left and Right move a Unicode code point. Home, End, Ctrl-A and Ctrl-E
move to either end. Backspace and Delete remove text. Ctrl-U clears the
draft. Ctrl-D exits on an empty line. Ctrl-C ends the session. The viewport
uses a bounded approximation of terminal cell widths and scrolls long
drafts without changing the script. Emoji clusters and ambiguous-width
characters can occupy a different width on a particular terminal. The
line limit is 16 KiB UTF-8. An over-limit draft needs an edit, clear or
history selection before Enter can submit it. Single-line printable
bracketed pastes are accepted as drafts. Multiline and over-limit
bracketed pastes are refused without changing the existing draft.
This protection requires support for bracketed paste in the terminal.
Klipipe enables it at startup, on editor redraw and after foreground
resume. A terminal that sends unframed input can deliver pasted newlines
as ordinary Enter keystrokes. Paste a single line on such terminals.

When any stream is redirected, the streams are attached to different
terminals, JSON or `--raw-console` is requested, or terminfo is unavailable,
the canonical input path remains in use. It preserves shell pipelines,
existing UTF-8 line behavior, and the terminal's configured editing keys.
Live peer responses still arrive while a script is in flight.

The editor keeps its draft independent of display output. Genuine terminal
replies on stdin do not edit or submit it. A recovery key cancels an
unfinished escape sequence. If a draft was present, the editor shows a
warning and waits for a new edit before accepting Enter. Ctrl-D can still
exit from an empty draft. Oversized control strings are discarded within
bounded state without inserting their tail.

By default, human terminal console text retains printable characters and
LF line breaks and escapes terminal and formatting controls. Credential
masking happens first. Redirected and JSON output retain their previous
representation. `--raw-console` relaxes terminal protection and selects
canonical input. [Terminal output boundaries](TERMINAL-DIAGNOSTICS.md)

On a job-control shell, Ctrl-Z restores terminal input attributes and
attempts to disable bracketed paste before stopping Klipipe. The process
reapplies editing mode once the shell gives it foreground ownership.
`fg` restores the pending draft, cursor and history. A backgrounded job
does not read input or start new terminal writes while it awaits foreground
ownership. Output queued before or during the pause remains ordered and
subject to the existing buffer limit. An in-progress kernel write, an
unavailable terminal or SIGKILL can prevent display cleanup.

Klipipe orders redraw controls on stderr with console writes on stdout
when both target the same tty. It coalesces dirty prompts during bursts
and defers drawing while the queue is backed up. The queue byte and batch
limits and normal termination policies still apply. Output failure can
end the session with exit 1 and a diagnostic where stderr is writable.

Each explicit submission produces at most one client request. A lost
reply or an interrupted session can leave execution undetermined.
Klipipe never automatically retries or replays a script.

## Command completion

Type an ASCII prefix, such as `SET_HE`, and press Tab at the end of
the first command token. Matching is case-insensitive. Arguments and
comments to the right stay intact. Completion skips line numbers,
checksummed lines and a cursor within an unfinished token. Tab inserts
nothing. It writes up to eight sorted names above the prompt and restores
the current draft and cursor. Repeated Tab on the same draft and catalog
does not repeat a batch already queued for scrollback. If the list
includes `Ctrl-F inserts`, press Ctrl-F to insert the unique suffix.
Enter sends exactly the text now in the draft. Ctrl-F leaves the draft
intact if it has changed or the full suffix would exceed 16 KiB.

Ctrl-R refreshes the catalog for an eligible prefix. During an existing
discovery read, further discovery keys leave that read in place. Press Tab
again if an intervening edit made its suggestions stale. Paste and
terminal escape sequences never initiate completion. The same shared tty
requirements apply as for the editor. JSON, redirected I/O, raw console
mode and canonical fallback have no completion action.

The first read uses the existing authorized connection and a one-shot
`printer.objects.query` for `gcode.commands`. Catalogs expire after
30 seconds or on a Klippy lifecycle notification or connection loss.
Klipipe holds at most 512 validated names in memory and saves none to
disk. `+N more` counts known matching names beyond the eight shown.
`Catalog limited` marks incomplete discovery and disables suffix offers.
`No known matches` means a limited catalog has no matching validated
names. `No matches` means a complete catalog has none. Unsupported
spellings and names matching the configured credential are omitted.
If output is congested, a later Tab can retry a batch that was declined.

`Completion unavailable` and `Completion timed out` leave the draft
editable on a usable connection. An obsolete reply draws no status.
Fatal protocol errors, such as invalid JSON or a frame over the existing
1 MiB limit, end the session and can discard an unsent draft. A failed
completion read never submits or replays that draft.

Typing stays responsive during discovery. Enter discards the proposal
and can wait for the current read's remaining one-second deadline
before sending the explicit script. A lost connection can prevent the
send. Late replies are ignored and scripts are never replayed. Catalog
membership carries no claim about printer readiness, command origin or
execution. Completion and the CLI transport are not independent safety
or emergency-stop systems.
