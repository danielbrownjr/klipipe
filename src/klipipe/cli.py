import argparse
import asyncio
import codecs
import errno
import itertools
import json
import math
import os
import shutil
import signal
import stat
import sys
import textwrap
from importlib.metadata import version

from .client import Moonraker
from .completion import Completion
from .config import auth_headers, endpoint, is_cleartext_remote, positive_timeout
from .editor import LineEditor
from .errors import ClientError, RpcError, TransportClosed
from .interactive_terminal import EditorTerminal, PASTE_OFF, PASTE_ON, character_input, terminal_controls
from .observation import HISTORY_LIMIT, POLL_INTERVAL, Observation
from .snapshot import FIELDS, PRESET, capture_modes, compare, read_snapshot
from .streams import DIAGNOSTIC_DRAIN_TIMEOUT, INTERRUPT_DRAIN_TIMEOUT, StreamWriter
from .terminal import (
    columns, compact_authority, connection_label, escaped_excerpt, mobile_layout, render_console_text,
    styled, supports_color,
)

PROBE_TIMEOUT = 5.0
SNAPSHOT_TIMEOUT = 5.0
OBSERVATION_TIMEOUT = 5.0
RPC_DIAGNOSTIC_MESSAGE_CHARS = 256
RPC_CODE_DISPLAY_CHARS = 32
FALLBACK_MESSAGE_CHARS = 1024


class InputError(ClientError):
    def __init__(self, message: str):
        super().__init__(message, exit_code=1)


