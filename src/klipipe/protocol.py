import json
from decimal import Decimal, InvalidOperation

from .errors import ClientError, RpcError


def encode_request(request_id: int, method: str, params: dict) -> str:
    return json.dumps({
        "jsonrpc": "2.0", "id": request_id, "method": method, "params": params
    })


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate member")
        result[name] = value
    return result


def decode_message(frame: str | bytes, *, exact_floats: bool = False) -> dict:
    if not isinstance(frame, str):
        raise ClientError("expected a JSON-RPC text message")
    try:
        # Some status broadcasts contain NaN or Infinity. Values that affect
        # execution still need to pass the typed checks for IDs and replies.
        message = json.loads(
            frame, object_pairs_hook=_unique_object,
            parse_float=Decimal if exact_floats else None,
        )
    except (ValueError, RecursionError, InvalidOperation):
        raise ClientError("invalid JSON from Moonraker") from None
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise ClientError("invalid JSON-RPC envelope from Moonraker")
    return message


def response_id(message: dict) -> int | None:
    if "method" in message:
        if not isinstance(message["method"], str) or message.keys() & {"result", "error"}:
            raise ClientError("invalid JSON-RPC method message from Moonraker")
        # The peer can issue its own requests, even with the same ID as ours.
        return None
    identifier = message.get("id")
    if type(identifier) is int:
        return identifier
    if isinstance(identifier, str):
        return None
    if "id" in message and identifier is None and "error" in message and "result" not in message:
        return None  # An error that the peer could not correlate to a request.
    raise ClientError("missing or invalid JSON-RPC response ID")


def console_text(message: dict) -> str | None:
    if "id" in message or message.get("method") != "notify_gcode_response":
        return None
    params = message.get("params")
    if not isinstance(params, list) or len(params) != 1 or not isinstance(params[0], str):
        raise ClientError("invalid G-code console notification from Moonraker")
    return params[0]


def response_result(message: dict):
    has_result, has_error = "result" in message, "error" in message
    if has_result == has_error:
        raise ClientError("invalid JSON-RPC reply from Moonraker")
    if has_result:
        return message["result"]
    error = message["error"]
    if (not isinstance(error, dict) or type(error.get("code")) is not int
            or not isinstance(error.get("message"), str)):
        raise ClientError("invalid JSON-RPC error from Moonraker")
    raise RpcError(error["code"], error["message"])
