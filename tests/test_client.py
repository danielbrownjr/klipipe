import unittest

from klipipe.client import Moonraker
from klipipe.errors import RpcError

from .mock_moonraker import moonraker, notify, receive, reject, respond


class ClientTests(unittest.IsolatedAsyncioTestCase):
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