class Output:
    def __init__(self, as_json: bool, secret: str, *, mobile: bool, raw_console: bool, controls=None):
        self.as_json = as_json
        self.secret = secret
        self.mobile = mobile
        self.stdout = StreamWriter(sys.stdout, "stdout", terminal_stream=sys.stderr if controls else None)
        self.controls = controls if self.stdout.terminal_fd is not None else None
        self.editor_terminal = None
        self.stderr = StreamWriter(sys.stderr, "stderr")
        self.terminal_stderr = sys.stderr is not None and sys.stderr.isatty()
        self.human_terminal = not as_json and self.terminal_stderr
        self.color = self.human_terminal and supports_color(sys.stderr)
        self.safe_console = (
            not as_json and not raw_console and sys.stdout is not None and sys.stdout.isatty()
        )
        self.reported_failure = False
        self.reported_redaction = False
        self.interrupt_echo_line = False

    @property
    def failure(self):
        return self.stdout.error

    async def close(self) -> None:
        await asyncio.gather(self.stdout.close(), self.stderr.close())

    def redact(self, text: str) -> str:
        return text.replace(self.secret, "[redacted]") if self.secret else text

    def diagnostic(self, text: str, *, warning: bool = False, new_line: bool = False) -> None:
        prefix = styled("klip:", "33" if warning else "31", enabled=self.color)
        line_break = "\n" if new_line else ""
        line = f"{line_break}{prefix} {text}\n"
        if self.editor_terminal is not None and self.failure is None:
            self.editor_terminal.before_console()
            self.stdout.write_terminal(line)
            self.editor_terminal.redraw()
        else:
            self.stderr.write(line)

    def rpc_diagnostic(self, error: RpcError, *, unknown: bool = False) -> str:
        detail = self.redact(str(error))
        code = str(error.code)
        message = detail
        if self.terminal_stderr:
            code = escaped_excerpt(self.redact(code), limit=RPC_CODE_DISPLAY_CHARS)
            message = escaped_excerpt(detail)
        prefix = "execution outcome unknown: " if unknown else ""
        self.diagnostic(f"{prefix}Moonraker RPC {code}: {message}", warning=unknown)
        return detail

    def connected(self, url: str, *, following: bool) -> None:
        width = columns(sys.stderr)
        brand = "KliPipe"
        title = styled(brand, "1;36", enabled=self.color)
        address = connection_label(url)
        authority = self.redact(address.partition("://")[2])
        if mobile_layout(width, self.mobile):
            mode = " live" if following else ""
            target = compact_authority(authority, width - len(brand) - len(mode) - 2)
            if target:
                mode += f"  {target}"
            self.stderr.write(title + mode + "\n")
            return

        detail = ""
        for candidate in (self.redact(address), authority, "connected"):
            if candidate and len(brand) + 3 + len(candidate) <= width:
                detail = f" | {candidate}"
                break
        hint = "Following  |  Ctrl-C exits" if following else "Enter sends  |  Ctrl-D exits"
        self.stderr.write(title + detail + "\n" + (hint + "\n" if len(hint) <= width else ""))

    def prompt(self) -> None:
        # A resize takes effect at the next prompt. The tty owns the active line.
        marker = "k>" if mobile_layout(columns(sys.stderr), self.mobile) else "klip>"
        self.stderr.write(styled(marker, "1;36", enabled=self.color) + " ")

    def report_failure(self, *, completed: bool = False) -> None:
        if self.failure is not None and not self.reported_failure:
            prefix = "execution completed, but " if completed else ""
            self.diagnostic(f"{prefix}{self.failure}; output may be incomplete")
            self.reported_failure = True

    def write(self, text: str) -> None:
        self.stdout.write(text if text.endswith("\n") else text + "\n")

    def _fallback_result(self, event: dict) -> None:
        fallback = event | {"output": "incomplete"}
        message = fallback.get("message", "")
        if len(message) > FALLBACK_MESSAGE_CHARS:
            fallback["message"] = message[:FALLBACK_MESSAGE_CHARS]
            fallback["message_truncated"] = True
        self.stderr.write(json.dumps(fallback) + "\n", result=True)

    def console(self, text: str) -> None:
        if self.failure is not None:
            return
        masked = self.redact(text)
        if self.as_json:
            event = {"type": "console", "scope": "broadcast", "text": masked}
            if masked != text:
                event["redacted"] = True
            self.write(json.dumps(event))
        else:
            if masked != text and not self.reported_redaction:
                self.diagnostic(
                    "console text matched the configured credential and was redacted", warning=True,
                )
                self.reported_redaction = True
            rendered = render_console_text(masked) if self.safe_console else masked
            if self.editor_terminal is not None:
                self.editor_terminal.before_console()
                self.write(rendered)
                self.editor_terminal.redraw()
            else:
                self.write(rendered)

    async def finish(self, request_id: int, outcome: str, code: int,
                     message: str | None = None, rpc_code: int | None = None,
                     *, rejected: bool = False) -> int:
        event = {"type": "result", "request_id": request_id, "outcome": outcome}
        if message is not None:
            event["message"] = message
        if rpc_code is not None:
            event["rpc_code"] = rpc_code
        if rejected:
            event["dispatch"] = "rejected"

        target = None
        if self.as_json:
            if self.failure is not None:
                event["output"] = "incomplete"
            target = self.stdout.write(json.dumps(event) + "\n", result=True)
        try:
            if outcome == "unknown":
                delivered = await self.stdout.drain(
                    target, idle=INTERRUPT_DRAIN_TIMEOUT, maximum=INTERRUPT_DRAIN_TIMEOUT,
                )
            else:
                delivered = await self.stdout.drain(target)
        except asyncio.CancelledError:
            if outcome == "completed":
                self.diagnostic("execution completed; interrupted while writing stdout")
            if self.as_json:
                self._fallback_result(event)
            raise
        self.report_failure(completed=outcome == "completed")
        if self.as_json and (target is None or not delivered):
            self._fallback_result(event)
        return 1 if self.failure is not None and outcome == "completed" else code


