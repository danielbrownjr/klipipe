import ipaddress
import math
import os
import re
from argparse import ArgumentTypeError
from urllib.parse import urlsplit

from websockets.exceptions import InvalidURI
from websockets.uri import parse_uri


def positive_timeout(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        raise ArgumentTypeError("expected a positive number of seconds") from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise ArgumentTypeError("expected a finite, positive number of seconds")
    return seconds


def endpoint(host: str | None, port: int | None, url: str | None) -> str:
    if url is not None:
        if host is not None or port is not None:
            raise ValueError("--url cannot be combined with --host or --port")
        try:
            if any(char.isspace() or ord(char) < 32 for char in url):
                raise ValueError
            parts = urlsplit(url)
            uri = parse_uri(url)
            if parts.username is not None or any(mark in url for mark in "?#"):
                raise ValueError
            if not 1 <= uri.port <= 65535:
                raise ValueError
        except (ValueError, InvalidURI):
            raise ValueError("--url must be a ws:// or wss:// endpoint without credentials, query, or fragment") from None
        return url

    host = "127.0.0.1" if host is None else host
    port = 7125 if port is None else port
    if not 1 <= port <= 65535:
        raise ValueError("--port must be between 1 and 65535")
    if ":" in host:
        try:
            address = host[1:-1] if host.startswith("[") and host.endswith("]") else host
            if "%" in address:
                raise ValueError
            host = f"[{ipaddress.IPv6Address(address)}]"
        except ValueError:
            raise ValueError("--host must be a hostname or IP address") from None
    elif not re.fullmatch(r"[A-Za-z0-9_.-]+", host):
        raise ValueError("--host must be a hostname or IP address")
    return f"ws://{host}:{port}/websocket"


def auth_headers() -> tuple[dict[str, str], str]:
    api_key = os.environ.get("MOONRAKER_API_KEY", "")
    token = os.environ.get("MOONRAKER_ACCESS_TOKEN", "")
    if api_key and token:
        raise ValueError("set only one of MOONRAKER_API_KEY and MOONRAKER_ACCESS_TOKEN")
    secret = api_key or token
    if any(not 33 <= ord(char) <= 126 for char in secret):
        raise ValueError("authentication credentials must contain only visible ASCII characters")
    if api_key:
        return {"X-Api-Key": api_key}, secret
    if token:
        return {"Authorization": f"Bearer {token}"}, secret
    return {}, ""


def is_cleartext_remote(url: str) -> bool:
    uri = parse_uri(url)
    if uri.secure:
        return False
    try:
        return not ipaddress.ip_address(uri.host).is_loopback
    except ValueError:
        return True
