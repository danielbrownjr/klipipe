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
        self.show_console = True
        self.stop_console_at_reply = False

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
                    if self.show_console and line is not None:
                        self.on_console(line)
                    continue

                # Moonraker uses numeric IDs. A different ID cannot complete our request.
                response_id = message.get("id")
                if type(response_id) is not int:
                    raise ClientError("missing or invalid JSON-RPC response ID")
                if self.pending is not None:
                    request_id, reply = self.pending
                    if request_id == response_id and not reply.done():
                        if self.stop_console_at_reply:
                            self.show_console = False
                        reply.set_result(message)
        except ConnectionClosed:
            raise ClientError("Moonraker closed the WebSocket") from None

    async def call(self, request_id: int, method: str, params: dict, timeout: float,
                   *, stop_console_at_reply: bool = False):
        if self.reader.done():
            self.reader.result()
        if self.pending is not None:
            raise RuntimeError("only one Moonraker RPC may be outstanding")
        request = encode_request(request_id, method, params)
        reply = asyncio.get_running_loop().create_future()
        self.pending = (request_id, reply)
        self.stop_console_at_reply = stop_console_at_reply
        exchange = asyncio.create_task(self._exchange(request, reply))
        try:
            done, _ = await asyncio.wait((exchange,), timeout=timeout)
            if not done:
                raise ClientError("Moonraker RPC timed out")
            return response_result(exchange.result())
        except ConnectionClosed:
            raise ClientError("Moonraker closed the WebSocket", may_have_sent=True) from None
        except ClientError as exc:
            exc.may_have_sent = True
            raise
        finally:
            self.pending = None
            reply.cancel()
            if exchange.done():
                if not exchange.cancelled():
                    exchange.exception()
            else:
                exchange.cancel()
                await asyncio.gather(exchange, return_exceptions=True)

    async def _exchange(self, request: str, reply: asyncio.Future) -> dict:
        await self.socket.send(request)
        await asyncio.wait((reply, self.reader), return_when=asyncio.FIRST_COMPLETED)
        if reply.done():
            return reply.result()
        return self.reader.result()