class InteractiveInput:
    """Read Unix stdin while the socket remains active, with no blocked input thread."""

    def __init__(self):
        self.fd = sys.stdin.fileno()
        self.buffer = b""
        self.eof = False

    @staticmethod
    async def _wait_input(client: Moonraker, output: Output, ready) -> None:
        await asyncio.wait((ready, client.reader, output.stdout.failed), return_when=asyncio.FIRST_COMPLETED)
        if output.failure is not None:
            raise output.failure
        if client.reader.done():
            client.reader.result()

    async def _wait_foreground(self, client: Moonraker, output: Output, input_allowed) -> None:
        while not input_allowed.is_set():
            ready = asyncio.create_task(input_allowed.wait())
            try:
                await self._wait_input(client, output, ready)
            finally:
                ready.cancel()

    async def _read(self, client: Moonraker, output: Output, input_allowed=None) -> bytes:
        loop = asyncio.get_running_loop()
        while True:
            if input_allowed is not None:
                await self._wait_foreground(client, output, input_allowed)
            ready = loop.create_future()

            def stdin_ready():
                loop.remove_reader(self.fd)
                if not ready.done():
                    ready.set_result(None)

            try:
                loop.add_reader(self.fd, stdin_ready)
            except PermissionError:
                # Selectors such as epoll don't accept regular files.
                return os.read(self.fd, 4096)
            except OSError as error:
                if error.errno != errno.EINVAL:
                    raise
                # Darwin kqueue can reject /dev/null. Only that device is safe
                # to read immediately here without a readiness notification.
                device = os.fstat(self.fd)
                if not stat.S_ISCHR(device.st_mode) or not os.path.samestat(device, os.stat(os.devnull)):
                    raise
                return os.read(self.fd, 4096)
            try:
                await self._wait_input(client, output, ready)
            finally:
                loop.remove_reader(self.fd)
            if input_allowed is None or input_allowed.is_set():
                return os.read(self.fd, 4096)

    async def line(self, client: Moonraker, output: Output) -> str | None:
        if output.failure is not None:
            raise output.failure
        while b"\n" not in self.buffer and not self.eof:
            chunk = await self._read(client, output)
            self.buffer += chunk
            self.eof = not chunk
        if not self.buffer:
            return None
        line, _, self.buffer = self.buffer.partition(b"\n")
        try:
            return line.decode("utf-8").removesuffix("\r")
        except UnicodeDecodeError:
            raise InputError("interactive input is not valid UTF-8") from None


class EditedInput(InteractiveInput):
    def __init__(self, screen, client, ids, secret):
        super().__init__()
        self.screen = screen
        self.editor = LineEditor()
        self.completion = Completion(client, ids, self.editor, screen, secret)
        self.input_allowed = asyncio.Event()
        self.input_allowed.set()
        # Preserve the order of valid complete lines and malformed later bytes
        # even when the terminal delivers both in one read.
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="surrogateescape")
        self.keys = ""

    async def line(self, client: Moonraker, output: Output) -> str | None:
        line = None
        self.screen.begin(self.editor)
        try:
            while True:
                # Submitted commands can finish while the job is in the
                # background. Hold already decoded type-ahead as well as stdin.
                await self._wait_foreground(client, output, self.input_allowed)
                if not self.keys:
                    chunk = await self._read(client, output, self.input_allowed)
                    self.keys = self.decoder.decode(chunk, final=not chunk)
                    if not chunk and not self.keys:
                        return None
                for index, char in enumerate(self.keys):
                    if "\udc80" <= char <= "\udcff":
                        raise InputError("interactive input is not valid UTF-8")
                    action = self.editor.key(char)
                    if action is None:
                        continue
                    kind, value = action
                    if kind == "warning":
                        self.screen.warning(value)
                        continue
                    if kind in ("complete", "refresh_completion"):
                        self.completion.request(refresh=kind == "refresh_completion")
                        continue
                    if kind == "accept_completion":
                        self.completion.accept()
                        continue
                    self.keys = self.keys[index + 1:]
                    if kind == "submit":
                        self.completion.dismiss()
                        line = value
                    return line
                self.keys = ""
                self.screen.redraw()
        finally:
            self.screen.finish(line)


_COMPACT_OPTION = "--mobile"


class _HelpParser(argparse.ArgumentParser):
    def __init__(self, *, narrow_help_width: int | None, **kwargs):
        super().__init__(**kwargs)
        self.narrow_help_width = narrow_help_width

    def format_help(self) -> str:
        text = super().format_help()
        if self.narrow_help_width is None:
            return text
        # Wrap only displayed help. Keep parser errors, redirected help, and
        # complete option names intact even when a name is wider than the TTY.
        width = self.narrow_help_width
        lines = []
        for line in text.splitlines():
            if len(line) <= width:
                lines.append(line)
                continue
            content = line.lstrip()
            indent = " " * min(len(line) - len(content), 4)
            wrapped = textwrap.wrap(content, width - len(indent),
                                    break_long_words=False, break_on_hyphens=False)
            lines.extend(indent + part if len(indent + part) <= width else part for part in wrapped)
        return "\n".join(lines) + "\n"


