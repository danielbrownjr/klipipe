import asyncio
import logging
from collections.abc import Callable

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus, InvalidURI

from .errors import ClientError
from .protocol import console_text, decode_message, encode_request, response_result


class DirectConnection(connect):
    """Keep G-code and authentication headers on the configured endpoint."""

    def process_redirect(self, exc: Exception) -> Exception:
        return exc


class Moonraker:
    def __init__(self, url: str, headers: dict[str, str], connect_timeout: float,
                 on_console: Callable[[str], None]):
        # The transport can log handshake headers at DEBUG level.
        logger = logging.Logger("klipipe.transport")
        logger.addHandler(logging.NullHandler())
        self.connection = DirectConnection(
            url, additional_headers=headers, open_timeout=connect_timeout,
            close_timeout=1, proxy=None, logger=logger,
        )
        self.on_console = on_console
        self.pending: tuple[int, asyncio.Future] | None = None

    async def __aenter__(self):
        try:
            self.socket = await self.connection
        except InvalidStatus as exc:
            status = exc.response.status_code
            if status in (401, 403):
                raise ClientError(f"authentication rejected (HTTP {status})", exit_code=4) from None
            raise ClientError(f"WebSocket upgrade rejected (HTTP {status})") from None
        except asyncio.TimeoutError:
            raise ClientError("connection timed out") from None
        except (OSError, InvalidHandshake, InvalidURI):
            raise ClientError("could not open the Moonraker WebSocket") from None
        self.reader = asyncio.create_task(self._read())
        return self

    async def __aexit__(self, *exc):
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)
        await self.socket.close()

    async def _read(self):
        try:
            while True:
                message = decode_message(await self.socket.recv())
                if "method" in message:
                    line = console_text(message)
                    if line is not None:
                        self.on_console(line)
                    continue

                # Moonraker uses numeric IDs. A different ID cannot complete our request.
                response_id = message.get("id")
                if type(response_id) is not int:
                    raise ClientError("missing or invalid JSON-RPC response ID")
                if self.pending is not None:
                    request_id, reply = self.pending
                    if request_id == response_id and not reply.done():
                        reply.set_result(message)
        except ConnectionClosed:
            raise ClientError("Moonraker closed the WebSocket") from None

    async def call(self, request_id: int, method: str, params: dict, timeout: float):
        if self.reader.done():
            self.reader.result()
        if self.pending is not None:
            raise RuntimeError("only one Moonraker RPC may be outstanding")
        reply = asyncio.get_running_loop().create_future()
        self.pending = (request_id, reply)
        try:
            message = await asyncio.wait_for(
                self._exchange(encode_request(request_id, method, params), reply), timeout
            )
            return response_result(message)
        except asyncio.TimeoutError:
            raise ClientError("Moonraker RPC timed out") from None
        except ConnectionClosed:
            raise ClientError("Moonraker closed the WebSocket") from None
        finally:
            self.pending = None
            reply.cancel()

    async def _exchange(self, request: str, reply: asyncio.Future) -> dict:
        await self.socket.send(request)
        await asyncio.wait((reply, self.reader), return_when=asyncio.FIRST_COMPLETED)
        if reply.done():
            return reply.result()
        return self.reader.result()
