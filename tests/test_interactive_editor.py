import asyncio
import json
import os
import random
import re
import shutil
import signal
import sys
import tempfile
import termios
import unittest
from collections import Counter
from contextlib import asynccontextmanager, contextmanager, suppress
from itertools import zip_longest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from websockets.exceptions import ConnectionClosed

from klipipe.cli import EditedInput

from .mock_moonraker import moonraker, notify, receive, reject, respond
from .pty_session_owner import restored_terminal_modes
from .test_terminal import (
    MOBILE_PROMPT, PROMPT, WAIT, plain, read_available, resize_terminal, terminal, terminal_result,
)


CSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
UP, DOWN = b"\x1b[A", b"\x1b[B"
LEFT, RIGHT = b"\x1b[D", b"\x1b[C"
HOME, END, DELETE = b"\x1b[H", b"\x1b[F", b"\x1b[3~"


def assert_pressure_records(raw, prefix, suffix, expected_count, output_flags):
    """Check raw LF-framed records with ONLCR disabled in the test PTY."""
    pattern = re.escape(prefix) + rb"[^\n]*(?:\n|\Z)"
    actual = re.findall(pattern, raw)
    expected = [prefix + b"%05d" % index + suffix + b"\n" for index in range(expected_count)]
    if actual == expected:
        return

    label_start = len(prefix)
    body_start = label_start + 5 + (1 if suffix.startswith(b" ") else 0)
    labels = [row[label_start:label_start + 5] for row in actual]
    label_counts = Counter(int(label) for label in labels if re.fullmatch(rb"[0-9]{5}", label))
    missing = sorted(set(range(expected_count)) - label_counts.keys())
    duplicates = sorted(label for label, count in label_counts.items() if count > 1)
    malformed = len(labels) - sum(label_counts.values())
    differences = []
    for index, (wanted, found) in enumerate(zip_longest(expected, actual, fillvalue=b"")):
        if wanted == found:
            continue
        wanted_body = wanted[body_start:].removesuffix(b"\n")
        found_body = found[body_start:].removesuffix(b"\n")
        first = next((offset for offset, (left, right) in enumerate(zip(wanted, found)) if left != right),
                     min(len(wanted), len(found)))
        differences.append(
            f"row {index}, label={found[label_start:label_start + 5]!r}, "
            f"record bytes={len(wanted)}/{len(found)}, payload bytes={len(wanted_body)}/{len(found_body)}, "
            f"first difference={first} ({wanted[first:first + 1]!r}/{found[first:first + 1]!r}), "
            f"raw suffix={found[-24:]!r}"
        )
        if len(differences) == 8:
            break
    raise AssertionError(
        f"raw PTY bytes={len(raw)}, OPOST={bool(output_flags & termios.OPOST)}, "
        f"ONLCR={bool(output_flags & termios.ONLCR)}, expected/actual records={expected_count}/{len(actual)}, "
        f"all labels in order={labels == [b'%05d' % index for index in range(expected_count)]}, "
        f"missing labels={missing[:8]}, duplicate labels={duplicates[:8]}, malformed labels={malformed}\n"
        + "\n".join(differences)
    )


class PressureRecordTests(unittest.TestCase):
    def test_raw_records_reject_missing_duplicate_reordered_and_corrupted_bytes(self):
        first, second = b"// cap 00000 abc\n", b"// cap 00001 abc\n"
        assert_pressure_records(first + second, b"// cap ", b" abc", 2, termios.OPOST)
        for description, raw, diagnostic in (
            ("missing final record", first, "missing labels=\\[1\\]"),
            ("duplicated record", first + second + second, "duplicate labels=\\[1\\]"),
            ("reordered records", second + first, "all labels in order=False"),
            ("changed payload", first + second.replace(b"abc", b"axc"), "first difference=14"),
            ("extra carriage return", first + second.replace(b"\n", b"\r\r\n"), "payload bytes=3/5"),
            ("partial record", first + second[:-1], "record bytes=17/16"),
            ("malformed label", first + second.replace(b"00001", b"000x1"), "malformed labels=1"),
            ("inserted terminal bytes", first + second.replace(b"abc", b"a\x1b[0mbc"), "payload bytes=3/7"),
        ):
            with self.subTest(description=description):
                with self.assertRaisesRegex(AssertionError, diagnostic):
                    assert_pressure_records(raw, b"// cap ", b" abc", 2, termios.OPOST)