def parser(argv: list[str]) -> argparse.ArgumentParser:
    terminal = sys.stdout is not None and sys.stdout.isatty()
    terminal_width = columns(sys.stdout) if terminal else shutil.get_terminal_size().columns
    options = itertools.takewhile(lambda argument: argument != "--", argv)
    # This option has no competing long-option prefix. argparse accepts its
    # unique abbreviations, including when the override follows a help option.
    forced = any(option.startswith("--") and len(option) > 2 and _COMPACT_OPTION.startswith(option)
                 for option in options)
    compact = terminal and mobile_layout(terminal_width, forced)
    width = max(24, terminal_width - 1)
    narrow_help_width = max(12, terminal_width) if terminal and terminal_width < 24 else None

    def formatter(prog):
        return argparse.RawDescriptionHelpFormatter(
            prog, width=width, max_help_position=4 if narrow_help_width is not None else 23,
        )

    def help_text(desktop, mobile):
        return mobile if compact else desktop

    examples = (
        'Examples:\n'
        '  klip "GET_POSITION"\n'
        '  klip < script.gcode\n'
        '  klip --interactive\n'
        '  klip --json --follow\n'
        '  klip --observe --show-text\n'
        '  klip --snapshot modes > before.json\n'
        '  klip --compare before.json after.json'
    )
    keys = (
        'Try: klip --interactive\n\n'
        'Keys:\n'
        '  Enter sends\n'
        '  ^U clears the line\n'
        '  ^D exits if empty.\n'
        '  ^C disconnects.'
    )
    command = _HelpParser(
        prog="klip",
        usage="%(prog)s [OPTIONS]" + (" " if width >= 29 else "\n       ") + "[GCODE]",
        description=textwrap.fill(help_text(
            "KliPipe opens the Klipper G-code console through Moonraker.",
            "KliPipe / Moonraker",
        ), width),
        formatter_class=formatter,
        epilog=help_text(examples, keys),
        narrow_help_width=narrow_help_width,
    )
    # Python 3.14+ adds argparse coloring. Use plain help across Python versions.
    command.color = False
    command.add_argument("--version", action="version", version=f"%(prog)s {version('klipipe')}",
                         help="show version and exit")
    command.add_argument("gcode", nargs="*", metavar="GCODE",
                         help=help_text("one quoted script, or read a script from stdin", "script or stdin"))

    session_options = command.add_argument_group("Session")
    modes = session_options.add_mutually_exclusive_group()
    modes.add_argument("--interactive", action="store_true",
                       help=help_text("send one command per input line", "send input lines"))
    modes.add_argument("--follow", action="store_true",
                       help=help_text("stream live console broadcasts", "watch broadcasts"))
    modes.add_argument("--observe", action="store_true",
                       help=help_text("observe command history and live responses (best effort)", "observe history"))
    modes.add_argument("--snapshot", choices=(PRESET,), metavar="PRESET",
                       help=help_text("capture read-only state (preset: modes)", "capture modes"))
    modes.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"),
                       help=help_text("compare two snapshots offline", "compare snapshots"))
    duration = help_text("SECONDS", "SEC")
    session_options.add_argument("--timeout", type=positive_timeout, metavar=duration,
                                 help=help_text("RPC deadline (observation and snapshot: 5 seconds, G-code: none)", "RPC deadline"))

    connection = command.add_argument_group("Connection")
    connection.add_argument("--host", help=help_text("Moonraker hostname or IP (default: 127.0.0.1)",
                                                     "host (127.0.0.1)"))
    connection.add_argument("--port", type=int, help=help_text("Moonraker port (default: 7125)", "port (7125)"))
    connection.add_argument("--url", metavar="URL", help=help_text("full ws:// or wss:// endpoint", "ws:// or wss://"))
    connection.add_argument("--connect-timeout", type=positive_timeout, default=5.0, metavar=duration,
                            help=help_text("WebSocket open timeout (default: 5)", "open timeout (5s)"))
    connection.add_argument("--allow-insecure-auth", action="store_true", help=help_text(
        "allow credentials over cleartext to a non-loopback endpoint", "allow cleartext auth",
    ))

    output = command.add_argument_group("Output")
    output.add_argument("--json", action="store_true", help="emit JSON Lines events")
    output.add_argument("--show-text", action="store_true",
                        help=help_text("include potentially sensitive text with --observe", "show observed text"))
    output.add_argument("--raw-console", action="store_true", help=help_text(
        "allow upstream terminal controls in console text (trusted sources only)", "allow console controls",
    ))
    output.add_argument(_COMPACT_OPTION, action="store_true", help=argparse.SUPPRESS)
    return command


