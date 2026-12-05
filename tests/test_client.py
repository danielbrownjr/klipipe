import asyncio
import socket
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from klipipe.client import Moonraker
from klipipe.errors import RpcError

from .mock_moonraker import moonraker, notify, receive, reject, respond


class ClientTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(socket.has_ipv6, "requires IPv6 socket support")
    async def test_stalled_ipv6_does_not_prevent_ipv4_connection(self):
        loop = asyncio.get_running_loop()
        original_connect = loop.sock_connect
        attempts = []

        async def handler(peer):
            await respond(peer, await receive(peer))

        async def connect(sock, address):
            attempts.append(sock.family)
            if sock.family == socket.AF_INET6:
                await asyncio.Future()
            else:
                await original_connect(sock, address)

        async with moonraker(handler) as url:
            port = urlsplit(url).port
            addresses = [
                (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("::1", port, 0, 0)),
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port)),
            ]
            with patch.object(loop, "getaddrinfo", return_value=addresses), patch.object(
                loop, "sock_connect", side_effect=connect,
            ):
                url = f"ws://mock.invalid:{port}/websocket"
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
