# Help on narrow terminals

Help on a terminal uses the actual stdout width. The compact profile keeps
the option list and adds an interactive key reference. At widths below 24
columns, descriptions and argument labels wrap without splitting a word.
Option spellings remain intact, so an individual spelling wider than the
screen occupies its own logical line and may wrap visually in the terminal.
This preserves a usable spelling even on a 12-column display.

Redirected help keeps the desktop profile. Help is plain text independently
of terminal color support or the presence of terminfo. Usage emitted for a
parsing error and option parsing retain their existing behavior.