async def execute(client: Moonraker, output: Output, request_id: int, script: str,
                  timeout: float | None, *, one_shot: bool = False) -> int:
    try:
        result = await client.call(
            request_id, "printer.gcode.script", {"script": script}, timeout,
            stop_console_at_reply=one_shot,
        )
        if result != "ok":
            raise ClientError("unexpected G-code RPC result", may_have_sent=True)
    except RpcError as exc:
        unknown = exc.execution_unknown
        detail = output.rpc_diagnostic(exc, unknown=unknown)
        if unknown:
            return await output.finish(request_id, "unknown", 6, detail, exc.code)
        return await output.finish(
            request_id, "failed", 4 if exc.unauthorized else 5, detail, exc.code,
            rejected=exc.rejected_before_dispatch,
        )
    except ClientError as exc:
        if not exc.may_have_sent:
            raise
        output.diagnostic(f"execution outcome unknown: {exc}", warning=True)
        return await output.finish(request_id, "unknown", 6, str(exc))
    except asyncio.CancelledError:
        output.diagnostic(
            "interrupted with a request in flight (execution outcome unknown)",
            warning=True, new_line=output.interrupt_echo_line,
        )
        await output.finish(request_id, "unknown", 6, "interrupted")
        raise

    return await output.finish(request_id, "completed", 0)


def read_only_rpc_rejection(output: Output, operation: str, error: RpcError) -> ClientError:
    if error.unauthorized:
        return ClientError(f"{operation} authorization rejected", exit_code=4)
    # Mask a credential in full before clipping a match across the limit.
    detail = output.redact(str(error))
    if len(detail) > RPC_DIAGNOSTIC_MESSAGE_CHARS:
        detail = detail[:RPC_DIAGNOSTIC_MESSAGE_CHARS] + "..."
    # Use ASCII escapes to keep peer text on one safe diagnostic line.
    excerpt = json.dumps(detail, ensure_ascii=True)
    code = output.redact(str(error.code)) if -(2**31) <= error.code < 2**31 else "out-of-range"
    return ClientError(f"Moonraker {operation} RPC {code}: {excerpt}")


async def capture_snapshot(client: Moonraker, output: Output, timeout: float) -> int:
    try:
        result = await client.call(
            1, "printer.objects.query", {"objects": {"gcode_move": list(FIELDS)}}, timeout,
        )
    except RpcError as exc:
        raise read_only_rpc_rejection(output, "snapshot", exc) from None

    status = result.get("status") if isinstance(result, dict) else None
    if not isinstance(status, dict):
        raise ClientError("invalid snapshot query response")
    values = status.get("gcode_move", {})
    if not isinstance(values, dict):
        raise ClientError("invalid gcode_move status in snapshot query response")
    output.write(json.dumps(capture_modes(values), allow_nan=False))
    return 0


async def poll_history(client: Moonraker, observer: Observation, timeout: float) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time()
    for request_id in itertools.count(1):
        await asyncio.sleep(max(0.0, deadline - loop.time()))
        sent_at = loop.time()
        await client.call(
            request_id, "server.gcode_store", {"count": HISTORY_LIMIT}, timeout,
            on_result=observer.history,
        )
        # Start the next cadence from the real send attempt. A late wakeup or
        # slow reply doesn't leave past ticks to be sent in a burst.
        elapsed = loop.time() - sent_at
        ticks = math.floor(elapsed / POLL_INTERVAL) + 1
        deadline = sent_at + ticks * POLL_INTERVAL


