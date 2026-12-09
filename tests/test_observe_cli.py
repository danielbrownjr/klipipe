import asyncio
import json
import os
import signal
import sys
import unittest
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from http import HTTPStatus
from pathlib import Path

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from .mock_moonraker import moonraker, notify, reject, respond


WAIT = 8
STORE_RPC = "server.gcode_store"
SECRET = "observer-test-credential"


def row(message, timestamp, kind="command"):
    return {"type": kind, "message": message, "time": timestamp}


async def history(socket, request, *rows):
    await respond(socket, request, {"gcode_store": rows})


async def raw_result(socket, request, result):
    await socket.send(f'{{"jsonrpc":"2.0","id":{request["id"]},"result":{result}}}')


@dataclass
class PeerTrace:
    credentials: list = field(default_factory=list)
    extensions: list = field(default_factory=list)
    requests: list = field(default_factory=list)
    received_at: list = field(default_factory=list)
    close_codes: list = field(default_factory=list)


@asynccontextmanager
async def observe_peer(answer):
    trace = PeerTrace()

    async def handler(socket):
        trace.credentials.append(socket.request.headers.get("X-Api-Key"))
        trace.extensions.append((
            socket.request.headers.get("Sec-WebSocket-Extensions"),
            socket.response.headers.get("Sec-WebSocket-Extensions"),
        ))
        try:
            async for frame in socket:
                request = json.loads(frame)
                trace.requests.append(request)
                trace.received_at.append(asyncio.get_running_loop().time())
                await answer(socket, request, len(trace.requests))
        except ConnectionClosed:
            pass
        finally:
            trace.close_codes.append(socket.close_code)

    async with moonraker(handler, compression="deflate") as url:
        yield url, trace


@contextmanager
def unread_full_pipe():
    reader_fd, writer_fd = os.pipe()
    with os.fdopen(reader_fd, "rb", buffering=0) as reader, os.fdopen(writer_fd, "wb", buffering=0) as writer:
        os.set_blocking(writer_fd, False)
        filler_size = 0
        for _ in range(512):
            try:
                filler_size += os.write(writer_fd, b"x" * 4096)
            except BlockingIOError:
                break
        else:
            raise AssertionError("could not fill the test pipe within 2 MiB")
        os.set_blocking(writer_fd, True)
        yield reader, writer, filler_size


class ObserveCliTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def process(self, *args, env=None, stdin=asyncio.subprocess.DEVNULL,
                      stdout=asyncio.subprocess.PIPE, closed_stdin=False):
        klip = Path(sys.executable).parent / "klip"
        command = (klip, *args)
        if closed_stdin:
            command = ("sh", "-c", 'exec "$@" <&-', "klip-test", *command)
        environment = os.environ.copy()
        for key in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "PYTHONPATH", "ENV"):
            environment.pop(key, None)
        environment.update(env or {})
        process = await asyncio.create_subprocess_exec(
            *command, stdin=stdin, stdout=stdout, stderr=asyncio.subprocess.PIPE, env=environment,
        )
        try:
            yield process
        finally:
            if process.returncode is None:
                process.kill()
                await asyncio.wait_for(process.communicate(), WAIT)

    async def invoke(self, *args, **options):
        async with self.process(*args, **options) as process:
            out, err = await asyncio.wait_for(process.communicate(), WAIT)
        return process.returncode, out, err

    def assert_queries(self, trace, count):
        self.assertEqual(len(trace.credentials), 1, trace)
        self.assertEqual(len(trace.requests), count, trace)
        ids = set()
        for request in trace.requests:
            self.assertEqual(set(request), {"jsonrpc", "id", "method", "params"})
            self.assertEqual(request["jsonrpc"], "2.0")
            self.assertIs(type(request["id"]), int)
            ids.add(request["id"])
            self.assertEqual((request["method"], request["params"]), (STORE_RPC, {"count": 128}))
        self.assertEqual(len(ids), count)

    def assert_events(self, output, *expected):
        events = [json.loads(line, parse_float=Decimal) for line in output.splitlines()]
        self.assertEqual(len(events), len(expected), output)
        for event, fields in zip(events, expected):
            self.assertTrue(event["observed_at"].endswith("Z"), event)
            datetime.fromisoformat(event.pop("observed_at")[:-1] + "+00:00")
            schema_version = event.pop("schema_version")
            self.assertIs(type(schema_version), int)
            self.assertEqual(schema_version, 1)
            self.assertEqual(event, fields)

    def assert_safe_stderr(self, err):
        self.assertTrue(err.startswith(b"klip: "), err)
        self.assertNotIn(SECRET.encode(), err)
        self.assertNotIn(b"Traceback", err)

    async def test_all_direct_modes_decline_compression_with_deflate_enabled_peer(self):
        negotiated = []

        async def deflate_control(socket):
            negotiated.append(socket.response.headers.get("Sec-WebSocket-Extensions"))

        async with moonraker(deflate_control, compression="deflate") as url:
            async with connect(url, compression="deflate"):
                pass
        self.assertEqual(len(negotiated), 1)
        self.assertIn("permessage-deflate", negotiated[0])

        for args, method, response, should_close in (
            (("--observe",), STORE_RPC, {"gcode_store": []}, True),
            (("--follow",), "server.websocket.id", {"websocket_id": 1}, True),
            (("--interactive",), "server.websocket.id", {"websocket_id": 1}, False),
            (("STATUS",), "printer.gcode.script", "ok", False),
            (("--snapshot", "modes"), "printer.objects.query", {"status": {}}, False),
        ):
            with self.subTest(args=args):
                async def answer(socket, request, number):
                    await respond(socket, request, response)
                    if should_close:
                        await socket.close()

                async with observe_peer(answer) as (url, trace):
                    code, _, err = await self.invoke("--url", url, *args)
                self.assertEqual(code, 3 if should_close else 0, err)
                self.assertEqual([request["method"] for request in trace.requests], [method])
                self.assertEqual(trace.extensions, [(None, None)])

    async def test_rejects_mode_conflicts_and_show_text_without_observe_before_upgrade(self):
        connections = []

        async def unexpected_connection(socket):
            connections.append(socket.request.path)

        async with moonraker(unexpected_connection) as url:
            for args in (
                ("--observe", "STATUS"),
                ("--observe", "--follow"),
                ("--observe", "--interactive"),
                ("--observe", "--snapshot", "modes"),
                ("--observe", "--compare", "before.json", "after.json"),
                ("--show-text",),
                ("--show-text", "--json"),
                ("--show-text", "--follow"),
            ):
                with self.subTest(args=args):
                    code, out, err = await self.invoke("--url", url, *args)
                    self.assertEqual((code, out), (2, b""))
                    self.assertIn(b"error:", err)
        self.assertEqual(connections, [])

    async def test_live_before_baseline_and_around_history_preserves_wire_order_and_privacy(self):
        allow_baseline = asyncio.Event()
        baseline = (row("old private script", 200), row("old cached response", 201, "response"))

        async def answer(socket, request, number):
            if number == 1:
                await notify(socket, f"live before first history {SECRET}")
                await allow_baseline.wait()
                await socket.send(
                    '{"jsonrpc":"2.0","method":"notify_status_update",'
                    '"params":[{"extra":NaN,"extreme":1e9999999999999999999},1.0]}'
                )
                unmatched = request["id"] + 999
                await socket.send(
                    f'{{"jsonrpc":"2.0","id":{unmatched},"result":{{"gcode_store":['
                    '{"type":"command","time":1e9999999999999999999,"message":"ignored"}]}}'
                )
                await history(socket, request, *baseline)
                return
            await notify(socket, "live before inferred history")
            await history(socket, request, *baseline, row("private new submission", 250),
                          row("live before inferred history", 251, "response"),
                          row("another private new submission", 249))
            await notify(socket, "live after inferred history")
            # Closing immediately must preserve all events admitted before the close.
            await socket.close(1000, SECRET)

        async with observe_peer(answer) as (url, trace):
            async with self.process(
                "--url", url, "--observe", "--json", stdin=asyncio.subprocess.PIPE,
                env={"MOONRAKER_API_KEY": SECRET},
            ) as process:
                try:
                    # Both events must arrive with the RPC pending and invalid stdin open.
                    process.stdin.write(b"\xff\n")
                    await process.stdin.drain()
                    start = await asyncio.wait_for(process.stdout.readline(), WAIT)
                    live = await asyncio.wait_for(process.stdout.readline(), WAIT)
                finally:
                    allow_baseline.set()
                out, err = await asyncio.wait_for(process.communicate(), WAIT)
        self.assertEqual(process.returncode, 3)
        self.assertEqual(trace.credentials, [SECRET])
        self.assert_queries(trace, 2)
        self.assert_safe_stderr(err)
        self.assertNotIn(SECRET.encode(), start + live + out)
        self.assert_events(
            start + live + out, START, RESPONSE, RESPONSE, command(250), command(249), RESPONSE,
            gap("transport_lost", "terminate"),
        )

    async def test_closed_stdin_still_starts_observation(self):
        async def answer(socket, request, number):
            await history(socket, request, row("startup cache stays private", 100))
            await socket.close()

        async with observe_peer(answer) as (url, trace):
            code, out, err = await self.invoke("--url", url, "--observe", "--json", closed_stdin=True)
        self.assertEqual(code, 3)
        self.assert_queries(trace, 1)
        self.assert_safe_stderr(err)
        self.assert_events(out, START, gap("transport_lost", "terminate"))

    async def test_matched_history_uses_exact_numeric_identity_on_the_wire(self):
        old = Decimal("1760000000.00000001")
        new = Decimal("1760000000.00000002")
        self.assertEqual(float(old), float(new))
        windows = ((str(old),), (str(old) + "0", str(new)))

        async def answer(socket, request, number):
            rows = ",".join(
                f'{{"type":"command","message":"identical script","time":{value}}}'
                for value in windows[number - 1]
            )
            await raw_result(socket, request, f'{{"gcode_store":[{rows}]}}')
            if number == len(windows):
                await socket.close()

        async with observe_peer(answer) as (url, trace):
            code, out, err = await self.invoke("--url", url, "--observe", "--json")
        self.assertEqual(code, 3)
        self.assert_queries(trace, 2)
        self.assert_safe_stderr(err)
        self.assert_events(out, START, command(new), gap("transport_lost", "terminate"))

    async def test_empty_baseline_followed_by_full_window_emits_retained_commands_without_guessed_gap(self):
        async def answer(socket, request, number):
            if number == 1:
                await history(socket, request)
                return
            await history(socket, request, *(
                row("private retained entry", index, "response" if index % 2 else "command")
                for index in range(128)
            ))
            await socket.close()

        async with observe_peer(answer) as (url, trace):
            code, out, err = await self.invoke("--url", url, "--observe", "--json")
        self.assertEqual(code, 3)
        self.assert_queries(trace, 2)
        self.assert_safe_stderr(err)
        self.assert_events(
            out, START, *(command(index, "first_retained") for index in range(0, 128, 2)),
            gap("transport_lost", "terminate"),
        )

    async def test_detectable_history_gaps_skip_boundary_rows_and_resume_observation(self):
        repeat = row("identical private command", 200)
        next_marker = row("new anchor only", 220)
        windows = [
            [row("initial discarded command", 180)],
            [repeat, repeat],
            [repeat, repeat, next_marker],
            [next_marker, row("new retained command", 230)],
        ]

        async def answer(socket, request, number):
            await history(socket, request, *windows[number - 1])
            if number == len(windows):
                await socket.close()

        async with observe_peer(answer) as (url, trace):
            code, out, err = await self.invoke("--url", url, "--observe", "--json")
        self.assertEqual(code, 3)
        self.assert_queries(trace, 4)
        self.assert_safe_stderr(err)
        self.assert_events(
            out, START, gap("history_no_overlap"), gap("history_ambiguous_overlap"), command(230),
            gap("transport_lost", "terminate"),
        )

    async def test_show_text_is_opt_in_bounded_and_sanitized_in_both_output_formats(self):
        text = f"live private label {SECRET}\r\n\x1b[31m\x85\u202e" + "x" * 20000 + "tail not visible"
        script = "private script line one\nprivate script line two"

        async def answer(socket, request, number):
            if number == 1:
                await history(socket, request)
                await notify(socket, text)
                return
            await history(socket, request, row(script, 12.5))
            await socket.close(1000, SECRET)

        for flags in ((), ("--show-text",), ("--show-text", "--json")):
            with self.subTest(flags=flags):
                async with observe_peer(answer) as (url, trace):
                    code, out, err = await self.invoke(
                        "--url", url, "--observe", *flags, env={"MOONRAKER_API_KEY": SECRET},
                    )
                self.assertEqual(code, 3)
                self.assert_queries(trace, 2)
                self.assert_safe_stderr(err)
                self.assertLess(len(out), 8192)
                for forbidden in (SECRET, "tail not visible", "\r", "\x1b", "\x85", "\u202e"):
                    self.assertNotIn(forbidden.encode(), out)
                if "--show-text" not in flags:
                    self.assertNotIn(b"private", out)
                elif "--json" not in flags:
                    self.assertIn(b"live private label", out)
                    self.assertIn(b"[redacted]", out)
                    self.assertNotIn(b"private script line one\nprivate", out)
                else:
                    _, live, captured, _ = [json.loads(line) for line in out.splitlines()]
                    self.assertEqual(live["type"], "response_observed")
                    self.assertEqual((live["redacted"], live["text_truncated"]), (True, True))
                    self.assertIn("[redacted]", live["text"])
                    self.assertEqual(captured["continuity"], "first_retained")
                    self.assertIn("private script line two", captured["text"])
                    self.assertNotIn("\n", captured["text"])
                    for control in ("\r", "\n", "\x1b", "\x85", "\u202e"):
                        self.assertNotIn(control, live["text"])

    async def test_slow_reply_never_overlaps_and_missed_poll_is_not_sent_immediately(self):
        sent_slow_reply = []
        overlap = []

        async def answer(socket, request, number):
            if number == 2:
                try:
                    overlap.append(await asyncio.wait_for(socket.recv(), 1.30))
                except asyncio.TimeoutError:
                    pass
                sent_slow_reply.append(asyncio.get_running_loop().time())
            await history(socket, request)
            if number == 3:
                await socket.close()

        async with observe_peer(answer) as (url, trace):
            code, out, err = await self.invoke("--url", url, "--observe", "--json")
        self.assertEqual(code, 3)
        self.assertEqual(overlap, [])
        self.assert_queries(trace, 3)
        first, second, third = trace.received_at
        self.assertGreaterEqual(second - first, 0.8)
        self.assertGreaterEqual(third - sent_slow_reply[0], 0.25)
        self.assert_safe_stderr(err)
        self.assert_events(out, START, gap("transport_lost", "terminate"))

    async def test_query_timeout_stops_without_reconnect_or_replacement_poll(self):
        for flags, exit_budget in (((), WAIT), (("--timeout", "0.15"), 3)):
            with self.subTest(flags=flags):
                arrived = asyncio.Event()

                async def answer(socket, request, number):
                    arrived.set()

                async with observe_peer(answer) as (url, trace):
                    async with self.process("--url", url, "--observe", "--json", *flags) as process:
                        await asyncio.wait_for(arrived.wait(), WAIT)
                        out, err = await asyncio.wait_for(process.communicate(), exit_budget)
                self.assertEqual(process.returncode, 3)
                self.assert_queries(trace, 1)
                self.assert_safe_stderr(err)
                self.assertIn(b"timed out", err)
                self.assert_events(out, gap("session_failed", "terminate"))

    async def test_failed_upgrade_stays_stderr_only_and_rpc_rejection_emits_terminal_gap(self):
        def reject_upgrade(connection, request):
            return connection.respond(HTTPStatus.UNAUTHORIZED, SECRET)

        async def unexpected_handler(socket):
            self.fail("authorization failure upgraded the WebSocket")

        async with moonraker(unexpected_handler, process_request=reject_upgrade) as url:
            code, out, err = await self.invoke("--url", url, "--observe", "--json")
        self.assertEqual((code, out), (4, b""))
        self.assert_safe_stderr(err)

        for rpc_code, expected_code in ((403, 4), (503, 3)):
            with self.subTest(rpc_code=rpc_code):
                async def answer(socket, request, number):
                    await reject(socket, request, rpc_code, SECRET)

                async with observe_peer(answer) as (url, trace):
                    code, out, err = await self.invoke(
                        "--url", url, "--observe", "--json", env={"MOONRAKER_API_KEY": SECRET},
                    )
                self.assertEqual(code, expected_code)
                self.assert_queries(trace, 1)
                self.assert_safe_stderr(err)
                self.assert_events(out, gap("session_failed", "terminate"))
                if rpc_code == 403:
                    self.assertEqual(err, b"klip: observation authorization rejected\n")
                else:
                    self.assertIn(b"503", err)

    async def test_rpc_error_detail_is_bounded_ascii_on_stderr_with_credential_masking(self):
        # Leave room for the complete mask, but only part of the original credential.
        detail = "History unavailable\n\x1b[31m\u202e\x85".ljust(244, ".") + SECRET + " tail" * 100
        for rpc_code, secret, message, display in (
            (500, SECRET, detail, b"500"),
            (10**300, SECRET, "History unavailable", b"out-of-range"),
            (987123456, "987123456", "History unavailable", b"[redacted]"),
        ):
            with self.subTest(display=display):
                async def answer(socket, request, number):
                    await reject(socket, request, rpc_code, message)

                async with observe_peer(answer) as (url, trace):
                    code, out, err = await self.invoke(
                        "--url", url, "--observe", "--json", env={"MOONRAKER_API_KEY": secret},
                    )
                self.assertEqual(code, 3)
                self.assert_queries(trace, 1)
                self.assert_events(out, gap("session_failed", "terminate"))
                self.assert_safe_stderr(err)
                self.assertEqual(err.count(b"\n"), 1)
                self.assertTrue(all(32 <= byte <= 126 for byte in err[:-1]))
                self.assertIn(b"Moonraker observation RPC " + display + b": ", err)
                self.assertIn(b"History unavailable", err)
                self.assertNotIn(secret.encode(), err)
                self.assertLess(len(err), 512)
                if rpc_code == 500:
                    for fragment in (rb"\n", rb"\u001b", rb"\u202e", rb"\u0085", b"[redacted]", b"..."):
                        self.assertIn(fragment, err)
                    self.assertNotIn(b"observer-test", err)
                    self.assertNotIn(b"tail", err)

    async def test_invalid_or_oversized_input_terminates_without_using_untrusted_text(self):
        for variant in (
            "bad-shape", "too-many-rows", "invalid-row", "invalid-broadcast", "oversized-frame",
            "matched-extreme-exponent", "matched-duplicate-member", "malformed-json",
        ):
            with self.subTest(variant=variant):
                async def answer(socket, request, number):
                    if variant == "bad-shape":
                        await respond(socket, request, {"gcode_store": SECRET})
                    elif variant == "too-many-rows":
                        await history(socket, request, *(row(SECRET, index) for index in range(129)))
                    elif variant == "invalid-row":
                        await history(socket, request, row(SECRET, float("nan")))
                    elif variant == "invalid-broadcast":
                        await socket.send(json.dumps({"jsonrpc": "2.0", "method": "notify_gcode_response",
                                                      "params": [SECRET, "extra"]}))
                    elif variant == "oversized-frame":
                        await socket.send(SECRET + "." * (2**20))
                    elif variant == "matched-extreme-exponent":
                        await raw_result(socket, request, '{"gcode_store":['
                                         '{"type":"command","time":1e9999999999999999999,"message":"hidden"}]}')
                    elif variant == "matched-duplicate-member":
                        await raw_result(socket, request, '{"gcode_store":['
                                         '{"type":"command","time":1,"message":"hidden","message":"duplicate"}]}')
                    else:
                        await socket.send(f'{{"jsonrpc":"2.0","id":{request["id"]},"result":[')

                async with observe_peer(answer) as (url, trace):
                    code, out, err = await self.invoke("--url", url, "--observe", "--show-text", "--json")
                self.assertEqual(code, 3)
                self.assert_queries(trace, 1)
                self.assert_safe_stderr(err)
                if variant == "oversized-frame":
                    self.assert_events(out, gap("transport_lost", "terminate"))
                else:
                    self.assert_events(out, gap("session_failed", "terminate"))

    async def test_fatal_history_failure_preserves_earlier_live_event_then_marks_termination(self):
        async def answer(socket, request, number):
            if number == 1:
                await history(socket, request)
                await notify(socket, SECRET)
                return
            await respond(socket, request, {"gcode_store": SECRET})

        async with observe_peer(answer) as (url, trace):
            code, out, err = await self.invoke("--url", url, "--observe", "--json")
        self.assertEqual(code, 3)
        self.assert_queries(trace, 2)
        self.assert_safe_stderr(err)
        self.assert_events(out, START, RESPONSE, gap("session_failed", "terminate"))

    async def test_closed_stdout_exits_with_output_failure_and_closes_socket(self):
        async def answer(socket, request, number):
            await history(socket, request)

        reader, writer = os.pipe()
        os.close(reader)
        try:
            async with observe_peer(answer) as (url, trace):
                code, out, err = await self.invoke("--url", url, "--observe", "--json", stdout=writer)
        finally:
            os.close(writer)
        self.assertEqual((code, out), (1, None))
        self.assert_queries(trace, 1)
        self.assert_safe_stderr(err)
        self.assertIn(b"stdout", err)

    async def test_disconnect_drains_admitted_events_when_reader_resumes(self):
        disconnected = asyncio.Event()

        async def answer(socket, request, number):
            await history(socket, request)
            await notify(socket, "admitted before disconnect")
            await socket.close()
            disconnected.set()

        with unread_full_pipe() as (reader, writer, filler_size):
            async with observe_peer(answer) as (url, trace):
                async with self.process("--url", url, "--observe", "--json", stdout=writer) as process:
                    writer.close()
                    # Keep stdout unread until the closing WebSocket handshake completes.
                    await asyncio.wait_for(disconnected.wait(), WAIT)
                    out = await asyncio.wait_for(asyncio.to_thread(reader.read), WAIT)
                    _, err = await asyncio.wait_for(process.communicate(), WAIT)
        self.assertEqual(process.returncode, 3)
        self.assert_queries(trace, 1)
        self.assert_safe_stderr(err)
        self.assertNotIn(b"stdout", err)
        self.assertEqual(out[:filler_size], b"x" * filler_size)
        self.assert_events(out[filler_size:], START, RESPONSE, gap("transport_lost", "terminate"))

    async def test_signals_can_exit_despite_unread_full_stdout_without_replay(self):
        for signum in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signum=signum), unread_full_pipe() as (_, writer, _):
                pending = asyncio.Event()

                async def answer(socket, request, number):
                    if number == 1:
                        await history(socket, request)
                        return
                    pending.set()

                async with observe_peer(answer) as (url, trace):
                    async with self.process("--url", url, "--observe", "--json", stdout=writer) as process:
                        await asyncio.wait_for(pending.wait(), WAIT)
                        process.send_signal(signum)
                        _, err = await asyncio.wait_for(process.communicate(), 3)
                self.assertEqual(process.returncode, 128 + signum)
                self.assert_queries(trace, 2)
                self.assertEqual(trace.close_codes, [1000])
                self.assertNotIn(b"Traceback", err)


START = {
    "type": "observation_start", "source": "klipipe", "mode": "best_effort",
    "poll_interval_s": 1, "history_limit": 128,
}
RESPONSE = {"type": "response_observed", "source": "moonraker.notify_gcode_response"}


def command(server_time, continuity="inferred"):
    return {
        "type": "command_observed", "source": "moonraker.gcode_store",
        "server_time": server_time, "continuity": continuity,
    }


def gap(reason, action="new_baseline"):
    return {
        "type": "observation_gap", "source": "klipipe", "reason": reason,
        "action": action, "missing": None,
    }