class Transcript:
    """Drain while the child exits and retain all bytes across marker waits."""

    def __init__(self, master):
        self.master = master
        self.loop = asyncio.get_running_loop()
        self.changed = asyncio.Event()
        self.data = bytearray()
        self.closed = False
        self.read_error = None

    def _drain(self):
        try:
            chunk, self.closed = read_available(self.master)
            self.data.extend(chunk)
        except OSError as error:
            self.read_error = error
            self.closed = True
        if self.closed:
            self.loop.remove_reader(self.master)
        self.changed.set()

    def __enter__(self):
        self.loop.add_reader(self.master, self._drain)
        return self

    def __exit__(self, *_):
        self.loop.remove_reader(self.master)

    def mark(self):
        return len(self.data)

    async def wait(self, *markers, after=0):
        async def until():
            while True:
                rendered = plain(bytes(self.data[after:]))
                position = 0
                for marker in markers:
                    found = rendered.find(marker, position)
                    if found < 0:
                        break
                    position = found + len(marker)
                else:
                    return rendered
                if self.read_error is not None:
                    raise self.read_error
                if self.closed:
                    raise EOFError(f"PTY closed before {markers!r}. Tail: {rendered[-400:]!r}")
                self.changed.clear()
                await self.changed.wait()

        try:
            return await asyncio.wait_for(until(), WAIT)
        except asyncio.TimeoutError as error:
            raise AssertionError(f"PTY never displayed {markers!r}. Tail: {self.data[-400:]!r}") from error

    def send(self, data):
        sent = os.write(self.master, data)
        if sent != len(data):
            raise AssertionError(f"PTY accepted only {sent} of {len(data)} input bytes")

    @contextmanager
    def pause(self):
        self.loop.remove_reader(self.master)
        try:
            yield
        finally:
            self.loop.add_reader(self.master, self._drain)

    async def readable_while_paused(self):
        ready = self.loop.create_future()

        def on_readable():
            self.loop.remove_reader(self.master)
            if not ready.done():
                ready.set_result(None)

        self.loop.add_reader(self.master, on_readable)
        try:
            await asyncio.wait_for(ready, WAIT)
        finally:
            self.loop.remove_reader(self.master)

    async def finish(self, child):
        out, err = await asyncio.wait_for(child.communicate(), WAIT)
        if not self.closed:
            self._drain()
        if self.read_error is not None:
            raise self.read_error
        return out, err, plain(bytes(self.data))


class EditorPeer:
    def __init__(self, *, rejected=(), respond_to_scripts=True):
        self.rejected = rejected
        self.respond_to_scripts = respond_to_scripts
        self.arrivals = asyncio.Queue()
        self.requests = []

    async def handle(self, socket):
        self.socket = socket
        probe = await receive(socket)
        self.requests.append(probe)
        await respond(socket, probe, {"websocket_id": 7})
        with suppress(ConnectionClosed):
            async for raw in socket:
                request = json.loads(raw)
                self.requests.append(request)
                count = len(self.requests) - 1
                self.arrivals.put_nowait(request)
                if not self.respond_to_scripts:
                    continue
                await notify(socket, f"// ACK {count}")
                if request["params"].get("script") in self.rejected:
                    await reject(socket, request, 400, "synthetic rejection")
                else:
                    await respond(socket, request)

    async def live(self, message):
        await notify(self.socket, message)

    async def next_script(self):
        request = await asyncio.wait_for(self.arrivals.get(), WAIT)
        if request["method"] != "printer.gcode.script":
            raise AssertionError(f"unexpected request {request!r}")
        return request["params"]["script"]

    @property
    def scripts(self):
        if not self.requests or self.requests[0]["method"] != "server.websocket.id":
            raise AssertionError("expected one authorization probe before any script")
        scripts = self.requests[1:]
        if any(request["method"] != "printer.gcode.script" for request in scripts):
            raise AssertionError("editor sent an unexpected RPC")
        return [request["params"]["script"] for request in scripts]


