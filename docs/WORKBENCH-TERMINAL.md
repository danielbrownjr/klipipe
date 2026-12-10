# PHASEGLASS terminal shell

The internal `klipipe.workbench.app.run(url)` owns curses on the main
thread and consumes immutable snapshots. Its `draw(screen, snapshot)`
hook is for presentation and synthetic qualification. The only default
view is a bounded status screen showing separate link and Klippy state,
an optional post-resume notice and the current dimensions. Layouts and
public invocation belong to later stages. [Observer transport](WORKBENCH-TRANSPORT.md)

## Startup and modes

Validate both terminal descriptors, TERM, curses, terminfo, terminal
dimensions and foreground ownership before any connection or mode
change. Diagnostics contain fixed text. A valid terminal below 31
columns or 15 rows enters a reduced cover. The observer starts once on
the first usable size. Resizing down after startup keeps the active
worker. The cover accepts the same quit key as the status screen.

Save every termios attribute before acquisition. Enable cbreak and
signal generation, disable echo and IXON, and save that program mode
for curses. The kernel honors the terminal's configured signal
characters. Ctrl-S and Ctrl-Q are inert application input, with no
XOFF/XON effect under PHASEGLASS ownership. The shell accepts `q` to
quit and ignores other ordinary input. It never enables, disables or
otherwise owns bracketed paste. The terminal has no executable draft or
key-to-RPC path.

## Worker and foreground lifecycle

The application starts one observer worker with its own asyncio loop
and socket. The worker runs its existing Stage 2 transport, including
the one-second WebSocket close policy. Snapshots need no call into
that loop. The application joins the worker after stopping and
restoring the terminal on ordinary exit. Worker diagnostics and
auth/TLS dispositions are surfaced without raw exception contents.

The shell installs its SIGTSTP request handler before
curses initialization, so the library and application do not compete
for suspension. An actual Bash PTY comparison with stock curses
confirmed that a direct IXON clear was lost on `fg`, even though shell
modes were otherwise restored. The shell ends the curses screen,
restores the saved kernel attributes and stops with SIGSTOP. When
continued in the background it checks foreground ownership without
reading, drawing or restoring the terminal. It recaptures the current
foreground baseline on `fg`, reacquires the explicit program modes
and redraws. Suspended processes do not process the network. Once
continued, the worker can run without waiting for foreground
presentation. The status scaffold identifies a view awaiting a
post-resume frame, and renders the worker's actual connection lifecycle
as it updates.

## Shutdown and receipt interpretation

| Result | Exit status |
| --- | ---: |
| Ordinary quit | 0 |
| Startup terminal/environment error | 2 |
| Observer/configuration or presentation error | 3 |
| SIGINT, SIGTERM, SIGHUP, SIGQUIT | 130, 143, 129, 131 |
| Forced termination without a catchable-signal status | 3 |

CPython writes the caught signal number to a nonblocking wakeup pipe.
A separate watchdog thread monitors the pipe, even when the main
thread is inside a GIL-releasing terminal write. Ordinary cleanup also
arms the deadline. On the first shutdown request the watchdog allows
one second for cleanup, then attempts an ownership-checked
`tcsetattr(TCSANOW)` and exits the process if cleanup has not finished.
The synthetic suite uses a 2.5-second end-to-end tolerance for signal
delivery, polling and scheduling and records measured timing. Termios
restoration happens before potentially blocked display reset. The
watchdog itself never calls curses, tries to write a visual reset,
waits for network I/O or changes another foreground process's terminal.

The presentation path uses `window.refresh()`, which releases the
GIL around `wrefresh` on the tested Python builds. `curses.doupdate()`
holds it on those builds. Visual reset waits for output capacity while
the watchdog remains armed, then calls `endwin` with a private
nonblocking tty file description. The original stdout description and
its flags are preserved. The exact kernel attributes are restored and
checked again after ordinary display cleanup. SIGTERM on an
unreadable PTY can therefore restore attributes even though the visible
alternate-screen exit cannot be delivered. Forced exit closes the
worker socket through process teardown, while ordinary stop joins the
worker and closes the socket through its context manager.
[CPython curses refresh implementation](https://github.com/python/cpython/blob/v3.14.0/Modules/_cursesmodule.c#L2266-L2296)

Catchable-signal handling depends on the process being scheduled and
on the controlling tty still existing. SIGKILL cannot be handled.
Foreground ownership checks skip unsafe restoration when the shell or
another job owns the terminal. Job suspension waits for a cooperative
presentation boundary. A blocked writer is handled by the shutdown
signals. HUP on a disappeared terminal and any failed kernel ioctl
limit what can be restored. Linux PTY results qualify the described
local shell paths. Actual native terminal clients require separate
evidence.
