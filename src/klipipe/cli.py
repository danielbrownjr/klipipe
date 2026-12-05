import argparse
import asyncio
import itertools
import json
import os
import signal
import sys
from importlib.metadata import version

from .client import Moonraker
from .config import auth_headers, endpoint, positive_timeout
from .errors import ClientError, RpcError


class Output:
    def __init__(self, as_json: bool, secret: str):
        self.as_json = as_json
        self.secret = secret
        self.broken_pipe = False

    def redact(self, text: str) -> str:
        return text.replace(self.secret, "[redacted]") if self.secret else text

    def diagnostic(self, text: str) -> None:
        print(f"klip: {self.redact(text)}", file=sys.stderr, flush=True)

    def write(self, text: str) -> None:
        if sys.stdout is None:
            raise ClientError("stdout is unavailable", exit_code=1)
        try:
            sys.stdout.write(text if text.endswith("\n") else text + "\n")
            sys.stdout.flush()
        except BrokenPipeError:
            self.broken_pipe = True
            raise ClientError("stdout closed", exit_code=1) from None
        except (OSError, UnicodeError):
            raise ClientError("could not write console output", exit_code=1) from None

    def console(self, text: str) -> None:
        text = self.redact(text)
        if self.as_json:
            self.write(json.dumps({"type": "console", "scope": "broadcast", "text": text}))
        else:
            self.write(text)

    def result(self, request_id: int, outcome: str, message: str | None = None,
               rpc_code: int | None = None) -> None:
        if self.as_json and not self.broken_pipe:
            event = {"type": "result", "request_id": request_id, "outcome": outcome}
            if message is not None:
                event["message"] = self.redact(message)
            if rpc_code is not None:
                event["rpc_code"] = rpc_code
            self.write(json.dumps(event))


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
    command.add_argument("--timeout", type=positive_timeout, default=30.0,
                         metavar="SECONDS", help="per-RPC timeout (default: 30)")
    command.add_argument("--json", action="store_true", help="emit JSON Lines events")
    modes = command.add_mutually_exclusive_group()
    modes.add_argument("--follow", action="store_true", help="stream live console broadcasts")
    modes.add_argument("--interactive", action="store_true", help="send a command per input line")
    command.add_argument("gcode", nargs="*", metavar="GCODE",
                         help="G-code arguments to join with spaces (default: read stdin)")
    return command


async def execute(client: Moonraker, output: Output, request_id: int, script: str,
                  timeout: float, *, one_shot: bool = False) -> int:
    try:
        result = await client.call(
            request_id, "printer.gcode.script", {"script": script}, timeout,
            stop_console_at_reply=one_shot,
        )
        if result != "ok":
            raise ClientError("unexpected G-code RPC result", may_have_sent=True)
    except RpcError as exc:
        message = f"Moonraker RPC {exc.code}: {exc}"
        if exc.execution_unknown:
            output.diagnostic(f"execution outcome unknown: {message}")
            output.result(request_id, "unknown", message, exc.code)
            return 6
        output.diagnostic(message)
        output.result(request_id, "failed", str(exc), exc.code)
        return 4 if exc.unauthorized else 5
    except ClientError as exc:
        if not exc.may_have_sent:
            raise
        output.diagnostic(f"execution outcome unknown: {exc}")
        output.result(request_id, "unknown", str(exc))
        return 1 if exc.exit_code == 1 else 6
    except asyncio.CancelledError:
        output.diagnostic("interrupted with a request in flight (execution outcome unknown)")
        try:
            output.result(request_id, "unknown", "interrupted")
        except ClientError:
            pass
        raise

    output.result(request_id, "completed")
    return 0


async def session(args, url: str, headers: dict[str, str], output: Output, script: str) -> int:
    ids = itertools.count(1)
    async with Moonraker(url, headers, args.connect_timeout, output.console) as client:
        if not (args.follow or args.interactive):
            return await execute(client, output, next(ids), script, args.timeout, one_shot=True)

        # Moonraker can accept an unauthenticated upgrade. Broadcasts are restricted
        # to authenticated clients, so check a protected, non-actuating endpoint.
        probe = await client.call(next(ids), "server.websocket.id", {}, args.timeout)
        if not isinstance(probe, dict) or type(probe.get("websocket_id")) is not int:
            raise ClientError("invalid reply to the WebSocket authorization check")
        if args.follow:
            await client.reader
            return 0

        source = InteractiveInput()
        exit_code = 0
        while True:
            if sys.stdin.isatty():
                print("klip> ", end="", file=sys.stderr, flush=True)
            line = await source.line(client)
            if line is None:
                return exit_code
            if line.strip():
                code = await execute(client, output, next(ids), line, args.timeout)
                if code == 5:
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
    try:
        url = endpoint(args.host, args.port, args.url)
        headers, secret = auth_headers()
    except ValueError as exc:
        command.error(str(exc))

    output = Output(args.json, secret)
    try:
        script = " ".join(args.gcode)
        if not (args.follow or args.interactive):
            if not args.gcode and not sys.stdin.isatty():
                script = sys.stdin.read()
            if not script.strip():
                command.error("supply G-code as arguments or stdin, or select --interactive or --follow")
        return asyncio.run(run(args, url, headers, output, script))
    except KeyboardInterrupt:
        return 130
    except RpcError as exc:
        output.diagnostic(f"Moonraker RPC {exc.code}: {exc}")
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
