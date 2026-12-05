import json

from .errors import ClientError, RpcError


def encode_request(request_id: int, method: str, params: dict) -> str:
    return json.dumps({
        "jsonrpc": "2.0", "id": request_id, "method": method, "params": params
    })


def _reject_constant(value: str) -> None:
    raise ValueError(value)


def decode_message(frame: str | bytes) -> dict:
    if not isinstance(frame, str):
        raise ClientError("expected a JSON-RPC text message")
    try:
        message = json.loads(frame, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise ClientError("invalid JSON from Moonraker") from None
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise ClientError("invalid JSON-RPC envelope from Moonraker")
    return message


def console_text(message: dict) -> str | None:
    if not isinstance(message["method"], str) or message.keys() & {"id", "result", "error"}:
        raise ClientError("invalid JSON-RPC notification from Moonraker")
    if message["method"] != "notify_gcode_response":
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