async def observe(client: Moonraker, output: Output, observer: Observation, timeout: float) -> int:
    polling = asyncio.create_task(poll_history(client, observer, timeout))
    try:
        await asyncio.wait(
            (client.reader, polling, output.stdout.failed), return_when=asyncio.FIRST_COMPLETED,
        )
        if output.failure is not None:
            raise output.failure
        if client.reader.done():
            return client.reader.result()
        return polling.result()
    except RpcError as exc:
        observer.terminate()
        raise read_only_rpc_rejection(output, "observation", exc) from None
    except ClientError as exc:
        if exc is not output.failure:
            observer.terminate(transport_lost=isinstance(exc, TransportClosed))
        raise
    finally:
        polling.cancel()
        await asyncio.gather(polling, return_exceptions=True)


async def session(args, url: str, headers: dict[str, str], output: Output, script: str) -> int:
    ids = itertools.count(1)
    observer = None
    on_console = None if args.snapshot else output.console
    if args.observe:
        observer = Observation(output.write, output.secret, as_json=args.json, show_text=args.show_text)
        on_console = observer.response
    async with Moonraker(url, headers, args.connect_timeout, on_console, exact_reply_floats=args.observe) as client:
        if observer is not None:
            timeout = args.timeout if args.timeout is not None else OBSERVATION_TIMEOUT
            return await observe(client, output, observer, timeout)
        if args.snapshot:
            timeout = args.timeout if args.timeout is not None else SNAPSHOT_TIMEOUT
            return await capture_snapshot(client, output, timeout)
        if not (args.follow or args.interactive):
            return await execute(client, output, next(ids), script, args.timeout, one_shot=True)

        # Moonraker can accept an unauthenticated upgrade. Broadcasts are restricted
        # to authenticated clients, so check a protected, non-actuating endpoint.
        probe = await client.call(next(ids), "server.websocket.id", {}, PROBE_TIMEOUT)
        if output.failure is not None:
            raise output.failure
        if not isinstance(probe, dict) or type(probe.get("websocket_id")) is not int:
            raise ClientError("invalid reply to the WebSocket authorization check")
        if args.follow:
            if output.human_terminal:
                output.connected(url, following=True)
            await asyncio.wait((client.reader, output.stdout.failed), return_when=asyncio.FIRST_COMPLETED)
            if output.failure is not None:
                raise output.failure
            return client.reader.result()

        terminal = sys.stdin.isatty()
        show_prompt = terminal and output.human_terminal
        if show_prompt:
            output.connected(url, following=False)
        if output.controls is not None:
            return await edit_session(client, output, ids, args.timeout)
        return await interactive_commands(
            client, output, ids, args.timeout, InteractiveInput(), terminal, show_prompt,
        )


async def interactive_commands(client, output, ids, timeout, source, terminal, show_prompt):
    exit_code = 0
    while True:
        if show_prompt:
            output.prompt()
        line = None
        try:
            line = await source.line(client, output)
        finally:
            if show_prompt and line is None:
                output.stderr.write("\n")
        if line is None:
            return exit_code
        if line.strip():
            if isinstance(source, EditedInput):
                await source.completion.wait_for_discovery()
                if output.failure is not None:
                    raise output.failure
            code = await execute(client, output, next(ids), line, timeout)
            if code == 5 and terminal and output.failure is None:
                exit_code = code
            elif code:
                return code


