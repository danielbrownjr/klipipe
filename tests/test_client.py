import asyncio
import errno
import socket
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from klipipe.client import Moonraker
from klipipe.errors import RpcError

from .mock_moonraker import moonraker, notify, receive, reject, respond


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_ipv4_fallback_when_ipv6_stalls_or_is_unavailable(self):
        loop = asyncio.get_running_loop()
        original_connect = loop._connect_sock

        async def handler(peer):
            await respond(peer, await receive(peer))

        async with moonraker(handler) as url:
            port = urlsplit(url).port
            addresses = [
                (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("::1", port, 0, 0)),
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port)),
            ]
            url = f"ws://mock.invalid:{port}/websocket"
            for ipv6_outcome in ("stall", "unavailable"):
                attempts = []

                async def connect(exceptions, addr_info, local_addr_infos=None):
                    family = addr_info[0]
                    attempts.append(family)
                    if family == socket.AF_INET6:
                        if ipv6_outcome == "unavailable":
                            raise OSError(errno.EAFNOSUPPORT, "IPv6 unavailable")
                        await asyncio.Future()  # The IPv4 winner cancels the stalled attempt.
                    return await original_connect(exceptions, addr_info, local_addr_infos)

                # Inject before socket creation. The host can report IPv6 support
                # even when the current environment cannot create an IPv6 socket.
                with self.subTest(ipv6_outcome=ipv6_outcome), patch.object(
                    loop, "getaddrinfo", return_value=addresses,
                ), patch.object(loop, "_connect_sock", side_effect=connect):
                    async with Moonraker(url, {}, 2, lambda _: None) as client:
                        result = await client.call(1, "printer.gcode.script", {"script": "STATUS"}, 2)
                    self.assertEqual(result, "ok")
                    self.assertEqual(attempts, [socket.AF_INET6, socket.AF_INET])

    async def test_console_and_id_correlated_completion(self):
        seen = []
        submitted = []

        async def handler(socket):
            request = await receive(socket)
            submitted.append(request)
            await notify(socket, "// unrelated console message")
            await respond(socket, {"id": 5}, result="wrong request")
            await notify(socket, "// position")
            await respond(socket, request)

        async with moonraker(handler) as url:
            async with Moonraker(url, {}, 2, seen.append) as client:
                result = await client.call(1, "printer.gcode.script", {"script": "GET_POSITION"}, 2)
        self.assertEqual(result, "ok")
        self.assertEqual(seen, ["// unrelated console message", "// position"])
        self.assertEqual(submitted, [{
            "jsonrpc": "2.0", "id": 1, "method": "printer.gcode.script",
            "params": {"script": "GET_POSITION"},
        }])

    async def test_rpc_error(self):
        async def handler(socket):
            await reject(socket, await receive(socket), 400, "Must home axis first")

        async with moonraker(handler) as url:
            async with Moonraker(url, {}, 2, lambda _: None) as client:
                with self.assertRaisesRegex(RpcError, "Must home axis first") as error:
                    await client.call(1, "printer.gcode.script", {"script": "STATUS"}, 2)
        self.assertEqual(error.exception.code, 400)
