class ClientError(Exception):
    """A transport or protocol failure with a safe diagnostic."""

    def __init__(self, message: str, *, exit_code: int = 3):
        super().__init__(message)
        self.exit_code = exit_code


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
        # Moonraker uses these errors when handing a request off to Klipper.
        # "Host not connected" is emitted before a write can occur.
        return self.code >= 500 and (self.code, str(self)) != (
            503, "Klippy Host not connected"
        )
