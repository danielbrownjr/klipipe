"""Exercise the installed interactive editor with the isolated software MCU."""

import asyncio
import errno
import fcntl
import json
import os
import pty
import struct
import sys
import termios
from contextlib import asynccontextmanager

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

import upstream_probe as fixture


SEED = "RESPOND MSG=editor-seed"
DRAFT = "RESPOND MSG=editor-draft"
RECALL = "RESPOND MSG=editor-recall"
EXTERNAL = "RESPOND MSG=editor-external"
SCRIPTS = (SEED, DRAFT, RECALL)
PROMPT = b"klip> "
TRANSCRIPT_LIMIT = 64 * 1024
TTY_EXEC = (
    "import fcntl, os, sys, termios; "
    "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
    "os.execv(sys.argv[1], sys.argv[1:])"
)


class Relay:
    """Record explicit edits sent to real Moonraker without attributing broadcasts."""

    def __init__(self):
        self.methods = []
        self.scripts = []
        self.ids = []
        self.completed = []
        self.changed = asyncio.Event()
        self.errors = []

    async def toward_server(self, client, upstream):
        async for raw in client:
            request = json.loads(raw)
            method = request["method"]
            self.methods.append(method)
            if method == "printer.gcode.script":
                script = request["params"]["script"]
                assert len(self.scripts) < len(SCRIPTS) and script == SCRIPTS[len(self.scripts)], script
                self.scripts.append(script)
                self.ids.append(request["id"])
            else:
                assert self.methods == ["server.websocket.id"], request
            await upstream.send(raw)

    async def toward_terminal(self, upstream, client):
        async for raw in upstream:
            response = json.loads(raw)
            if response.get("id") in self.ids:
                assert response.get("result") == "ok", response
                self.completed.append(response["id"])
                self.changed.set()
            await client.send(raw)

    async def handle(self, client):
        try:
            async with connect(fixture.WS, proxy=None, compression=None) as upstream:
                async with asyncio.TaskGroup() as group:
                    tasks = (
                        group.create_task(self.toward_server(client, upstream)),
                        group.create_task(self.toward_terminal(upstream, client)),
                    )
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in tasks:
                        task.cancel()
        except* ConnectionClosed:
            pass
        except* Exception as error:
            self.errors.append(error)
            self.changed.set()

    async def wait_completed(self, count):
        async with asyncio.timeout(5):
            while len(self.completed) < count and not self.errors:
                self.changed.clear()
                await self.changed.wait()
        assert not self.errors, self.errors
        assert self.completed == self.ids[:count], self.completed


class Terminal:
    def __init__(self, master):
        self.master = master
        self.data = bytearray()
        self.changed = asyncio.Event()
        self.failure = None
        self.loop = asyncio.get_running_loop()
        self.loop.add_reader(master, self.read)

    def read(self):
        try:
            chunk = os.read(self.master, 4096)
        except BlockingIOError:
            return
        except OSError as error:
            self.failure = EOFError("editor PTY closed") if error.errno == errno.EIO else error
        else:
            if not chunk:
                self.failure = EOFError("editor PTY closed")
            elif len(self.data) + len(chunk) > TRANSCRIPT_LIMIT:
                self.failure = AssertionError("editor probe transcript budget exceeded")
            else:
                self.data.extend(chunk)
        if self.failure is not None:
            self.close()
        self.changed.set()

    def close(self):
        self.loop.remove_reader(self.master)

    def send(self, keys):
        assert os.write(self.master, keys) == len(keys)

    async def find(self, label, start=0):
        try:
            async with asyncio.timeout(5):
                while True:
                    index = self.data.find(label, start)
                    if index >= 0:
                        return index + len(label)
                    if self.failure:
                        raise self.failure
                    self.changed.clear()
                    await self.changed.wait()
        except (TimeoutError, EOFError) as exc:
            raise AssertionError((label, bytes(self.data[-2000:]))) from exc


