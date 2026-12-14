"""Pure preferences, cell geometry, and paging for PHASEGLASS decks."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import Enum
from itertools import islice
from typing import TYPE_CHECKING

from .._model import MAX_ENTITIES, EntityKind, valid_object_id
from .._viewport import MAX_COLS, MAX_ROWS, MIN_COLS, MIN_ROWS

if TYPE_CHECKING:
    from ..state import Entity


MIN_WIDE_DECK = 68
MIN_WIDE_ROWS = 20
_HEADER_ROWS = 3
_FOOTER_ROWS = 2
_MAX_GRID_COLUMNS = 3
_MAX_GRID_ROWS = 2
_MIN_STACKED_SCOPE_ROWS = 8
# Three lower panels, each with a 19-cell title, two pads, and four box cells.
_MIN_STACKED_COLS = 3 * 25 + 2


@dataclass(frozen=True, slots=True)
class Grid:
    columns: int
    rows: int

    def __post_init__(self):
        if (type(self.columns) is not int or not 1 <= self.columns <= _MAX_GRID_COLUMNS
                or type(self.rows) is not int or not 1 <= self.rows <= _MAX_GRID_ROWS):
            raise ValueError("deck grid requires 1 to 3 columns and 1 to 2 rows")


AUTO_GRID = Grid(3, 2)
_COMPACT_GRID = Grid(1, 1)


def _check_identity(object_id: str) -> None:
    if type(object_id) is not str or not valid_object_id(object_id):
        raise ValueError("invalid deck object identity")


def _preference_ids(values: Iterable[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise ValueError("deck identity preferences require a collection")
    ids = tuple(islice(values, MAX_ENTITIES + 1))
    if len(ids) > MAX_ENTITIES:
        raise ValueError("too many deck object identities")
    for object_id in ids:
        _check_identity(object_id)
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate deck object identity")
    return ids


@dataclass(frozen=True, slots=True)
class LayoutPreferences:
    """The requested arrangement. A missing grid selects automatic geometry."""

    grid: Grid | None = None
    order: tuple[str, ...] = ()
    pinned: tuple[str, ...] = ()
    hidden: tuple[str, ...] = ()

    def __post_init__(self):
        if self.grid is not None and not isinstance(self.grid, Grid):
            raise ValueError("a preferred deck grid must be a Grid or None")
        order = _preference_ids(self.order)
        pinned = _preference_ids(self.pinned)
        hidden = _preference_ids(self.hidden)
        if len(set(order).union(pinned, hidden)) > MAX_ENTITIES:
            raise ValueError("too many distinct deck preferences")
        object.__setattr__(self, "order", order)
        object.__setattr__(self, "pinned", pinned)
        object.__setattr__(self, "hidden", hidden)


@dataclass(frozen=True, slots=True)
class Rect:
    """A rectangle in terminal cells with an exclusive lower and right edge."""

    y: int
    x: int
    height: int
    width: int


class FallbackReason(Enum):
    BELOW_MINIMUM = "below_minimum"
    COMPACT = "compact"
    REDUCED_GRID = "reduced_grid"


@dataclass(frozen=True, slots=True)
class DeckGeometry:
    columns: int
    rows: int
    grid: Grid | None
    scopes: tuple[Rect, ...] = ()
    lower_band: Rect | None = None
    summary: Rect | None = None
    fallback: FallbackReason | None = None


@dataclass(frozen=True, slots=True)
class Pane:
    rect: Rect
    entity_id: str | None


@dataclass(frozen=True, slots=True)
class DeckLayout:
    geometry: DeckGeometry
    ordered_ids: tuple[str, ...]
    selected_id: str | None
    page_index: int | None
    page_count: int
    panes: tuple[Pane, ...]
    summary_ids: tuple[str, ...]


def compact_scope_height(rows: int) -> int:
    return max(6, rows - 11)


def lower_band_height(rows: int) -> int:
    return max(7, min(14, (rows - 4) // 3))


def segments(total: int, count: int) -> Iterator[tuple[int, int]]:
    """Split an axis evenly, with one cell between neighboring segments."""
    unit, spare = divmod(total - count + 1, count)
    start = 0
    for index in range(count):
        size = unit + (index < spare)
        yield start, size
        start += size + 1


def resolve_geometry(columns: int, rows: int, preferred: Grid | None = None) -> DeckGeometry:
    """Fit deck panes between the workbench chrome and the existing lower band."""
    if type(columns) is not int or columns < 0 or type(rows) is not int or rows < 0:
        raise ValueError("viewport dimensions must be nonnegative integers")
    if preferred is not None and not isinstance(preferred, Grid):
        raise ValueError("a preferred deck grid must be a Grid or None")
    columns, rows = min(columns, MAX_COLS), min(rows, MAX_ROWS)
    if columns < MIN_COLS or rows < MIN_ROWS:
        return DeckGeometry(columns, rows, None, fallback=FallbackReason.BELOW_MINIMUM)

    body_height = rows - _HEADER_ROWS - _FOOTER_ROWS
    if columns < MIN_WIDE_DECK or rows < MIN_WIDE_ROWS:
        scope_height = compact_scope_height(rows)
        scope = Rect(_HEADER_ROWS, 0, scope_height, columns)
        summary = Rect(_HEADER_ROWS + scope_height, 0, body_height - scope_height, columns)
        return DeckGeometry(columns, rows, _COMPACT_GRID, (scope,), summary=summary,
                            fallback=FallbackReason.COMPACT)

    grid = AUTO_GRID if preferred is None else preferred
    lower_height = lower_band_height(rows)
    scope_height = body_height - lower_height
    fallback = None
    if grid.rows == 2 and (columns < _MIN_STACKED_COLS or scope_height < 2 * _MIN_STACKED_SCOPE_ROWS + 1):
        grid = Grid(grid.columns, 1)
        fallback = FallbackReason.REDUCED_GRID

    column_segments = tuple(segments(columns, grid.columns))
    scopes = tuple(
        Rect(_HEADER_ROWS + y, x, height, width)
        for y, height in segments(scope_height, grid.rows)
        for x, width in column_segments
    )
    lower_band = Rect(_HEADER_ROWS + scope_height, 0, lower_height, columns)
    return DeckGeometry(columns, rows, grid, scopes, lower_band, fallback=fallback)


def _ordinary_order(explicit, admitted):
    defaults = sorted(admitted, key=lambda object_id: (admitted[object_id] is EntityKind.FAN, object_id))
    return tuple(dict.fromkeys((*explicit, *defaults)))


def instrument_order(preferences: LayoutPreferences, entities: Iterable[Entity]) -> tuple[str, ...]:
    """Ordinary order for editing, including hidden or missing preferences."""
    admitted = {entity.object_id: entity.kind for entity in entities}
    ordinary = _ordinary_order(preferences.order, admitted)
    return tuple(dict.fromkeys((*ordinary, *sorted(preferences.hidden))))


def _ordered_ids(preferences: LayoutPreferences, entities: Iterable[Entity]) -> tuple[str, ...]:
    admitted = {}
    for entity in islice(entities, MAX_ENTITIES + 1):
        object_id = entity.object_id
        _check_identity(object_id)
        if object_id in admitted or len(admitted) == MAX_ENTITIES:
            raise ValueError("deck requires at most 32 distinct admitted entities")
        admitted[object_id] = entity.kind

    for object_id in preferences.hidden:
        admitted.pop(object_id, None)
    pinned = tuple(object_id for object_id in preferences.pinned
                   if object_id in admitted and admitted[object_id] is not EntityKind.FAN)
    candidates = (*pinned, *_ordinary_order(preferences.order, admitted))
    return tuple(dict.fromkeys(object_id for object_id in candidates if object_id in admitted))


def resolve_deck(preferences: LayoutPreferences, columns: int, rows: int,
                 entities: Iterable[Entity], selected_id: str | None = None) -> DeckLayout:
    """Assign one page of admitted IDs without modifying the preferences."""
    if selected_id is not None:
        _check_identity(selected_id)
    geometry = resolve_geometry(columns, rows, preferences.grid)
    ordered = _ordered_ids(preferences, entities)
    index = ordered.index(selected_id) if selected_id is not None and selected_id in ordered else 0
    selected = ordered[index] if ordered else None
    capacity = len(geometry.scopes)
    page_index, page_count = None, 0
    page_ids = summary_ids = ()
    if capacity and ordered:
        page_index = index // capacity
        page_count = (len(ordered) + capacity - 1) // capacity
        start = page_index * capacity
        page_ids = ordered[start:start + capacity]
        if geometry.summary is not None:
            per_page = geometry.summary.height - 1
            start = index // per_page * per_page
            summary_ids = ordered[start:start + per_page]
    panes = tuple(Pane(rect, page_ids[index] if index < len(page_ids) else None)
                  for index, rect in enumerate(geometry.scopes))
    return DeckLayout(geometry, ordered, selected, page_index, page_count, panes, summary_ids)
