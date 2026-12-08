class ClientError(Exception):
    """A transport or protocol failure with a safe diagnostic."""

    def __init__(self, message: str, *, exit_code: int = 3, may_have_sent: bool = False):
        super().__init__(message)
        self.exit_code = exit_code
        self.may_have_sent = may_have_sent


class TransportClosed(ClientError):
    """An established WebSocket is no longer available."""


class OutputError(ClientError):
    """The local stdout stream is unavailable."""

    def __init__(self, message: str):
        super().__init__(message, exit_code=1)


class RpcError(Exception):
    """A Moonraker error matched to the current request ID."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code

    @property
    def unauthorized(self) -> bool:
        return self.code in (401, 403) or (
            self.code == -32602 and str(self) == "Unauthorized"
        )

    @property
    def execution_unknown(self) -> bool:
        if self.rejected_before_dispatch:
            return False
        return self.code >= 500 or self.code == -32603 or -32099 <= self.code <= -32000

    @property
    def rejected_before_dispatch(self) -> bool:
        # Moonraker uses these errors when handing a request off to Klipper.
        # "Host not connected" is emitted before a write can occur.
        return self.unauthorized or (self.code, str(self)) == (503, "Klippy Host not connected")