async def edit_session(client, output, ids, timeout):
    await output.stderr.drain(maximum=DIAGNOSTIC_DRAIN_TIMEOUT)
    screen = EditorTerminal(output.stdout, output.controls, sys.stderr,
                            forced_compact=output.mobile, color=output.color)
    source = EditedInput(screen, client, ids, output.secret)
    loop = asyncio.get_running_loop()
    target = None
    restore_paste = False
    try:
        with character_input(source.fd) as mode:
            running = loop.create_task(
                interactive_commands(client, output, ids, timeout, source, True, False),
            )
            suspension = None
            job_error = None

            def activate():
                mode.enable()
                screen.resume()
                output.stdout.pause_terminal(False)
                source.input_allowed.set()

            def fail_job_control(error):
                nonlocal job_error
                job_error = error
                running.cancel()

            async def suspend():
                try:
                    source.input_allowed.clear()
                    off = screen.suspend() if mode.foreground() else None
                    mode.restore()
                    if off is not None:
                        await output.stdout.drain(
                            off, idle=INTERRUPT_DRAIN_TIMEOUT, maximum=INTERRUPT_DRAIN_TIMEOUT,
                            fail_on_timeout=False,
                        )
                    output.stdout.pause_terminal(True)
                    # Stop only this process. SIGSTOP also works for a foreground
                    # session whose process group would ignore default SIGTSTP.
                    os.kill(os.getpid(), signal.SIGSTOP)
                    while not mode.foreground():
                        await asyncio.sleep(0.1)
                    activate()
                except OSError as error:
                    fail_job_control(error)

            def stop_request():
                nonlocal suspension
                if suspension is None or suspension.done():
                    suspension = loop.create_task(suspend())

            def continued():
                if (suspension is None or suspension.done()) and mode.foreground():
                    try:
                        activate()
                    except OSError as error:
                        fail_job_control(error)

            loop.add_signal_handler(signal.SIGWINCH, screen.resize)
            loop.add_signal_handler(signal.SIGTSTP, stop_request)
            loop.add_signal_handler(signal.SIGCONT, continued)
            output.editor_terminal = screen
            output.stdout.write_terminal(PASTE_ON)
            try:
                return await running
            except asyncio.CancelledError:
                if job_error is not None:
                    raise job_error from None
                raise
            finally:
                for signum in (signal.SIGWINCH, signal.SIGTSTP, signal.SIGCONT):
                    loop.remove_signal_handler(signum)
                if suspension is not None:
                    suspension.cancel()
                    await asyncio.gather(suspension, return_exceptions=True)
                output.editor_terminal = None
                if mode.foreground():
                    restore_paste = True
                    output.stdout.pause_terminal(False)
                    target = output.stdout.write_terminal(PASTE_OFF, final=True)
    finally:
        await source.completion.close()
        # Restore tty input before attempting any potentially blocked write.
        # Terminal cleanup must follow the admitted console prefix. A separate
        # stderr write to the same tty could land inside one of its records.
        if target is not None:
            await output.stdout.drain(
                target, idle=INTERRUPT_DRAIN_TIMEOUT, maximum=INTERRUPT_DRAIN_TIMEOUT,
                fail_on_timeout=False,
            )
        elif restore_paste and output.stdout.finished.done():
            output.stderr.write(PASTE_OFF)


async def run(args, url: str, headers: dict[str, str], secret: str, script: str,
              warn_cleartext: bool) -> int:
    use_editor = args.interactive and not (args.json or args.raw_console)
    controls = terminal_controls(sys.stdin, sys.stdout, sys.stderr) if use_editor else None
    output = Output(args.json, secret, mobile=args.mobile, raw_console=args.raw_console, controls=controls)
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    interrupted = None

    def terminate(signum):
        nonlocal interrupted
        if interrupted is None:
            interrupted = signum
            output.interrupt_echo_line = (
                signum == signal.SIGINT and output.human_terminal and output.editor_terminal is None
            )
            task.cancel()

    handled_signals = (signal.SIGINT, signal.SIGTERM)
    if output.controls is not None:
        handled_signals += (signal.SIGHUP, signal.SIGQUIT)
    for signum in handled_signals:
        loop.add_signal_handler(signum, terminate, signum)
    try:
        if warn_cleartext:
            output.diagnostic(
                "warning: sending Moonraker credentials over an unencrypted connection", warning=True,
            )
            await output.stderr.drain(maximum=DIAGNOSTIC_DRAIN_TIMEOUT)
        try:
            status = await session(args, url, headers, output, script)
        except RpcError as exc:
            output.rpc_diagnostic(exc)
            status = 4 if exc.unauthorized else 3
        except ClientError as exc:
            if exc is not output.failure:
                output.diagnostic(str(exc))
            status = exc.exit_code
        except OSError:
            output.diagnostic("local input or output failed")
            status = 1
        diagnostic_budget = INTERRUPT_DRAIN_TIMEOUT if status == 6 else DIAGNOSTIC_DRAIN_TIMEOUT
        await output.stdout.drain()
        output.report_failure()
        await output.stderr.drain(maximum=diagnostic_budget)
        return status or (1 if output.failure is not None else 0)
    except asyncio.CancelledError:
        if interrupted is None:
            raise
        await output.stderr.drain(maximum=INTERRUPT_DRAIN_TIMEOUT)
        return 128 + interrupted
    finally:
        await output.close()
        for signum in handled_signals:
            loop.remove_signal_handler(signum)


