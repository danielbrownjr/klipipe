import asyncio
import logging
from collections.abc import Callable

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus, InvalidURI
from websockets.frames import CloseCode

from .errors import ClientError, TransportClosed
from .protocol import console_text, decode_message, encode_request, response_id, response_result

MAX_MESSAGE_BYTES = 2**20


def closed_error(exc: ConnectionClosed, *, may_have_sent: bool = False) -> TransportClosed:
    if exc.sent is not None and not exc.rcvd_then_sent:
        if exc.sent.code == CloseCode.MESSAGE_TOO_BIG:
            message = f"incoming Moonraker WebSocket message exceeded {MAX_MESSAGE_BYTES} bytes"
        elif (exc.sent.code == CloseCode.INTERNAL_ERROR
              and exc.sent.reason == "keepalive ping timeout"):
            message = "client closed the Moonraker WebSocket after a keepalive ping timeout"
        else:
            message = f"client closed the Moonraker WebSocket (code {int(exc.sent.code)})"
    elif exc.rcvd is not None:
        message = "Moonraker peer closed the WebSocket"
    else:
        message = "Moonraker WebSocket connection ended without a close frame"
    return TransportClosed(message, may_have_sent=may_have_sent)


class DirectConnection(connect):
    """Keep G-code and authentication headers on the configured endpoint."""

    def process_redirect(self, exc: Exception) -> Exception:
        return exc


class Moonraker:
    def __init__(self, url: str, headers: dict[str, str], connect_timeout: float,
                 on_console: Callable[[str], None] | None, *, exact_reply_floats: bool = False):
        # The transport can log handshake headers at DEBUG level.
        logger = logging.Logger("klipipe.transport")
        logger.addHandler(logging.NullHandler())
        self.connection = DirectConnection(
            url, additional_headers=headers, open_timeout=connect_timeout,
            close_timeout=1, max_size=MAX_MESSAGE_BYTES, proxy=None, compression=None,
            happy_eyeballs_delay=0.25, logger=logger,
        )
        self.on_console = on_console
        self.on_notification: Callable[[str], None] | None = None
        self.exact_reply_floats = exact_reply_floats
        self.pending: tuple[int, asyncio.Future, Callable[[object], None] | None] | None = None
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
                frame = await self.socket.recv()
                message = decode_message(frame)
                identifier = response_id(message)
                if self.pending is not None:
                    request_id, reply, on_result = self.pending
                    if request_id == identifier and not reply.done():
                        if self.exact_reply_floats and "result" in message and "error" not in message:
                            # Notifications and rejected RPCs keep ordinary decoding.
                            # Release the first object before decoding this history reply exactly.
                            del message
                            message = decode_message(frame, exact_floats=True)
                        if self.stop_console_at_reply:
                            self.show_console = False
                        if on_result is not None:
                            # Process before later console frames already buffered by recv().
                            on_result(response_result(message))
                        reply.set_result(message)
                        continue
                if (self.on_notification is not None and "id" not in message
                        and "method" in message):
                    self.on_notification(message["method"])
                if self.show_console and self.on_console is not None:
                    line = console_text(message)
                    if line is not None:
                        self.on_console(line)
        except ConnectionClosed as exc:
            raise closed_error(exc) from None

    async def call(self, request_id: int, method: str, params: dict, timeout: float | None,
                   *, stop_console_at_reply: bool = False,
                   on_result: Callable[[object], None] | None = None,
                   read_deadline: float | None = None):
        if self.reader.done():
            self.reader.result()
        if self.pending is not None:
            raise RuntimeError("only one Moonraker RPC may be outstanding")
        loop = asyncio.get_running_loop()
        if read_deadline is not None and loop.time() >= read_deadline:
            raise ClientError("Moonraker RPC timed out")
        request = encode_request(request_id, method, params)
        reply = loop.create_future()
        self.pending = (request_id, reply, on_result)
        self.stop_console_at_reply = stop_console_at_reply
        exchange = asyncio.create_task(self._exchange(request, reply, read_deadline))
        try:
            if read_deadline is not None:
                timeout = max(0.0, read_deadline - loop.time())
            done, _ = await asyncio.wait((exchange,), timeout=timeout)
            if read_deadline is not None and loop.time() >= read_deadline:
                raise ClientError("Moonraker RPC timed out")
            if reply.done():
                return response_result(reply.result())
            if not done:
                raise ClientError("Moonraker RPC timed out")
            return response_result(exchange.result())
        except ConnectionClosed as exc:
            raise closed_error(exc, may_have_sent=read_deadline is None) from None
        except ClientError as exc:
            # A read failure must not mark a shared reader error as evidence
            # that a later explicit script was dispatched.
            if read_deadline is None:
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

    async def _exchange(self, request: str, reply: asyncio.Future, read_deadline: float | None) -> dict:
        if read_deadline is not None and asyncio.get_running_loop().time() >= read_deadline:
            raise ClientError("Moonraker RPC timed out")
        await self.socket.send(request)
        await asyncio.wait((reply, self.reader), return_when=asyncio.FIRST_COMPLETED)
        if reply.done():
            return reply.result()
        return self.reader.result()
