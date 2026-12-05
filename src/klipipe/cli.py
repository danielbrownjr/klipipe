import argparse
import asyncio
import itertools
import json
import os
import signal
import sys
from importlib.metadata import version

from .client import Moonraker
from .config import auth_headers, endpoint, is_cleartext_remote, positive_timeout
from .errors import ClientError, OutputError, RpcError

PROBE_TIMEOUT = 5.0


class Output:
    def __init__(self, as_json: bool, secret: str):
        self.as_json = as_json
        self.secret = secret
        self.broken_pipe = False
        self.failure: OutputError | None = None
        self.reported_redaction = False

    def redact(self, text: str) -> str:
        return text.replace(self.secret, "[redacted]") if self.secret else text

    def diagnostic(self, text: str) -> None:
        if sys.stderr is not None:
            try:
                print(f"klip: {text}", file=sys.stderr, flush=True)
            except OSError:
                pass

    def write(self, text: str) -> None:
        if self.failure is not None:
            return
        if sys.stdout is None:
            self.failure = OutputError("stdout is unavailable")
        else:
            try:
                sys.stdout.write(text if text.endswith("\n") else text + "\n")
                sys.stdout.flush()
                return
            except BrokenPipeError:
                self.broken_pipe = True
                self.failure = OutputError("stdout closed")
            except (OSError, UnicodeError):
                self.failure = OutputError("could not write stdout")
        raise self.failure

    def console(self, text: str) -> None:
        masked = self.redact(text)
        if self.as_json:
            event = {"type": "console", "scope": "broadcast", "text": masked}
            if masked != text:
                event["redacted"] = True
            self.write(json.dumps(event))
        else:
            if masked != text and not self.reported_redaction:
                self.diagnostic("console text matched the configured credential and was redacted")
                self.reported_redaction = True
            self.write(masked)

    def finish(self, request_id: int, outcome: str, code: int, message: str | None = None,
               rpc_code: int | None = None) -> int:
        if self.as_json and self.failure is None:
            event = {"type": "result", "request_id": request_id, "outcome": outcome}
            if message is not None:
                event["message"] = message
            if rpc_code is not None:
                event["rpc_code"] = rpc_code
            try:
                self.write(json.dumps(event))
            except OutputError:
                pass
        if self.failure is not None:
            if outcome == "completed":
                self.diagnostic(f"execution completed, but {self.failure}")
                return self.failure.exit_code
            self.diagnostic(str(self.failure))
        return code


class InteractiveInput:
    """Read Unix stdin while the socket remains active, with no blocked input thread."""

    def __init__(self):
        self.fd = sys.stdin.fileno()
        self.encoding = sys.stdin.encoding or "utf-8"
        self.buffer = b""
        self.eof = False

    async def _read(self, client: Moonraker) -> bytes:
        loop = asyncio.get_running_loop()
        ready = loop.create_future()

        def stdin_ready():
            loop.remove_reader(self.fd)
            ready.set_result(None)

        try:
            loop.add_reader(self.fd, stdin_ready)
        except PermissionError:
            # Selectors such as epoll don't accept regular files.
            return os.read(self.fd, 4096)
        try:
            await asyncio.wait((ready, client.reader), return_when=asyncio.FIRST_COMPLETED)
            if client.reader.done():
                client.reader.result()
            return os.read(self.fd, 4096)
        finally:
            loop.remove_reader(self.fd)

    async def line(self, client: Moonraker) -> str | None:
        while b"\n" not in self.buffer and not self.eof:
            chunk = await self._read(client)
            self.buffer += chunk
            self.eof = not chunk
        if not self.buffer:
            return None
        line, _, self.buffer = self.buffer.partition(b"\n")
        return line.decode(self.encoding).removesuffix("\r")


