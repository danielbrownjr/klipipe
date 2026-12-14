"""Load an explicitly selected local pair for the read-only workbench."""

from os import PathLike

from ..snapshot import Comparison, compare_details, read_snapshot
from .normalize import safe_text


class AfterimageError(ValueError):
    """A bounded, presentation-safe failure to load a comparison."""


def load_afterimage(
    before_path: str | PathLike[str], after_path: str | PathLike[str],
) -> Comparison:
    """Read two selected regular snapshot files using the classic limits."""
    snapshots = []
    for side, path in (("Before", before_path), ("After", after_path)):
        try:
            snapshots.append(read_snapshot(path))
        except OSError:
            raise AfterimageError(f"Could not read {side.lower()} snapshot") from None
        except ValueError as exc:
            # Parser errors describe fixed schema fields, not path or peer data.
            raise AfterimageError(safe_text(f"{side} snapshot: {exc}", limit=96)) from None
    return compare_details(*snapshots)
