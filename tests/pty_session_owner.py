"""Keep the test tty valid while inspecting the foreground command's exit."""

import fcntl
import json
import os
import signal
import struct
import sys
import termios


def restored_terminal_modes(fd, expected):
    raw = termios.tcgetattr(fd)
    if sys.platform == "darwin":
        pending = expected.copy()
        pending[3] |= termios.PENDIN
        if raw != expected and raw == pending:
            # XNU sets PENDIN on return to canonical mode. FIONREAD lets
            # the line discipline process pending input without consuming it.
            fcntl.ioctl(fd, termios.FIONREAD, struct.pack("i", 0))
            return raw, termios.tcgetattr(fd)
    return raw, raw


def run(report, command):
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    initial = termios.tcgetattr(0)
    start_read, start_write = os.pipe()
    child = os.fork()
    if child == 0:
        os.close(start_write)
        report.close()
        try:
            os.setpgid(0, 0)
            if os.read(start_read, 1) == b"x":
                os.close(start_read)
                os.execvp(command[0], command)
        except OSError as error:
            print(f"PTY fixture could not start test command: {error}", file=sys.stderr)
        os._exit(127)

    os.close(start_read)
    status = None
    try:
        # The command owns the foreground group. VINTR goes to it alone.
        os.setpgid(child, child)
        os.tcsetpgrp(0, child)
        print(json.dumps({
            "pid": child, "foreground": os.tcgetpgrp(0), "initial_modes": repr(initial),
        }), file=report, flush=True)
        os.write(start_write, b"x")
        _, status = os.waitpid(child, 0)
    finally:
        os.close(start_write)
        if status is None:
            os.waitpid(child, 0)

    returncode = os.waitstatus_to_exitcode(status)
    # Read actual modes after the command is reaped, before Darwin can
    # revoke the controlling tty on session-owner exit.
    raw, modes = restored_terminal_modes(0, initial)
    print(json.dumps({
        "returncode": returncode, "modes": repr(modes), "raw_modes": repr(raw),
    }), file=report, flush=True)
    return returncode


if __name__ == "__main__":
    with os.fdopen(int(sys.argv[1]), "w") as report:
        code = run(report, sys.argv[2:])
    if code < 0:
        signum = -code
        if signum != signal.SIGKILL:
            signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)
    sys.exit(code)
