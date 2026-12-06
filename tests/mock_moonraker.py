import json
from contextlib import asynccontextmanager

from websockets.asyncio.server import serve


@asynccontextmanager
async def moonraker(handler, **kwargs):
    async with serve(handler, "127.0.0.1", 0, **kwargs) as server:
        host, port = server.sockets[0].getsockname()
        yield f"ws://{host}:{port}/websocket"


async def receive(socket):
    return json.loads(await socket.recv())


async def respond(socket, request, result="ok"):
    await socket.send(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}))


async def reject(socket, request, code, message):
    await socket.send(json.dumps({
        "jsonrpc": "2.0", "id": request["id"], "error": {"code": code, "message": message}
    }))


async def notify(socket, text):
    await socket.send(json.dumps({
        "jsonrpc": "2.0", "method": "notify_gcode_response", "params": [text]
    }))