@asynccontextmanager
async def editor(url):
    master, slave = pty.openpty()
    terminal = None
    process = None
    try:
        os.set_blocking(master, False)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 90, 0, 0))
        before = termios.tcgetattr(slave)
        terminal = Terminal(master)
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-c", TTY_EXEC, fixture.CLI, "--interactive", "--timeout", "8", "--url", url,
            stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
            env=os.environ | {"NO_COLOR": "1", "TERM": "xterm"},
        )
        yield terminal, process
        assert termios.tcgetattr(slave) == before, "interactive editor left terminal settings changed"
    finally:
        try:
            if process is not None:
                await fixture.stop(process)
        finally:
            if terminal is not None:
                terminal.close()
            os.close(slave)
            os.close(master)


async def external_broadcast():
    async with connect(fixture.WS, proxy=None, compression=None) as peer:
        await peer.send(json.dumps({
            "jsonrpc": "2.0", "id": 17, "method": "printer.gcode.script", "params": {"script": EXTERNAL},
        }))
        response = await fixture.receive_until(peer, lambda frame: frame.get("id") == 17)
        assert response.get("result") == "ok", response


async def submit(terminal, relay, number, marker):
    start = len(terminal.data)
    terminal.send(b"\r")
    await relay.wait_completed(number)
    finished = await terminal.find(marker, start)
    await terminal.find(PROMPT, finished)


async def main():
    relay = Relay()
    async with fixture.stack("interactive-editor"):
        async with serve(relay.handle, "127.0.0.1", 0, compression=None) as server:
            port = server.sockets[0].getsockname()[1]
            async with editor(f"ws://127.0.0.1:{port}/websocket") as (terminal, process):
                await terminal.find(PROMPT)
                terminal.send(SEED.encode())
                await terminal.find(SEED.encode())
                await submit(terminal, relay, 1, b"echo: editor-seed")

                unfinished = "RESPOND MSG=editor-drafX".encode()
                start = len(terminal.data)
                terminal.send(unfinished)
                await terminal.find(unfinished, start)
                await external_broadcast()
                marker = await terminal.find(b"echo: editor-external", start)
                await terminal.find(unfinished, marker)
                assert relay.scripts == [SEED], relay.scripts

                start = len(terminal.data)
                terminal.send(b"\x1b[A")
                await terminal.find(SEED.encode(), start)
                start = len(terminal.data)
                terminal.send(b"\x1b[B")
                await terminal.find(unfinished, start)
                start = len(terminal.data)
                terminal.send(b"\x7ft")
                await terminal.find(DRAFT.encode(), start)
                assert relay.scripts == [SEED], relay.scripts
                await submit(terminal, relay, 2, b"echo: editor-draft")

                start = len(terminal.data)
                terminal.send(b"\x1b[A")
                await terminal.find(DRAFT.encode(), start)
                start = len(terminal.data)
                terminal.send(b"\x7f" * len("draft") + b"recall")
                await terminal.find(RECALL.encode(), start)
                assert relay.scripts == [SEED, DRAFT], relay.scripts
                await submit(terminal, relay, 3, b"echo: editor-recall")

                terminal.send(b"\x04")
                assert await asyncio.wait_for(process.wait(), 5) == 0, bytes(terminal.data[-800:])
    assert not relay.errors and relay.methods == ["server.websocket.id"] + ["printer.gcode.script"] * 3
    assert relay.scripts == list(SCRIPTS) and relay.completed == relay.ids and len(set(relay.ids)) == 3
    print("PASS: one attached PTY, external broadcast and exact draft redraw")
    print("PASS: history navigation, draft restoration and edited recall")
    print("PASS: one probe, three distinct explicit scripts and replies, no implicit submissions")
    print("PASS: Ctrl-D exits 0 and restores the terminal settings")


if __name__ == "__main__":
    fixture.require_isolation(sys.argv[1:])
    fixture.build_mcu()
    asyncio.run(main())
