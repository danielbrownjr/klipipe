"""Local PHASEGLASS profile keys derived without network lookups."""

from hashlib import sha256
from ipaddress import ip_address
import json
import re
from urllib.parse import unquote

from websockets.exceptions import InvalidURI
from websockets.uri import parse_uri


_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
_KEY = re.compile(r"local|named-[a-z0-9][a-z0-9_-]{0,47}|endpoint-[a-f0-9]{64}")
_MAX_ENDPOINT_LENGTH = 4096


def valid_profile_key(key) -> bool:
    return isinstance(key, str) and _KEY.fullmatch(key) is not None


def profile_key(url: str, name: str | None = None, *, secret: str = "") -> str | None:
    """Return the selected key or None if an endpoint cannot safely identify a profile."""
    if name is not None:
        if not _NAME.fullmatch(name) or (secret and secret.lower() in name.lower()):
            raise ValueError("--profile requires 1–48 ASCII letters, digits, underscores or hyphens "
                             "and must start with a letter or digit")
        return "named-" + name.lower()

    if len(url) > _MAX_ENDPOINT_LENGTH or any(mark in url for mark in "?#"):
        return None
    try:
        uri = parse_uri(url)
    except (InvalidURI, ValueError):
        return None
    if uri.user_info is not None or not 1 <= uri.port <= 65535:
        return None
    host = uri.host
    path = uri.resource_name
    if secret and (any(secret.lower() in value.lower() for value in (host, unquote(host)))
                   or secret in path or secret in unquote(path)):
        return None
    try:
        host = str(ip_address(host))
    except ValueError:
        pass  # The WebSocket parser already normalized the hostname.
    if not uri.secure and uri.port == 7125 and path == "/websocket" and host in (
        "localhost", "127.0.0.1", "::1",
    ):
        return "local"

    scheme = "wss" if uri.secure else "ws"
    address = json.dumps((scheme, host, uri.port, path), separators=(",", ":")).encode("ascii")
    return "endpoint-" + sha256(address).hexdigest()
