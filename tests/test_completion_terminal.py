import asyncio
import json
import os
import re
import sys
import termios
import unittest
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from websockets.exceptions import ConnectionClosed

from .mock_moonraker import moonraker, notify, receive, respond
from .test_interactive_editor import LEFT, Transcript
from .test_terminal import MOBILE_PROMPT, PROMPT, WAIT, resize_terminal, terminal, terminal_result


QUERY = "printer.objects.query"
PROJECTION = {"objects": {"gcode": ["commands"]}}
SCRIPT = "printer.gcode.script"
PROBE = "server.websocket.id"
PASTE_ON, PASTE_OFF = b"\x1b[?2004h", b"\x1b[?2004l"
CURSOR_UP = re.compile(rb"(?:\x1b\[[0-9;]*[AF]|\x1bM)")


class CompletionPeer:
    """An ephemeral loopback-only peer. Tests explicitly release catalog replies."""

    def __init__(self):
        self.arrivals = asyncio.Queue()
        self.requests = []

    async def handle(self, socket):
        self.socket = socket
        try:
            probe = await receive(socket)
            self.requests.append(probe)
            await respond(socket, probe, {"websocket_id": 7})
            async for frame in socket:
                request = json.loads(frame)
                self.requests.append(request)
                self.arrivals.put_nowait((request, asyncio.get_running_loop().time()))
                if request["method"] == SCRIPT:
                    await notify(socket, "// synthetic script acknowledged")
                    await respond(socket, request)
        except ConnectionClosed:
            pass

    async def catalog(self, request, names):
        await respond(self.socket, request, {
            "eventtime": 1,
            "status": {"gcode": {"commands": dict.fromkeys(names, "ignored description")}},
        })

    @property
    def methods(self):
        return [request["method"] for request in self.requests]


class CompletionTerminalTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def session(self, peer, *, width=80, term="xterm-256color", editing=True, flags=(),
                      stdout="tty"):
        state = {}
        async with moonraker(peer.handle) as url:
            async with terminal("--url", url, "--interactive", *flags, width=width, stdout=stdout,
                                env={"NO_COLOR": "1", "TERM": term}, echo=True,
                                inspect_state=state, supervise=True, onlcr=False) as (child, master):
                with Transcript(master) as transcript:
                    if editing or "--json" not in flags:
                        await transcript.wait(MOBILE_PROMPT if width <= 40 else PROMPT)
                    active = termios.tcgetattr(state["fd"])[3]
                    self.assertEqual(bool(active & termios.ICANON), not editing)
                    self.assertEqual(bool(active & termios.ECHO), not editing)
                    yield child, transcript, state

    async def expect_request(self, peer, method, params):
        request, arrived = await asyncio.wait_for(peer.arrivals.get(), WAIT)
        self.assertEqual((request["method"], request["params"]), (method, params))
        self.assertEqual(len({row["id"] for row in peer.requests}), len(peer.requests))
        return request, arrived

    async def finish(self, child, transcript, state, peer, name, *, code=0, editing=True, timing=None,
                     widths=()):
        out, err, rendered = await transcript.finish(child)
        self.assertEqual(child.returncode, code, rendered[-400:])
        exit_code, restored = await terminal_result(state)
        self.assertEqual(exit_code, code)
        self.assertEqual(restored, state["initial_modes"], state["raw_modes_after_exit"])
        self.assertEqual(PASTE_ON in rendered, editing)
        self.assertEqual(rendered.count(PASTE_OFF), int(editing))
        evidence = os.environ.get("KLIPIPE_COMPLETION_PTY_EVIDENCE")
        if evidence:
            directory = Path(evidence)
            directory.mkdir(parents=True, exist_ok=True)
            (directory / (name + ".pty")).write_bytes(transcript.data)
            (directory / (name + ".json")).write_text(json.dumps({
                "widths": widths,
                "restored": restored == state["initial_modes"],
                "exit_code": exit_code,
                "requests": peer.requests,
                "timing": timing,
            }, indent=2) + "\n", encoding="utf-8")
        return out, err

    async def test_bounded_committed_suggestions_across_terminal_widths(self):
        names = [f"FO{index:02d}" for index in range(10)]
        shown = [name.encode() + b"\n" for name in names[:8]]
        for width, resized in ((12, 24), (24, 80), (80, 12)):
            with self.subTest(width=width):
                prompt = MOBILE_PROMPT if width <= 40 else PROMPT
                final_prompt = MOBILE_PROMPT if resized <= 40 else PROMPT
                peer = CompletionPeer()
                async with self.session(peer, width=width) as (child, tty, state):
                    self.assertEqual(peer.methods, [PROBE])
                    tty.send(b"FO\t")
                    query, _ = await self.expect_request(peer, QUERY, PROJECTION)
                    start = tty.mark()
                    await notify(peer.socket, "// before candidates")
                    await tty.wait(b"// before candidates\n", prompt + b"FO", after=start)
                    await peer.catalog(query, reversed(names))
                    rendered = await tty.wait(*shown, PASTE_ON, prompt + b"FO", after=start)
                    self.assertFalse(CURSOR_UP.search(rendered))
                    self.assertEqual(re.findall(rb"FO[0-9]{2}\n", rendered), shown)
                    self.assertNotIn(b"Ctrl-F inserts", rendered)
                    self.assertNotIn(b"ignored description", rendered)
                    end_of_list = rendered.index(shown[-1]) + len(shown[-1])
                    self.assertFalse(re.search(rb"FO[0-9]{2}", rendered[end_of_list:]))
                    self.assertEqual(peer.methods, [PROBE, QUERY])
                    tty.send(LEFT)
                    resize_terminal(tty.master, resized)
                    base = tty.mark()
                    await notify(peer.socket, "// after resize")
                    await tty.wait(b"// after resize\n", final_prompt + b"FO", after=base)
                    tty.send(b"X\r")
                    await self.expect_request(peer, SCRIPT, {"script": "FXO"})
                    await tty.wait(b"// synthetic script acknowledged", final_prompt, after=base)
                    tty.send(b"\x04")
                    await self.finish(child, tty, state, peer, f"width-{width}", widths=(width, resized))
                self.assertEqual(peer.methods, [PROBE, QUERY, SCRIPT])

    async def test_repeated_tabs_commit_one_bounded_list_at_12_columns(self):
        peer = CompletionPeer()
        names = [f"FO{index:02d}" for index in range(12)]
        shown = [name.encode() + b"\n" for name in names[:8]]
        async with self.session(peer, width=12) as (child, tty, state):
            start = tty.mark()
            tty.send(b"FO\t")
            query, _ = await self.expect_request(peer, QUERY, PROJECTION)
            await peer.catalog(query, reversed(names))
            await tty.wait(*shown, b"+4 more\n", MOBILE_PROMPT + b"FO", after=start)

            # The redraw proves all 50 additional Tabs were consumed before Enter.
            redraw = tty.mark()
            tty.send(b"\t" * 50 + LEFT + b"X")
            await tty.wait(MOBILE_PROMPT + b"FXO", after=redraw)
            self.assertEqual(peer.methods, [PROBE, QUERY])

            tty.send(b"\r")
            await self.expect_request(peer, SCRIPT, {"script": "FXO"})
            await tty.wait(b"// synthetic script acknowledged", MOBILE_PROMPT, after=redraw)
            tty.send(b"\x04")
            await self.finish(child, tty, state, peer, "repeated-tabs-12", widths=(12,))
            committed = bytes(tty.data[start:])
        self.assertEqual(re.findall(rb"FO[0-9]{2}\n", committed), shown)
        self.assertEqual(committed.count(b"+4 more\n"), 1)
        self.assertNotIn(b"Catalog limited", committed)
        self.assertNotIn(b"Ctrl-F inserts", committed)
        self.assertEqual(peer.methods, [PROBE, QUERY, SCRIPT])

    async def test_paste_escape_refresh_and_suffix_actions_never_submit(self):
        peer = CompletionPeer()
        async with self.session(peer) as (child, tty, state):
            start = tty.mark()
            tty.send(b"READ_\x1b[200~\t\x1b[201~")
            await tty.wait(b"paste ignored", PROMPT + b"READ_", after=start)
            start = tty.mark()
            tty.send(b"\x1bP\t")
            await tty.wait(b"unfinished terminal sequence discarded", PROMPT + b"READ_", after=start)
            self.assertEqual(peer.methods, [PROBE])

            tty.send(b"\t")
            query, _ = await self.expect_request(peer, QUERY, PROJECTION)
            start = tty.mark()
            await peer.catalog(query, ["READ_STATE"])
            await tty.wait(b"READ_STATE", b"Ctrl-F inserts", PROMPT + b"READ_", after=start)
            start = tty.mark()
            tty.send(b"\x06")
            await tty.wait(PROMPT + b"READ_STATE", after=start)
            self.assertEqual(peer.methods, [PROBE, QUERY])

            tty.send(b"\x15READ_\x12")
            refreshed, _ = await self.expect_request(peer, QUERY, PROJECTION)
            start = tty.mark()
            await peer.catalog(refreshed, ["READ_NEW"])
            await tty.wait(b"READ_NEW", b"Ctrl-F inserts", PROMPT + b"READ_", after=start)
            start = tty.mark()
            tty.send(b"\x06")
            await tty.wait(PROMPT + b"READ_NEW", after=start)
            self.assertEqual(peer.methods, [PROBE, QUERY, QUERY])
            tty.send(b"\r")
            await self.expect_request(peer, SCRIPT, {"script": "READ_NEW"})
            await tty.wait(b"// synthetic script acknowledged", PROMPT, after=start)
            tty.send(b"\x04")
            await self.finish(child, tty, state, peer, "actions", widths=(80,))
        self.assertEqual(peer.methods, [PROBE, QUERY, QUERY, SCRIPT])

    async def test_reader_congestion_preserves_console_bytes_and_draft(self):
        peer = CompletionPeer()
        # Large enough to fill a PTY with the master paused, within existing
        # message and queue budgets. ONLCR is disabled in this byte-integrity fixture.
        burst = b"// paused output " + b"x" * (192 * 1024)
        async with self.session(peer, width=24) as (child, tty, state):
            tty.send(b"FO\t")
            query, _ = await self.expect_request(peer, QUERY, PROJECTION)
            await tty.wait(MOBILE_PROMPT + b"FO")
            start = tty.mark()
            with tty.pause():
                await notify(peer.socket, burst.decode())
                await tty.readable_while_paused()
                await peer.catalog(query, ["FO_CANDIDATE", "FO_SECOND"])
                tty.send(b"\t" * 96)
                await notify(peer.socket, "// after paused output")
            captured = await tty.wait(burst + b"\n", b"// after paused output\n",
                                      MOBILE_PROMPT + b"FO", after=start)
            # A blocked console prefix is intact and repeated keys never interleave
            # with it. A later explicit action can show the catalog after draining.
            raw = bytes(tty.data[start:])
            self.assertEqual(raw.count(burst + b"\n"), 1)
            self.assertEqual(raw.count(b"// after paused output\n"), 1)
            self.assertLess(len(captured), len(burst) + 16 * 1024)
            self.assertLessEqual(captured.count(b"FO_CANDIDATE\n"), 1)
            self.assertEqual(peer.methods, [PROBE, QUERY])
            # Retry the same target. It must show exactly one batch whether or
            # not an earlier Tab was admitted as the writer drained.
            retry = tty.mark()
            tty.send(b"\t")
            await tty.wait(b"FO_CANDIDATE\n", b"FO_SECOND\n", MOBILE_PROMPT + b"FO", after=start)
            tty.send(LEFT + b"X\r")
            await self.expect_request(peer, SCRIPT, {"script": "FXO"})
            await tty.wait(b"// synthetic script acknowledged", MOBILE_PROMPT, after=retry)
            tty.send(b"\x04")
            await self.finish(child, tty, state, peer, "congestion", widths=(24,))
            self.assertEqual(bytes(tty.data[start:]).count(b"FO_CANDIDATE\n"), 1)
        self.assertEqual(peer.methods, [PROBE, QUERY, SCRIPT])

    async def test_enter_during_missing_reply_uses_original_deadline_and_submits_once(self):
        for planned_delay in (0.0, 0.85):
            with self.subTest(planned_delay=planned_delay):
                peer = CompletionPeer()
                loop = asyncio.get_running_loop()
                async with self.session(peer) as (child, tty, state):
                    tty.send(b"LATE\t")
                    query, query_at = await self.expect_request(peer, QUERY, PROJECTION)
                    start = tty.mark()
                    tty.send(b"X")
                    await tty.wait(PROMPT + b"LATEX", after=start)
                    await asyncio.sleep(max(0, query_at + planned_delay - loop.time()))
                    enter_at = loop.time()
                    tty.send(b"\r")
                    _, sent_at = await self.expect_request(peer, SCRIPT, {"script": "LATEX"})
                    await peer.catalog(query, ["LATE_SHOULD_DISAPPEAR"])
                    shown = await tty.wait(b"// synthetic script acknowledged", PROMPT, after=start)
                    self.assertNotIn(b"LATE_SHOULD_DISAPPEAR", shown)
                    # The actual socket receive timestamps include the process
                    # scheduling delay. Allow 250 ms here without changing the
                    # original one-second product deadline.
                    self.assertGreater(sent_at - query_at, 0.9)
                    self.assertLess(sent_at - query_at, 1.25)
                    self.assertGreaterEqual(sent_at - enter_at, 0)
                    tty.send(b"\x04")
                    await self.finish(child, tty, state, peer, f"deadline-{planned_delay}", widths=(80,),
                                      timing={
                                          "query_to_enter_seconds": enter_at - query_at,
                                          "query_to_script_seconds": sent_at - query_at,
                                          "enter_to_script_seconds": sent_at - enter_at,
                                      })
                    self.assertNotIn(b"LATE_SHOULD_DISAPPEAR", tty.data)
                self.assertEqual(peer.methods, [PROBE, QUERY, SCRIPT])

    async def test_enter_waiting_for_successful_read_dismisses_offer_before_one_send(self):
        peer = CompletionPeer()
        async with self.session(peer) as (child, tty, state):
            tty.send(b"READY\t")
            query, _ = await self.expect_request(peer, QUERY, PROJECTION)
            start = tty.mark()
            tty.send(b"\r")
            await tty.wait(PROMPT + b"READY\n", after=start)
            self.assertEqual(peer.methods, [PROBE, QUERY])
            await peer.catalog(query, ["READY_OFFER"])
            await self.expect_request(peer, SCRIPT, {"script": "READY"})
            await tty.wait(b"// synthetic script acknowledged", PROMPT, after=start)
            tty.send(b"\x04")
            await self.finish(child, tty, state, peer, "enter-success", widths=(80,))
            self.assertNotIn(b"READY_OFFER", tty.data)
        self.assertEqual(peer.methods, [PROBE, QUERY, SCRIPT])

    async def test_disconnect_with_enter_waiting_for_read_does_not_submit(self):
        peer = CompletionPeer()
        async with self.session(peer) as (child, tty, state):
            tty.send(b"READY\t")
            await self.expect_request(peer, QUERY, PROJECTION)
            start = tty.mark()
            tty.send(b"\r")
            await tty.wait(PROMPT + b"READY\n", after=start)
            self.assertEqual(peer.methods, [PROBE, QUERY])
            await peer.socket.close(code=1012, reason="synthetic peer ended")
            await self.finish(child, tty, state, peer, "enter-disconnect", code=3, widths=(80,))
            self.assertIn(b"peer closed the WebSocket", tty.data)
            self.assertNotIn(b"execution outcome unknown", tty.data)
        self.assertEqual(peer.methods, [PROBE, QUERY])

    async def test_canonical_redirected_and_json_input_keep_literal_tab(self):
        for term, flags, stdout in (("dumb", (), "tty"), ("xterm-256color", (), asyncio.subprocess.PIPE),
                                    ("xterm-256color", ("--json",), asyncio.subprocess.PIPE)):
            with self.subTest(term=term, flags=flags, redirected=stdout != "tty"):
                peer = CompletionPeer()
                async with self.session(peer, term=term, flags=flags, stdout=stdout, editing=False) as (
                        child, tty, state):
                    tty.send(b"RE\tAD\r")
                    await self.expect_request(peer, SCRIPT, {"script": "RE\tAD"})
                    tty.send(b"\x04")
                    label = "json" if flags else "canonical" if stdout == "tty" else "redirected-output"
                    out, _ = await self.finish(child, tty, state, peer, label, editing=False, widths=(80,))
                    if "--json" in flags:
                        self.assertEqual([json.loads(line) for line in out.splitlines()], [
                            {"type": "console", "scope": "broadcast", "text": "// synthetic script acknowledged"},
                            {"type": "result", "request_id": 2, "outcome": "completed"},
                        ])
                    elif stdout != "tty":
                        self.assertEqual(out, b"// synthetic script acknowledged\n")
                self.assertEqual(peer.methods, [PROBE, SCRIPT])

    async def test_redirected_stdin_keeps_literal_tab_and_no_completion_request(self):
        peer = CompletionPeer()
        env = os.environ.copy()
        for key in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "PYTHONPATH"):
            env.pop(key, None)
        env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env['PATH']}"
        async with moonraker(peer.handle) as url:
            child = await asyncio.create_subprocess_exec(
                "klip", "--url", url, "--interactive", stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
            )
            try:
                out, err = await asyncio.wait_for(child.communicate(b"RE\tAD\n"), WAIT)
            finally:
                if child.returncode is None:
                    with suppress(ProcessLookupError):
                        child.kill()
                    await child.communicate()
        self.assertEqual((child.returncode, out, err), (0, b"// synthetic script acknowledged\n", b""))
        self.assertEqual(peer.methods, [PROBE, SCRIPT])
        self.assertEqual(peer.requests[1]["params"], {"script": "RE\tAD"})
