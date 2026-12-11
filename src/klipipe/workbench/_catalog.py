"""Immutable presentation state for the observer's read-only command catalog."""

from dataclasses import dataclass
from enum import Enum


class CatalogStatus(str, Enum):
    IDLE = "idle"
    LOADING = "loading"
    READY = "ready"
    UNAVAILABLE = "unavailable"
    TIMED_OUT = "timed_out"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class CatalogView:
    status: CatalogStatus = CatalogStatus.IDLE
    names: tuple[str, ...] = ()
    limited: bool = False
    expires_at: float | None = None