class InteractiveEditorTests(unittest.IsolatedAsyncioTestCase):
    async def test_background_gate_defers_predecoded_type_ahead(self):
        loop = asyncio.get_running_loop()
        client = SimpleNamespace(reader=loop.create_future())
        output = SimpleNamespace(failure=None, stdout=SimpleNamespace(failed=loop.create_future()))
        source = EditedInput(Mock(), client, iter(()), "")
        source.input_allowed.clear()
        source.keys = "ALREADY_TYPED\r"
        pending = asyncio.create_task(source.line(client, output))
        try:
            await asyncio.sleep(0)
            self.assertFalse(pending.done())
            self.assertEqual(source.keys, "ALREADY_TYPED\r")
            source.input_allowed.set()
            self.assertEqual(await asyncio.wait_for(pending, WAIT), "ALREADY_TYPED")
            self.assertEqual(source.keys, "")
        finally:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
            await source.completion.close()

    @asynccontextmanager
    async def session(self, peer, *, width=80, env=None, editing=True, force_compact=False, flags=(),
                      program=None, program_args=(), onlcr=None):
        state = {"editing": editing}
        async with moonraker(peer.handle) as url:
            if force_compact:
                flags = (*flags, "--mobile")
            async with terminal(*program_args, "--url", url, "--interactive", *flags, width=width, stdout="tty",
                                env={"NO_COLOR": "1", **(env or {})}, echo=True,
                                inspect_state=state, program=program, supervise=True,
                                onlcr=onlcr) as (child, master):
                with Transcript(master) as transcript:
                    prompt = MOBILE_PROMPT if width <= 40 or force_compact else PROMPT
                    await transcript.wait(prompt)
                    active = termios.tcgetattr(state["fd"])[3]
                    if editing:
                        self.assertFalse(active & termios.ICANON)
                        self.assertFalse(active & termios.ECHO)
                    else:
                        self.assertTrue(active & termios.ICANON)
                    yield child, transcript, state

    async def submit(self, peer, transcript, data, expected, *, prompt=PROMPT):
        start = transcript.mark()
        transcript.send(data + b"\r")
        self.assertEqual(await peer.next_script(), expected)
        ack = f"// ACK {len(peer.requests) - 1}".encode()
        await transcript.wait(ack, prompt, after=start)

    async def finish(self, child, transcript, state, code, *, send=None):
        if send is not None:
            transcript.send(send)
        _, _, display = await transcript.finish(child)
        self.assertEqual(child.returncode, code, display[-400:])
        returncode, restored = await terminal_result(state)
        self.assertEqual(returncode, code, display[-400:])
        self.assertEqual(restored, state["initial_modes"], state["raw_modes_after_exit"])
        self.assertEqual(b"\x1b[?2004h" in display, state["editing"])
        self.assertEqual(display.count(b"\x1b[?2004l"), int(state["editing"]))
        return display

    async def test_history_recalls_rejection_restores_draft_and_edits_before_submit(self):
        peer = EditorPeer(rejected={"SECOND"})
        async with self.session(peer) as (child, display, original):
            await self.submit(peer, display, b"\rdiscarded\x15FIRST", "FIRST")
            await self.submit(peer, display, b"SECOND", "SECOND")
            start = display.mark()
            display.send("draftλ".encode())
            await display.wait("draftλ".encode(), after=start)
            for key, expected in ((UP, b"SECOND"), (UP, b"FIRST"), (DOWN, b"SECOND"),
                                  (DOWN, "draftλ".encode())):
                start = display.mark()
                display.send(key)
                await display.wait(PROMPT + expected, after=start)
            await self.submit(peer, display, LEFT + DELETE + b"S", "draftS")
            await self.submit(peer, display, UP + UP + END + b"_EDIT", "SECOND_EDIT")
            await self.submit(peer, display, UP, "SECOND_EDIT")
            await self.finish(child, display, original, 5, send=b"\x04")
        self.assertEqual(peer.scripts, ["FIRST", "SECOND", "draftS", "SECOND_EDIT", "SECOND_EDIT"])

    async def test_broadcast_burst_keeps_pending_draft_and_middle_cursor(self):
        peer = EditorPeer()
        async with self.session(peer) as (child, display, original):
            start = display.mark()
            await peer.live("// idle live")
            await display.wait(b"// idle live\n", PROMPT, after=start)
            start = display.mark()
            display.send(b"GET_POSITIOX" + LEFT)
            await display.wait(PROMPT + b"GET_POSITIOX", after=start)
            start = display.mark()
            await peer.live("// async one")
            await peer.live("// peer raw \x1b[6n")
            await peer.live("// async three")
            await display.wait(b"// async one\n", b"// peer raw \\x1b[6n\n", b"// async three\n",
                               PROMPT + b"GET_POSITIOX", after=start)

            # A genuine terminal reply still stays out of the draft and the RPC.
            display.send(b"\x1b[20;3R")
            await self.submit(peer, display, DELETE + b"N", "GET_POSITION")
            await self.finish(child, display, original, 0, send=b"\x04")
        self.assertEqual(peer.scripts, ["GET_POSITION"])

    async def test_split_utf8_and_escape_sequences_survive_broadcasts(self):
        peer = EditorPeer()
        async with self.session(peer) as (child, display, original):
            delta = "Δ".encode()
            for part, pulse in ((b"M117 " + delta[:1], b"// partial UTF-8"),
                                (delta[1:] + b"X\x1b[", b"// partial CSI")):
                start = display.mark()
                display.send(part)
                await peer.live(pulse.decode())
                await display.wait(pulse, PROMPT, after=start)
            await self.submit(peer, display, b"D" + DELETE + b"Z", "M117 ΔZ")
            await self.finish(child, display, original, 0, send=b"\x04")
        self.assertEqual(peer.scripts, ["M117 ΔZ"])

    async def test_invalid_bytes_stop_input_after_any_preceding_complete_line(self):
        cases = ((b"FIRST\n\xff\n", ["FIRST"]), (b"\xff\nSECOND\n", []))
        for payload, expected in cases:
            with self.subTest(payload=payload):
                peer = EditorPeer()
                async with self.session(peer) as (child, display, original):
                    # Both records use one write to the noncanonical tty so
                    # a decoder which rejects the whole read loses FIRST.
                    display.send(payload)
                    transcript = await self.finish(child, display, original, 1)
                    self.assertIn(b"interactive input is not valid UTF-8", transcript)
                self.assertEqual(peer.scripts, expected)

    async def test_paste_and_terminal_reply_frames_do_not_submit_implicitly(self):
        peer = EditorPeer()
        async with self.session(peer) as (child, display, original):
            start = display.mark()
            display.send(b"\x1b[200~READ_ONLY\x1b[201~")
            await display.wait(PROMPT + b"READ_ONLY", after=start)
            replies = b"\x1b[?1;2c\x1b]0;ignore me\x07"
            paste = b"\x1b[200~first pasted\r\nsecond pasted\x1b[201~"
            await self.submit(peer, display, replies + paste + b"-EXPLICIT", "READ_ONLY-EXPLICIT")
            await self.finish(child, display, original, 0, send=b"\x04")
        self.assertEqual(peer.scripts, ["READ_ONLY-EXPLICIT"])

    async def test_peer_paste_mode_controls_are_visible_text_before_refused_paste(self):
        peer = EditorPeer()
        async with self.session(peer) as (child, display, original):
            start = display.mark()
            await peer.live("// label\x1b[?2004l\x1b]52;test\x07")
            await display.wait(b"// label\\x1b[?2004l\\x1b]52;test\\x07", b"\x1b[?2004h", PROMPT, after=start)
            self.assertNotIn(b"\x1b[?2004l", display.data[start:])
            start = display.mark()
            display.send(b"\x1b[200~ALPHA\r\nBETA\x1b[201~")
            await display.wait(b"paste ignored", PROMPT, after=start)
            self.assertEqual(peer.scripts, [])
            await self.submit(peer, display, b"EXPLICIT", "EXPLICIT")
            await self.finish(child, display, original, 0, send=b"\x04")
        self.assertEqual(peer.scripts, ["EXPLICIT"])

    async def test_raw_console_opt_in_uses_canonical_input(self):
        peer = EditorPeer()
        async with self.session(peer, flags=("--raw-console",), editing=False) as (child, display, original):
            start = display.mark()
            await peer.live("// raw\x1b[?2004l")
            await display.wait(b"// raw\x1b[?2004l", after=start)
            display.send(b"\x04")
            _, _, transcript = await display.finish(child)
            self.assertEqual(child.returncode, 0)
            returncode, restored = await terminal_result(original)
            self.assertEqual(returncode, 0)
            self.assertEqual(restored, original["initial_modes"], original["raw_modes_after_exit"])
            self.assertNotIn(b"\x1b[?2004h", transcript)
        self.assertEqual(peer.scripts, [])

    async def test_long_draft_survives_resize_at_idle_and_scrolls_to_cursor(self):
        peer = EditorPeer()
        draft = b"X" + b"0123456789" * 16 + b"TAIL_MARK"
        async with self.session(peer) as (child, display, original):
            start = display.mark()
            display.send(draft)
            await display.wait(b"TAIL_MARK", after=start)

            start = display.mark()
            resize_terminal(display.master, 32)
            resize_terminal(display.master, 20)
            await peer.live("// final resize")
            narrowed = await display.wait(b"// final resize\n", MOBILE_PROMPT, b"TAIL_MARK", after=start)
            visible = CSI.sub(b"", narrowed.split(b"// final resize\n", 1)[1]).splitlines()
            viewport = next(line for line in visible if MOBILE_PROMPT in line and b"TAIL_MARK" in line)
            self.assertLessEqual(len(viewport.decode("utf-8")), 20)

            start = display.mark()
            display.send(HOME)
            await display.wait(MOBILE_PROMPT, draft[:9], after=start)
            start = display.mark()
            resize_terminal(display.master, 120)
            await display.wait(PROMPT, draft[:9], after=start)
            await self.submit(peer, display, DELETE + b"Z" + END, (b"Z" + draft[1:]).decode())
            await self.finish(child, display, original, 0, send=b"\x04")
        self.assertEqual(peer.scripts, [(b"Z" + draft[1:]).decode()])

    async def test_paced_reader_redraws_after_broadcast_over_pty_capacity(self):
        peer = EditorPeer()
        burst = "// " + "x" * (64 * 1024)
        async with self.session(peer, width=32) as (child, display, original):
            start = display.mark()
            display.send(b"HOLD")
            await display.wait(MOBILE_PROMPT + b"HOLD", after=start)
            start = display.mark()
            with display.pause():
                await peer.live(burst)
                await display.readable_while_paused()
                display.send(b"_DRAFT")
                await peer.live("// pressure finished")
            await display.wait(burst.encode() + b"\n", b"// pressure finished\n",
                               MOBILE_PROMPT + b"HOLD_DRAFT", after=start)
            await self.submit(peer, display, b"", "HOLD_DRAFT", prompt=MOBILE_PROMPT)
            await self.finish(child, display, original, 0, send=b"\x04")
        self.assertEqual(peer.scripts, ["HOLD_DRAFT"])

    async def test_many_short_broadcasts_coalesce_at_an_unread_terminal(self):
        peer = EditorPeer()
        # Measure application bytes without expanding LF in the kernel PTY.
        async with self.session(peer, onlcr=False) as (child, display, original):
            display.send(b"KEEP_DRAFT")
            await display.wait(PROMPT + b"KEEP_DRAFT")
            start = display.mark()
            output_flags = termios.tcgetattr(original["fd"])[1]
            self.assertEqual(output_flags, original["initial_modes"][1])
            self.assertFalse(output_flags & termios.ONLCR)
            records = [f"// record {index:05d}\n".encode() for index in range(6000)]
            with display.pause():
                for record in records:
                    await peer.live(record.decode().rstrip("\n"))
            try:
                await display.wait(records[-1], PROMPT + b"KEEP_DRAFT", after=start)
            except (AssertionError, EOFError) as error:
                try:
                    assert_pressure_records(bytes(display.data[start:]), b"// record ", b"", len(records), output_flags)
                except AssertionError as diagnostic:
                    raise AssertionError(f"{error}\n{diagnostic}") from error
                raise
            self.assertEqual(peer.scripts, [])
            await self.submit(peer, display, b"", "KEEP_DRAFT")
            await self.finish(child, display, original, 0, send=b"\x04")
            assert_pressure_records(bytes(display.data[start:]), b"// record ", b"", len(records), output_flags)
        self.assertEqual(peer.scripts, ["KEEP_DRAFT"])

    async def test_overflow_retained_console_records_precede_mode_reset_and_diagnostic(self):
        peer = EditorPeer()
        with tempfile.TemporaryDirectory() as temporary:
            receipt = Path(temporary, "pressure.jsonl")
            probe = Path(__file__).with_name("pty_pressure_probe.py")
            async with self.session(
                peer, program=sys.executable, program_args=(str(probe), str(receipt)), onlcr=False,
            ) as (child, display, original):
                start = display.mark()
                payload = "x" * 1024
                record_bytes = len(f"// cap 00000 {payload}\n".encode())
                sent = 0
                output_flags = termios.tcgetattr(original["fd"])[1]
                self.assertEqual(output_flags, original["initial_modes"][1])
                self.assertFalse(output_flags & termios.ONLCR)

                def events():
                    if not receipt.exists():
                        return []
                    return [json.loads(line) for line in receipt.read_bytes().split(b"\n")[:-1]]

                async def restored():
                    while not any(row["event"] == "restored" for row in events()):
                        if child.returncode is not None:
                            self.fail(f"child exited with {child.returncode} before restoration: {events()!r}")
                        await asyncio.sleep(0.01)

                with display.pause():
                    with suppress(ConnectionClosed):
                        for index in range(5000):
                            await peer.live(f"// cap {index:05d} {payload}")
                            sent += 1
                    # A completed send does not prove receipt from the transport.
                    # Wait for the child's measured overflow and restore path.
                    try:
                        await asyncio.wait_for(restored(), WAIT)
                    except asyncio.TimeoutError:
                        self.fail(f"terminal restoration stalled with reader paused, sent={sent}, "
                                  f"child={child.returncode}, milestones={events()!r}")
                    rows = events()
                    self.assertTrue(any(row["event"] == "restoring" and row["active"] for row in rows), rows)
                    failures = [row for row in rows if row["event"] == "writer-failure"]
                    self.assertEqual(len(failures), 1, rows)
                    failure = failures[0]
                    self.assertEqual(failure["message"], "stdout buffer limit reached", rows)
                    self.assertFalse(failure["stop"], rows)
                    self.assertEqual(rows[0]["output_flags"], output_flags, rows)
                    self.assertEqual(rows[0]["max_buffer_bytes"], 4 * 1024 * 1024, rows)
                    queued = failure["submitted"] - failure["delivered"]
                    self.assertLess(failure["batches"], rows[0]["max_batches"], rows)
                    self.assertLessEqual(queued, rows[0]["max_buffer_bytes"], rows)
                    self.assertGreater(queued + record_bytes, rows[0]["max_buffer_bytes"], rows)
                    admitted = failure["admitted"]
                    self.assertGreater(admitted, 100, rows)
                    self.assertEqual(admitted, failure["received"] - 1, rows)
                    self.assertLessEqual(failure["received"], sent, rows)
                    restoration = next(row for row in rows if row["event"] == "restored")
                    self.assertTrue(restoration["foreground"], rows)
                    self.assertTrue(restoration["matches_saved"], rows)
                    _, settled = restored_terminal_modes(original["fd"], original["initial_modes"])
                    self.assertEqual(settled, original["initial_modes"], rows)
                await self.finish(child, display, original, 1)
                milestones = events()
                self.assertEqual(milestones[-1]["code"], 1, milestones)
                self.assertEqual(milestones[-1]["admitted"], admitted, milestones)
                data = bytes(display.data[start:])
                try:
                    assert_pressure_records(data, b"// cap ", b" " + payload.encode(), admitted, output_flags)
                except AssertionError as error:
                    raise AssertionError(f"{error}\nsent={sent}, reader resumed, milestones={milestones!r}") from error
                last_record_end = data.index(b"\n", data.rindex(b"// cap "))
                mode_reset = data.index(b"\x1b[?2004l")
                diagnostic = data.index(b"stdout buffer limit reached; output may be incomplete")
                self.assertLess(last_record_end, mode_reset)
                self.assertLess(mode_reset, diagnostic)
        self.assertEqual(peer.scripts, [])

    @unittest.skipUnless(shutil.which("bash"), "requires Bash job control")
    async def test_bash_suspend_resume_preserves_draft_cursor_history_and_output(self):
        peer = EditorPeer()
        shell_prompt = b"[foundation-shell] "
        state = {}
        async with moonraker(peer.handle) as url:
            env = {"NO_COLOR": "1", "PS1": shell_prompt.decode(), "PROMPT_COMMAND": "", "HOME": "/tmp"}
            # Isolate Klipipe's termios from Bash's own readline character mode.
            async with terminal("--noprofile", "--norc", "--noediting", "-i", program="bash", stdout="tty",
                                env=env, echo=True, inspect_state=state, width=80) as (child, master):
                with Transcript(master) as display:
                    await display.wait(shell_prompt)
                    start = display.mark()
                    display.send(f"klip --interactive --url {url}\r".encode())
                    await display.wait(PROMPT, after=start)
                    await self.submit(peer, display, b"FIRST", "FIRST")
                    start = display.mark()
                    display.send(b"DRAFT" + LEFT + LEFT)
                    await display.wait(PROMPT + b"DRAFT", after=start)
                    start = display.mark()
                    display.send(b"\x1a")
                    await display.wait(b"\x1b[?2004l", b"Stopped", shell_prompt, after=start)
                    self.assertEqual(termios.tcgetattr(state["fd"])[3], state["initial_modes"][3])
                    self.assertEqual(peer.scripts, ["FIRST"])
                    start = display.mark()
                    display.send(b"bg\r")
                    await display.wait(shell_prompt, after=start)
                    await peer.live("// held first")
                    await peer.live("// held second")
                    start = display.mark()
                    display.send(b"printf 'foreground-still-shell\\n'\r")
                    await display.wait(b"foreground-still-shell\n", shell_prompt, after=start)
                    self.assertNotIn(b"// held", display.data[start:])

                    start = display.mark()
                    display.send(b"fg\r")
                    await display.wait(b"// held first\n", b"// held second\n", PROMPT + b"DRAFT", after=start)
                    modes = termios.tcgetattr(state["fd"])[3]
                    self.assertFalse(modes & (termios.ICANON | termios.ECHO))
                    for key, text in ((UP, b"FIRST"), (DOWN, b"DRAFT")):
                        start = display.mark()
                        display.send(key)
                        await display.wait(PROMPT + text, after=start)
                    await self.submit(peer, display, b"X", "DRAXFT")
                    start = display.mark()
                    display.send(b"\x04")
                    await display.wait(shell_prompt, after=start)
                    self.assertEqual(termios.tcgetattr(state["fd"])[3], state["initial_modes"][3])
                    start = display.mark()
                    display.send(b"printf 'klip_status=%d\\n' $?\r")
                    await display.wait(b"klip_status=0\n", shell_prompt, after=start)
                    display.send(b"exit\r")
                    await display.finish(child)
                    self.assertEqual(child.returncode, 0)
        self.assertEqual(peer.scripts, ["FIRST", "DRAXFT"])

    async def test_signals_and_peer_loss_restore_tty_without_implicit_submission(self):
        for termination in ("interrupt", "terminate", "hangup", "quit", "peer"):
            with self.subTest(termination=termination):
                peer = EditorPeer(respond_to_scripts=False)
                async with self.session(peer) as (child, display, original):
                    start = display.mark()
                    display.send(b"DO_NOT_REPEAT")
                    await display.wait(PROMPT + b"DO_NOT_REPEAT", after=start)
                    if termination == "interrupt":
                        await self.finish(child, display, original, 130, send=b"\x03")
                    elif termination == "terminate":
                        display.send(b"\r")
                        self.assertEqual(await peer.next_script(), "DO_NOT_REPEAT")
                        os.kill(original["pid"], signal.SIGTERM)
                        captured = await self.finish(child, display, original, 143)
                        self.assertIn(b"outcome unknown", captured)
                    elif termination in {"hangup", "quit"}:
                        signum = signal.SIGHUP if termination == "hangup" else signal.SIGQUIT
                        os.kill(original["pid"], signum)
                        await self.finish(child, display, original, 128 + signum)
                    else:
                        await peer.socket.close(code=1012, reason="synthetic restart")
                        await self.finish(child, display, original, 3)
                expected = ["DO_NOT_REPEAT"] if termination == "terminate" else []
                self.assertEqual(peer.scripts, expected)

    async def test_unsupported_terminals_keep_canonical_input_as_fallback(self):
        for terminal_type in ("dumb", "klipipe-no-such-terminfo"):
            with self.subTest(terminal_type=terminal_type):
                peer = EditorPeer()
                async with self.session(peer, env={"TERM": terminal_type}, editing=False) as (child, display, original):
                    await self.submit(peer, display, b"STAUX\x15STATUS", "STATUS")
                    capture = await self.finish(child, display, original, 0, send=b"\x04")
                    self.assertNotIn(b"\x1b", capture)
                self.assertEqual(peer.scripts, ["STATUS"])

    async def test_unlisted_compact_override_keeps_editor_and_redraw_on_wide_terminal(self):
        peer = EditorPeer()
        async with self.session(peer, width=80, force_compact=True) as (child, display, original):
            start = display.mark()
            display.send(b"COMPACT")
            await display.wait(MOBILE_PROMPT + b"COMPACT", after=start)
            start = display.mark()
            await peer.live("// compact broadcast")
            await display.wait(b"// compact broadcast\n", MOBILE_PROMPT + b"COMPACT", after=start)
            await self.submit(peer, display, b"", "COMPACT", prompt=MOBILE_PROMPT)
            await self.finish(child, display, original, 0, send=b"\x04")
        self.assertEqual(peer.scripts, ["COMPACT"])

    async def test_seeded_cursor_edits_match_reference_and_submit_once(self):
        rng = random.Random(20261209)
        peer = EditorPeer()
        commands = []
        async with self.session(peer) as (child, display, original):
            for trial in range(4):
                reference = list(f"START_{trial}")
                cursor = len(reference)
                keys = bytearray("".join(reference).encode())
                for _ in range(28):
                    choice = rng.randrange(7)
                    if choice < 2:
                        letter = rng.choice("abcXYZ")
                        keys.extend(letter.encode())
                        reference.insert(cursor, letter)
                        cursor += 1
                    elif choice == 2:
                        keys.extend(LEFT)
                        cursor = max(cursor - 1, 0)
                    elif choice == 3:
                        keys.extend(RIGHT)
                        cursor = min(cursor + 1, len(reference))
                    elif choice == 4:
                        keys.extend(DELETE)
                        if cursor < len(reference):
                            reference.pop(cursor)
                    elif choice == 5:
                        keys.extend(HOME)
                        cursor = 0
                    else:
                        keys.extend(b"\x7f")
                        if cursor:
                            cursor -= 1
                            reference.pop(cursor)
                    if not reference:
                        keys.extend(b"T")
                        reference = ["T"]
                        cursor = 1
                expected = "".join(reference)
                await self.submit(peer, display, bytes(keys), expected)
                commands.append(expected)
            await self.finish(child, display, original, 0, send=b"\x04")
        self.assertEqual(peer.scripts, commands)
