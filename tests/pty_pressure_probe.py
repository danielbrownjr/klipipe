"""Report selected milestones around real editor pressure to a test-only file."""

import json
import os
import sys
import termios
import time

from klipipe.cli import Output, main
from klipipe.interactive_terminal import CharacterInput
from klipipe.streams import MAX_BUFFER_BYTES, MAX_TERMINAL_BATCHES, StreamWriter

from pty_session_owner import restored_terminal_modes


def probe(receipt_path, args):
    with open(receipt_path, "wb", buffering=0) as receipt:
        started = time.monotonic()

        def report(kind, **data):
            entry = {"event": kind, "elapsed": round(time.monotonic() - started, 6), **data}
            receipt.write(json.dumps(entry).encode() + b"\n")

        def snapshot(writer):
            with writer.condition:
                return {
                    "submitted": writer.submitted, "delivered": writer.delivered,
                    "batches": len(writer.batches),
                }

        console = Output.console
        write = StreamWriter.write
        writer_failure = StreamWriter._fail
        restore = CharacterInput.restore
        received = 0
        admitted = 0
        console_writer = None

        def watched_console(output, message):
            nonlocal received, console_writer
            received += 1
            if received == 1 or received % 512 == 0:
                report("received", received=received, admitted=admitted, **snapshot(output.stdout))
            console_writer = output.stdout
            try:
                return console(output, message)
            finally:
                console_writer = None

        def watched_write(writer, text, *, result=False):
            nonlocal admitted
            offset = write(writer, text, result=result)
            if writer is console_writer and offset is not None:
                admitted += 1
            return offset

        def watched_failure(writer, message, *, stop=True):
            if writer.name == "stdout" and not writer.failed.done():
                report("writer-failure", message=message, stop=stop, received=received, admitted=admitted,
                       **snapshot(writer))
            return writer_failure(writer, message, stop=stop)

        def watched_restore(mode):
            foreground = mode.foreground()
            report("restoring", foreground=foreground, active=mode.active)
            try:
                restore(mode)
            except (OSError, termios.error) as error:
                report("restore-failed", errno=error.args[0])
                raise
            try:
                raw, settled = restored_terminal_modes(mode.fd, mode.saved)
            except (OSError, termios.error) as error:
                report("restore-inspection-failed", errno=error.args[0])
                raise
            report("restored", foreground=foreground, matches_saved=settled == mode.saved,
                   raw_flags=raw[3], settled_flags=settled[3], saved_flags=mode.saved[3],
                   changed_indices=[index for index, (observed, saved) in
                                    enumerate(zip(raw, mode.saved)) if observed != saved])

        report("started", max_buffer_bytes=MAX_BUFFER_BYTES, max_batches=MAX_TERMINAL_BATCHES,
               output_flags=termios.tcgetattr(0)[1])
        Output.console = watched_console
        StreamWriter.write = watched_write
        StreamWriter._fail = watched_failure
        CharacterInput.restore = watched_restore
        try:
            sys.argv = ["klip", *args]
            status = main()
            report("exit", code=status, received=received, admitted=admitted)
            return status
        finally:
            Output.console = console
            StreamWriter.write = write
            StreamWriter._fail = writer_failure
            CharacterInput.restore = restore


if __name__ == "__main__":
    sys.exit(probe(sys.argv[1], sys.argv[2:]))
