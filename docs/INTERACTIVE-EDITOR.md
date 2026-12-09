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

When any stream is redirected, the streams are attached to different
terminals, machine-readable output is requested, or terminfo is unavailable,
the canonical input path remains in use. It preserves shell pipelines,
existing UTF-8 line behavior, and the terminal's configured editing keys.
Live peer responses still arrive while a script is in flight.

The editor retains logical input separately from the output terminal. It
does not interpret peer content as key input. Unrecognized terminal reply
sequences on stdin do not edit or submit the draft. Console stdout remains
raw except for established credential masking. Malicious peer output can
still affect how a terminal emulator renders it, so trust the console
sources on a shared terminal. Redirected streams remain suitable for
recording or parsing. Klipipe orders redraw controls on the stderr
descriptor with console writes on stdout when both target the same tty.
Keyboard handling and tracked terminal attributes are restored on normal
and handled signal exits. A killed process or an unavailable output tty
can prevent display cleanup.

Each explicit submission produces at most one client request. A lost
reply or an interrupted session can leave execution undetermined.
Klipipe never automatically retries or replays a script.