def compare_files(paths: list[str]) -> int:
    snapshots = []
    for side, path in zip(("before", "after"), paths):
        try:
            snapshots.append(read_snapshot(path))
        except ValueError as exc:
            if sys.stderr is not None:
                print(f"klip: {side} snapshot: {exc}", file=sys.stderr, flush=True)
            return 2
        except OSError as exc:
            detail = exc.strerror or "local file error"
            raise InputError(f"could not read {side} snapshot ({detail})") from None

    report, code = compare(*snapshots)
    # The small, ASCII report does not need a network client or an event loop.
    data = report.encode("ascii")
    if sys.stdout is None or os.write(sys.stdout.fileno(), data) != len(data):
        raise InputError("could not write the complete comparison")
    return code


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] in ("-pg", "--pg"):
        from .workbench.launcher import main as launch_workbench

        return launch_workbench(argv[1:], prog="klip -pg")
    command = parser(argv)
    args = command.parse_args(argv)
    if args.show_text and not args.observe:
        command.error("--show-text requires --observe")
    if args.raw_console and (args.json or args.observe or args.snapshot or args.compare):
        command.error("--raw-console requires console text output")
    if args.observe and args.gcode:
        command.error("G-code arguments cannot be combined with --observe")
    if args.gcode and (args.follow or args.interactive):
        command.error("G-code arguments cannot be combined with --follow or --interactive")
    if args.snapshot or args.compare:
        if args.gcode:
            command.error("G-code arguments cannot be combined with --snapshot or --compare")
        if args.json:
            command.error("--json cannot be combined with --snapshot or --compare")
    if len(args.gcode) > 1:
        command.error("quote one complete G-code script or supply it on stdin")
    try:
        if args.compare:
            return compare_files(args.compare)

        try:
            url = endpoint(args.host, args.port, args.url)
            headers, secret = auth_headers()
        except ValueError as exc:
            command.error(str(exc))

        warn_cleartext = bool(secret) and is_cleartext_remote(url)
        if warn_cleartext and not args.allow_insecure_auth:
            command.error("use wss:// for credentials, or explicitly pass --allow-insecure-auth")
        if args.snapshot or args.observe:
            return asyncio.run(run(args, url, headers, secret, "", warn_cleartext))

        script = args.gcode[0] if args.gcode else ""
        use_stdin = args.interactive or not (args.gcode or args.follow)
        if use_stdin:
            if sys.stdin is None:
                raise InputError("stdin is closed")
            os.fstat(sys.stdin.fileno())
        if not (args.follow or args.interactive):
            try:
                if use_stdin and not sys.stdin.isatty():
                    script = sys.stdin.buffer.read().decode("utf-8")
                    script = script.replace("\r\n", "\n").replace("\r", "\n")
                else:
                    script.encode("utf-8")
            except UnicodeError:
                raise InputError("G-code input is not valid UTF-8") from None
            if not script.strip():
                command.error("supply G-code as arguments or stdin, or select --interactive or --follow")
        return asyncio.run(run(args, url, headers, secret, script, warn_cleartext))
    except KeyboardInterrupt:
        return 130
    except (InputError, OSError) as exc:
        if sys.stderr is not None:
            message = str(exc) if isinstance(exc, InputError) else "local input or output failed"
            try:
                print(f"klip: {message}", file=sys.stderr, flush=True)
            except OSError:
                pass
        return 1