def parser() -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(prog="klip", description="Use the Moonraker G-code console.")
    command.add_argument("--version", action="version", version=f"%(prog)s {version('klipipe')}")
    command.add_argument("--host", help="Moonraker hostname or IP (default: 127.0.0.1)")
    command.add_argument("--port", type=int, help="Moonraker port (default: 7125)")
    command.add_argument("--url", help="full ws:// or wss:// endpoint")
    command.add_argument("--connect-timeout", type=positive_timeout, default=5.0,
                         metavar="SECONDS", help="WebSocket open timeout (default: 5)")
    command.add_argument("--timeout", type=positive_timeout, metavar="SECONDS",
                         help="G-code RPC deadline (default: no deadline)")
    command.add_argument("--allow-insecure-auth", action="store_true",
                         help="allow credentials over cleartext to a non-loopback endpoint")
    command.add_argument("--json", action="store_true", help="emit JSON Lines events")
    modes = command.add_mutually_exclusive_group()
    modes.add_argument("--follow", action="store_true", help="stream live console broadcasts")
    modes.add_argument("--interactive", action="store_true", help="send a command per input line")
    command.add_argument("gcode", nargs="*", metavar="GCODE",
                         help="one quoted G-code script (default: read stdin)")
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
        detail = output.redact(str(exc))
        message = f"Moonraker RPC {exc.code}: {detail}"
        if exc.execution_unknown:
            output.diagnostic(f"execution outcome unknown: {message}")
            return output.finish(request_id, "unknown", 6, message, exc.code)
        output.diagnostic(message)
        return output.finish(request_id, "failed", 4 if exc.unauthorized else 5, detail, exc.code)
    except ClientError as exc:
        if not exc.may_have_sent:
            raise
        output.diagnostic(f"execution outcome unknown: {exc}")
        return output.finish(request_id, "unknown", 6, str(exc))
    except asyncio.CancelledError:
        output.diagnostic("interrupted with a request in flight (execution outcome unknown)")
        output.finish(request_id, "unknown", 6, "interrupted")
        raise

    return output.finish(request_id, "completed", 0)


async def session(args, url: str, headers: dict[str, str], output: Output, script: str) -> int:
    ids = itertools.count(1)
    async with Moonraker(url, headers, args.connect_timeout, output.console) as client:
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
            await client.reader
            return 0

        source = InteractiveInput()
        terminal = sys.stdin.isatty()
        exit_code = 0
        while True:
            if terminal:
                print("klip> ", end="", file=sys.stderr, flush=True)
            line = await source.line(client)
            if line is None:
                return exit_code
            if line.strip():
                code = await execute(client, output, next(ids), line, args.timeout)
                if code == 5 and terminal and output.failure is None:
                    exit_code = code
                elif code:
                    return code


async def run(args, url: str, headers: dict[str, str], output: Output, script: str) -> int:
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    interrupted = None

    def terminate(signum):
        nonlocal interrupted
        if interrupted is None:
            interrupted = signum
            task.cancel()

    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, terminate, signum)
    try:
        return await session(args, url, headers, output, script)
    except asyncio.CancelledError:
        if interrupted is None:
            raise
        return 128 + interrupted
    finally:
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(signum)


def main() -> int:
    command = parser()
    args = command.parse_args()
    if args.gcode and (args.follow or args.interactive):
        command.error("G-code arguments cannot be combined with --follow or --interactive")
    if len(args.gcode) > 1:
        command.error("quote one complete G-code script or supply it on stdin")
    try:
        url = endpoint(args.host, args.port, args.url)
        headers, secret = auth_headers()
    except ValueError as exc:
        command.error(str(exc))

    output = Output(args.json, secret)
    if secret and is_cleartext_remote(url):
        if not args.allow_insecure_auth:
            command.error("use wss:// for credentials, or explicitly pass --allow-insecure-auth")
        output.diagnostic("warning: sending Moonraker credentials over an unencrypted connection")
    try:
        if sys.stdout is not None:
            sys.stdout.reconfigure(errors="backslashreplace")
        script = args.gcode[0] if args.gcode else ""
        if not (args.follow or args.interactive):
            if not args.gcode and not sys.stdin.isatty():
                script = sys.stdin.read()
            if not script.strip():
                command.error("supply G-code as arguments or stdin, or select --interactive or --follow")
        return asyncio.run(run(args, url, headers, output, script))
    except KeyboardInterrupt:
        return 130
    except RpcError as exc:
        output.diagnostic(f"Moonraker RPC {exc.code}: {output.redact(str(exc))}")
        return 4 if exc.unauthorized else 3
    except ClientError as exc:
        output.diagnostic(str(exc))
        return exc.exit_code
    except (OSError, UnicodeError):
        output.diagnostic("local input or output failed")
        return 1
    finally:
        if output.broken_pipe:
            # Avoid a second flush failure at interpreter shutdown.
            with open(os.devnull, "w") as devnull:
                os.dup2(devnull.fileno(), sys.stdout.fileno())
