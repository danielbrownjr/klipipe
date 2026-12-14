import asyncio
import json
import unittest
from decimal import Decimal
from itertools import count
from ssl import SSLCertVerificationError
from unittest.mock import patch

from klipipe.client import Moonraker, TLSCertificateRejected
from klipipe.errors import ClientError, RpcError

from .mock_moonraker import moonraker, notify, receive, reject, respond


class WorkbenchNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_parameter_and_classic_callbacks_follow_wire_order(self):
        delivered = []
        samples = count(1.25)
        status = [{"extruder": {"temperature": 23}}, 3.5]

        async def handler(peer):
            request = await receive(peer)
            for fields in (
                {"method": "notify_status_update", "params": status},
                {"method": "notify_klippy_shutdown"},
                {"method": "notify_status_update", "id": request["id"], "params": status},
                {"id": 9, "result": "wrong reply"},
            ):
                await peer.send(json.dumps({"jsonrpc": "2.0", **fields}))
            await notify(peer, "synthetic console")
            await respond(peer, request, {"websocket_id": 4})
            await peer.wait_closed()

        async with moonraker(handler) as url:
            async with Moonraker(
                url, {}, 2, lambda text: delivered.append(("console", text)),
                on_notification_params=lambda *args: delivered.append(("parameters", *args)),
                on_frame=lambda stamp: delivered.append(("frame", stamp)),
                clock=lambda: next(samples),
            ) as client:
                client.on_notification = lambda method: delivered.append(("classic", method))
                result = await client.call(
                    1, "server.websocket.id", {}, 2,
                    on_result=lambda value: delivered.append(("result", value)),
                )

        self.assertEqual(result, {"websocket_id": 4})
        self.assertEqual(delivered, [
            ("frame", 1.25),
            ("classic", "notify_status_update"),
            ("parameters", "notify_status_update", status, 1.25),
            ("frame", 2.25),
            ("classic", "notify_klippy_shutdown"),
            ("parameters", "notify_klippy_shutdown", None, 2.25),
            ("frame", 3.25),
            ("frame", 4.25),
            ("frame", 5.25),
            ("classic", "notify_gcode_response"),
            ("parameters", "notify_gcode_response", ["synthetic console"], 5.25),
            ("console", "synthetic console"),
            ("frame", 6.25),
            ("result", {"websocket_id": 4}),
        ])

    async def test_invalid_envelope_cannot_reach_workbench_callbacks(self):
        delivered = []

        async def handler(peer):
            await peer.send('{"jsonrpc":"2.0","method":123,"params":[]}')
            await peer.wait_closed()

        async with moonraker(handler) as url:
            async with Moonraker(
                url, {}, 2, None, on_notification_params=lambda *args: delivered.append(args),
                on_frame=delivered.append,
            ) as client:
                with self.assertRaisesRegex(ClientError, "invalid JSON-RPC method message"):
                    await client.reader
        self.assertEqual(delivered, [])

    async def test_ordered_read_receipt_and_exact_floats_apply_to_matching_success_only(self):
        delivered = []
        loop = asyncio.get_running_loop()

        async def handler(peer):
            request = await receive(peer)
            # An exponent outside Decimal's range on an unrelated reply must not
            # affect the outstanding read's exact-number decoder.
            await peer.send('{"jsonrpc":"2.0","id":99,"result":1e999999999999999999999999999999}')
            await peer.send(f'{{"jsonrpc":"2.0","id":{request["id"]},"result":1.234567890123456789}}')
            await peer.send('{"jsonrpc":"2.0","method":"notify_status_update","params":[{},1.5]}')
            await reject(peer, await receive(peer), 503, "synthetic rejection")
            await respond(peer, await receive(peer), 2.5)
            await peer.wait_closed()

        async with moonraker(handler) as url:
            timestamps = count(2.5)
            async with Moonraker(
                url, {}, 2, None, clock=lambda: next(timestamps),
                on_notification_params=lambda *args: delivered.append(("notification", *args)),
            ) as client:
                def record(value, stamp):
                    delivered.append(("result", value, stamp))

                precise = await client.call(
                    1, "server.gcode_store", {"count": 128}, None,
                    read_deadline=loop.time() + 2, on_read_result=record, exact_reply_floats=True,
                )
                with self.assertRaises(RpcError):
                    await client.call(
                        2, "printer.objects.query", {}, None,
                        read_deadline=loop.time() + 2, on_read_result=record,
                    )
                ordinary = await client.call(
                    3, "server.info", {}, None, read_deadline=loop.time() + 2, on_read_result=record,
                )

        self.assertEqual(precise, Decimal("1.234567890123456789"))
        self.assertIs(type(ordinary), float)
        self.assertEqual(delivered, [
            ("result", precise, 3.5),
            ("notification", "notify_status_update", [{}, 1.5], 4.5),
            ("result", ordinary, 6.5),
        ])

    async def test_ordered_read_cannot_publish_at_the_absolute_deadline(self):
        delivered = []
        loop = asyncio.get_running_loop()
        real_clock = loop.time
        expired = False
        boundary_reads = 0
        deadline = real_clock() + 2

        def clock():
            nonlocal boundary_reads
            if not expired:
                return real_clock()
            boundary_reads += 1
            # The reader sees the boundary exactly. Let the loop wake its
            # timeout timer on the following turn instead of freezing the clock.
            return deadline if boundary_reads == 1 else deadline + .01

        def receive_at_deadline(_stamp):
            nonlocal expired
            expired = True

        async def handler(peer):
            await respond(peer, await receive(peer), {"websocket_id": 9})
            await peer.wait_closed()

        async with moonraker(handler) as url:
            async with Moonraker(url, {}, 2, None, on_frame=receive_at_deadline) as client:
                with patch.object(loop, "time", clock):
                    with self.assertRaisesRegex(ClientError, "RPC timed out"):
                        await client.call(
                            1, "server.websocket.id", {}, None, read_deadline=deadline,
                            on_read_result=lambda *args: delivered.append(args),
                        )

        self.assertTrue(expired, "test peer did not deliver the matching frame")
        self.assertEqual(delivered, [])

    async def test_timely_reply_retains_its_disposition_if_caller_resumes_late(self):
        loop = asyncio.get_running_loop()
        real_clock = loop.time
        real_wait = asyncio.wait

        for denied in (False, True):
            with self.subTest(denied=denied):
                caller_late = False
                deadline = real_clock() + 2
                published = []

                async def handler(peer):
                    request = await receive(peer)
                    if denied:
                        await reject(peer, request, 403, "Unauthorized")
                    else:
                        await respond(peer, request, {"websocket_id": 14})
                    await peer.wait_closed()

                async def wait_then_resume(*args, **kwargs):
                    nonlocal caller_late
                    result = await real_wait(*args, **kwargs)
                    if "timeout" in kwargs:
                        caller_late = True
                    return result

                async with moonraker(handler) as url:
                    async with Moonraker(url, {}, 2, None) as client:
                        with (patch.object(loop, "time", lambda: deadline if caller_late else real_clock()),
                              patch("asyncio.wait", wait_then_resume)):
                            call = client.call(1, "server.websocket.id", {}, None, read_deadline=deadline,
                                               on_read_result=lambda value, _stamp: published.append(value))
                            if denied:
                                with self.assertRaises(RpcError) as rejection:
                                    await call
                                self.assertTrue(rejection.exception.unauthorized)
                            else:
                                self.assertEqual(await call, {"websocket_id": 14})
                self.assertTrue(caller_late)
                self.assertEqual(published, [] if denied else [{"websocket_id": 14}])

    async def test_ordered_read_rejects_unbounded_deadline_before_sending(self):
        async def handler(peer):
            await peer.wait_closed()

        async with moonraker(handler) as url:
            async with Moonraker(url, {}, 2, None) as client:
                with patch.object(client.socket, "send") as send:
                    for deadline in (None, float("inf"), float("nan")):
                        with self.subTest(deadline=deadline):
                            with self.assertRaisesRegex(ValueError, "finite absolute deadline"):
                                await client.call(
                                    1, "server.info", {}, None, read_deadline=deadline,
                                    on_read_result=lambda *_: None,
                                )
                    send.assert_not_called()

    async def test_malformed_matching_read_reply_fails_reader(self):
        delivered = []

        async def handler(peer):
            request = await receive(peer)
            await peer.send(json.dumps({
                "jsonrpc": "2.0", "id": request["id"], "error": {"code": "wrong type"},
            }))
            await peer.wait_closed()

        async with moonraker(handler) as url:
            async with Moonraker(url, {}, 2, None) as client:
                with self.assertRaisesRegex(ClientError, "invalid JSON-RPC error"):
                    await client.call(
                        1, "server.info", {}, None, read_deadline=asyncio.get_running_loop().time() + 2,
                        on_read_result=lambda *args: delivered.append(args),
                    )
                self.assertTrue(client.reader.done())
        self.assertEqual(delivered, [])

    async def test_certificate_rejection_keeps_the_safe_classic_diagnostic(self):
        async def rejected():
            raise SSLCertVerificationError("untrusted peer certificate detail")

        client = Moonraker("wss://127.0.0.1:1", {}, 2, None)
        client.connection = rejected()
        with self.assertRaises(TLSCertificateRejected) as failure:
            await client.__aenter__()
        self.assertEqual(str(failure.exception), "could not open the Moonraker WebSocket")
        self.assertEqual(failure.exception.exit_code, 3)
