import asyncio
import json
import os
import signal
import sys
import tempfile
import unittest
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path

from websockets.exceptions import ConnectionClosed

from .mock_moonraker import moonraker, notify, receive, reject, respond


WAIT = 10
FIELDS = ("absolute_coordinates", "absolute_extrude", "speed_factor", "extrude_factor")
MODES = {
    "absolute_coordinates": True,
    "absolute_extrude": False,
    "speed_factor": 0.95,
    "extrude_factor": 1,
}
REQUEST = {
    "jsonrpc": "2.0",
    "method": "printer.objects.query",
    "params": {"objects": {"gcode_move": list(FIELDS)}},
}
SECRET = "afterimage-mock-private-value"
NO_NETWORK = """
import runpy
import sys

def offline_only(event, args):
    if event.startswith("socket."):
        raise AssertionError("comparison tried to use a socket")

sys.addaudithook(offline_only)
sys.argv.pop(0)
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def local_snapshot():
    return {
        "schema_version": 1,
        "preset": "modes",
        "captured_at": "2026-01-02T03:04:05Z",
        "fields": {name: {"available": True, "value": value} for name, value in MODES.items()},
    }


def status_result(values):
    return {"eventtime": 7.5, "status": {"gcode_move": values}}


@asynccontextmanager
async def snapshot_peer(answer):
    requests = []

    async def handler(socket):
        try:
            request = await receive(socket)
            requests.append(request)
            await answer(socket, request)
            async for frame in socket:
                requests.append(json.loads(frame))
        except ConnectionClosed:
            pass

    async with moonraker(handler) as url:
        yield url, requests


class AfterimageCliTests(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def process(self, *args, env=None, offline=False, stdin=asyncio.subprocess.DEVNULL):
        klip = Path(sys.executable).parent / "klip"
        command = (sys.executable, "-c", NO_NETWORK, klip) if offline else (klip,)
        environment = os.environ.copy()
        for key in ("MOONRAKER_API_KEY", "MOONRAKER_ACCESS_TOKEN", "PYTHONPATH"):
            environment.pop(key, None)
        environment.update(env or {})
        process = await asyncio.create_subprocess_exec(
            *command, *args, stdin=stdin, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=environment,
        )
        try:
            yield process
        finally:
            if process.returncode is None:
                process.kill()
                await asyncio.wait_for(process.communicate(), WAIT)

    async def invoke(self, *args, **kwargs):
        async with self.process(*args, **kwargs) as process:
            out, err = await asyncio.wait_for(process.communicate(), WAIT)
        return process.returncode, out, err

    def assert_one_query(self, requests):
        self.assertEqual(len(requests), 1, requests)
        request = requests[0]
        self.assertIs(type(request.get("id")), int)
        self.assertEqual({key: value for key, value in request.items() if key != "id"}, REQUEST)

    def snapshot_fields(self, raw):
        document = json.loads(raw)
        self.assertEqual(set(document), {"schema_version", "preset", "captured_at", "fields"})
        self.assertIs(type(document["schema_version"]), int)
        self.assertEqual((document["schema_version"], document["preset"]), (1, "modes"))
        captured_at = document["captured_at"]
        self.assertTrue(captured_at.endswith("Z"), captured_at)
        captured = datetime.fromisoformat(captured_at[:-1] + "+00:00")
        self.assertEqual(tuple(document["fields"]), FIELDS)
        return captured, document["fields"]

    async def test_snapshot_projects_one_authenticated_query_without_reading_stdin(self):
        arrived = asyncio.Event()
        auth = []

        async def answer(socket, request):
            auth.append(socket.request.headers.get("X-Api-Key"))
            arrived.set()
            await notify(socket, f"private console {SECRET}")
            await socket.send(
                '{"jsonrpc":"2.0","method":"notify_status_update","params":[{"factor":NaN},7.5]}'
            )
            await respond(socket, {"id": request["id"] + 1}, status_result({"speed_factor": 7}))
            result = status_result({**MODES, "raw_data": SECRET})
            result["status"]["other_object"] = {"metadata": SECRET}
            result["peer"] = SECRET
            await respond(socket, request, result)

        started = datetime.now(timezone.utc).replace(microsecond=0)
        async with snapshot_peer(answer) as (url, requests):
            async with self.process(
                "--url", url, "--mobile", "--snapshot", "modes", stdin=asyncio.subprocess.PIPE,
                env={"MOONRAKER_API_KEY": SECRET},
            ) as process:
                # Observe the query while the stdin pipe is still open.
                await asyncio.wait_for(arrived.wait(), WAIT)
                out, err = await asyncio.wait_for(process.communicate(), WAIT)
        self.assertEqual((process.returncode, err, auth), (0, b"", [SECRET]))
        self.assert_one_query(requests)
        self.assertNotIn(SECRET.encode(), out)
        self.assertNotIn(url.encode(), out)
        captured, fields = self.snapshot_fields(out)
        self.assertLessEqual(started, captured)
        self.assertLessEqual(captured, datetime.now(timezone.utc))
        self.assertEqual(fields, local_snapshot()["fields"])
        self.assertIs(fields["absolute_coordinates"]["value"], True)
        self.assertIs(fields["absolute_extrude"]["value"], False)
        self.assertIn(type(fields["extrude_factor"]["value"]), (int, float))

    async def test_snapshot_reports_unsafe_numeric_types_and_missing_fields_as_unavailable(self):
        unavailable = {name: {"available": False} for name in FIELDS}
        scenarios = (
            (
                status_result({"absolute_coordinates": 1, "speed_factor": float("nan"),
                               "extrude_factor": False}),
                unavailable,
            ),
            (
                status_result({"absolute_extrude": True, "speed_factor": float("inf"),
                               "extrude_factor": float("-inf")}),
                unavailable | {"absolute_extrude": {"available": True, "value": True}},
            ),
            ({"status": {"another_object": {}}}, unavailable),
        )
        for result, expected in scenarios:
            with self.subTest(result=result):
                async def answer(socket, request):
                    await respond(socket, request, result)

                async with snapshot_peer(answer) as (url, requests):
                    code, out, err = await self.invoke("--url", url, "--snapshot", "modes")
                self.assertEqual((code, err), (0, b""))
                self.assert_one_query(requests)
                _, fields = self.snapshot_fields(out)
                self.assertEqual(fields, expected)

    async def test_snapshot_rejects_malformed_query_replies_without_emitting_a_document(self):
        for reply in (None, SECRET, {"peer": SECRET}, {"status": SECRET}, status_result(SECRET)):
            with self.subTest(reply=reply):
                async def answer(socket, request):
                    if reply is None:
                        await socket.send(json.dumps({"id": request["id"], "result": SECRET}))
                    else:
                        await respond(socket, request, reply)

                async with snapshot_peer(answer) as (url, requests):
                    code, out, err = await self.invoke("--url", url, "--snapshot", "modes")
                self.assertEqual((code, out), (3, b""))
                self.assert_one_query(requests)
                self.assert_safe_diagnostic(err)

    def assert_safe_diagnostic(self, stderr):
        self.assertTrue(stderr.startswith(b"klip: "), stderr)
        self.assertNotIn(SECRET.encode(), stderr)
        self.assertNotIn(b"Traceback", stderr)

    async def test_snapshot_keeps_rpc_authorization_rejections_generic(self):
        for rpc_code, message in ((-32602, "Unauthorized"), (403, f"private detail {SECRET}")):
            with self.subTest(rpc_code=rpc_code):
                async def answer(socket, request):
                    await reject(socket, request, rpc_code, message)

                async with snapshot_peer(answer) as (url, requests):
                    code, out, err = await self.invoke(
                        "--url", url, "--snapshot", "modes", env={"MOONRAKER_API_KEY": SECRET},
                    )
                self.assertEqual((code, out, err), (4, b"", b"klip: snapshot authorization rejected\n"))
                self.assert_one_query(requests)

    async def test_snapshot_prints_useful_rpc_code_and_ascii_safe_diagnostic(self):
        secret = 'rpc-private-"quote"\\path'
        message = f"Printer object unavailable {secret}\n\x1b[31m\x85\u202e\u2028"

        async def answer(socket, request):
            await reject(socket, request, -32601, message)

        async with snapshot_peer(answer) as (url, requests):
            code, out, err = await self.invoke(
                "--url", url, "--snapshot", "modes", env={"MOONRAKER_API_KEY": secret},
            )
        self.assertEqual((code, out), (3, b""))
        self.assert_one_query(requests)
        self.assert_safe_diagnostic(err)
        for part in (
            b"-32601", b"Printer object unavailable", b"[redacted]",
            rb"\n", rb"\u001b", rb"\u0085", rb"\u202e", rb"\u2028",
        ):
            self.assertIn(part, err)
        self.assertNotIn(b"rpc-private", err)
        self.assertEqual(err.count(b"\n"), 1)
        self.assertTrue(all(32 <= byte <= 126 for byte in err[:-1]))

    async def test_snapshot_masks_credentials_spanning_the_rpc_message_clip_point(self):
        # Start the whole secret 12 characters before the 256-character excerpt ends.
        message = "Klipper rejected query. ".ljust(244, "x") + SECRET + "\x1b" * 1024 + "tail omitted"

        async def answer(socket, request):
            await reject(socket, request, 503, message)

        async with snapshot_peer(answer) as (url, requests):
            code, out, err = await self.invoke(
                "--url", url, "--snapshot", "modes", env={"MOONRAKER_ACCESS_TOKEN": SECRET},
            )
        self.assertEqual((code, out), (3, b""))
        self.assert_one_query(requests)
        self.assert_safe_diagnostic(err)
        self.assertIn(b"503", err)
        self.assertIn(b"Klipper rejected query.", err)
        self.assertIn(b"[redacted]", err)
        self.assertIn(b"...", err)
        self.assertNotIn(b"afterimage", err)
        self.assertNotIn(b"tail omitted", err)
        self.assertLess(len(err), 512)

    async def test_snapshot_keeps_rpc_code_display_bounded_and_masks_matching_credentials(self):
        for rpc_code, secret, display in (
            (987123456, "987123456", b"[redacted]"),
            (int("8" * 300), SECRET, b"out-of-range"),
        ):
            with self.subTest(display=display):
                async def answer(socket, request):
                    await reject(socket, request, rpc_code, "Printer status query failed")

                async with snapshot_peer(answer) as (url, requests):
                    code, out, err = await self.invoke(
                        "--url", url, "--snapshot", "modes", env={"MOONRAKER_API_KEY": secret},
                    )
                self.assertEqual((code, out), (3, b""))
                self.assert_one_query(requests)
                self.assert_safe_diagnostic(err)
                self.assertIn(display, err)
                self.assertIn(b"Printer status query failed", err)
                self.assertNotIn(secret.encode(), err)
                self.assertLess(len(err), 128)

    async def test_snapshot_does_not_expose_http_upgrade_body_or_send_requests(self):
        upgrades = []

        def reject_upgrade(connection, request):
            upgrades.append(request.headers.get("Authorization"))
            return connection.respond(HTTPStatus.UNAUTHORIZED, SECRET)

        async def handler(socket):
            upgrades.append("unexpected websocket")

        async with moonraker(handler, process_request=reject_upgrade) as url:
            code, out, err = await self.invoke(
                "--url", url, "--snapshot", "modes", env={"MOONRAKER_ACCESS_TOKEN": SECRET},
            )
        self.assertEqual((code, out, upgrades), (4, b"", [f"Bearer {SECRET}"]))
        self.assert_safe_diagnostic(err)

    async def test_snapshot_handles_disconnect_without_exposing_peer_reason(self):
        async def answer(socket, request):
            await socket.close(1011, SECRET)

        async with snapshot_peer(answer) as (url, requests):
            code, out, err = await self.invoke("--url", url, "--snapshot", "modes")
        self.assertEqual((code, out), (3, b""))
        self.assert_one_query(requests)
        self.assert_safe_diagnostic(err)

    async def test_snapshot_deadlines_terminate_without_resubmitting(self):
        arrived = asyncio.Event()

        async def stall(socket, request):
            arrived.set()
            await socket.wait_closed()

        for flags, exit_budget in (((), WAIT), (("--timeout", "0.25"), 3)):
            with self.subTest(flags=flags):
                arrived.clear()
                async with snapshot_peer(stall) as (url, requests):
                    async with self.process("--url", url, "--snapshot", "modes", *flags) as process:
                        await asyncio.wait_for(arrived.wait(), WAIT)
                        out, err = await asyncio.wait_for(process.communicate(), exit_budget)
                self.assertEqual((process.returncode, out), (3, b""))
                self.assert_one_query(requests)
                self.assert_safe_diagnostic(err)
                self.assertIn(b"timed out", err)

    async def test_snapshot_interrupt_closes_pending_capture_without_emitting_stdout(self):
        arrived = asyncio.Event()
        closures = []

        async def answer(socket, request):
            arrived.set()
            await socket.wait_closed()
            closures.append(socket.close_code)

        async with snapshot_peer(answer) as (url, requests):
            async with self.process("--url", url, "--snapshot", "modes") as process:
                await asyncio.wait_for(arrived.wait(), WAIT)
                process.send_signal(signal.SIGINT)
                out, err = await asyncio.wait_for(process.communicate(), WAIT)
        self.assertEqual((process.returncode, out, closures), (130, b"", [1000]))
        self.assert_one_query(requests)
        self.assertNotIn(b"Traceback", err)

    async def test_compare_runs_offline_despite_invalid_connection_and_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            before = Path(directory, "before.json")
            after = Path(directory, "after.json")
            baseline = local_snapshot()
            before.write_text(json.dumps(baseline), encoding="utf-8")
            for expected in (0, 10, 11):
                with self.subTest(status=expected):
                    changed = local_snapshot()
                    changed["captured_at"] = "2026-01-02T03:14:05Z"
                    if expected:
                        changed["fields"]["speed_factor"]["value"] = 0.5
                    if expected == 11:
                        changed["fields"]["extrude_factor"] = {"available": False}
                    after.write_text(json.dumps(changed), encoding="utf-8")
                    code, out, err = await self.invoke(
                        "--compare", before, after, "--host", "invalid host!", "--url", "invalid URL",
                        offline=True, env={"MOONRAKER_API_KEY": SECRET, "MOONRAKER_ACCESS_TOKEN": SECRET},
                    )
                    self.assertEqual((code, err), (expected, b""))
                    self.assertTrue(out)
                    if expected:
                        row = next((line for line in out.splitlines() if b"speed_factor" in line), b"")
                        self.assertIn(b"0.95", row)
                        self.assertIn(b"0.5", row)
                    if expected == 11:
                        self.assertIn(b"extrude_factor", out)
                    self.assertNotIn(SECRET.encode(), out)

    async def test_compare_distinguishes_invalid_documents_from_local_io_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            before = Path(directory, "before.json")
            after = Path(directory, "after.json")
            before.write_text(json.dumps(local_snapshot()), encoding="utf-8")

            code, out, err = await self.invoke("--compare", before, after, offline=True)
            self.assertEqual((code, out), (1, b""))
            self.assert_safe_diagnostic(err)

            for invalid in (
                b'{ "preset":',
                b"\xff",
                json.dumps(local_snapshot() | {"schema_version": 2}).encode(),
            ):
                with self.subTest(invalid=invalid):
                    after.write_bytes(invalid)
                    code, out, err = await self.invoke("--compare", before, after, offline=True)
                    self.assertEqual((code, out), (2, b""))
                    self.assert_safe_diagnostic(err)

    async def test_conflicting_afterimage_flags_are_rejected_before_network(self):
        upgraded = []

        async def unexpected_connection(socket):
            upgraded.append(socket.request.path)

        async with moonraker(unexpected_connection) as url:
            for args in (
                ("--snapshot", "other"),
                ("--snapshot", "modes", "STATUS"),
                ("--snapshot", "modes", "--follow"),
                ("--snapshot", "modes", "--interactive"),
                ("--snapshot", "modes", "--compare", "a.json", "b.json"),
                ("--snapshot", "modes", "--json"),
                ("--compare", "a.json", "b.json", "STATUS"),
                ("--compare", "a.json", "b.json", "--interactive"),
                ("--compare", "a.json", "b.json", "--json"),
            ):
                with self.subTest(args=args):
                    code, out, err = await self.invoke("--url", url, *args)
                    self.assertEqual((code, out), (2, b""))
                    self.assertIn(b"error:", err)
        self.assertEqual(upgraded, [])
