"""Bounded, missing-aware graph cells adapted from experiments/neon/graphs.py."""

from .._model import MAX_SAMPLES
from .screen import MAX_COLS, MAX_ROWS


# Wider than the normalized physical representability interval. Coordinates
# use only this finite working range, never unchecked peer numbers.
_GRAPH_BOUNDS = (-10_000, 10_000)


def number(value: object, low: float, high: float) -> int | float | None:
    return value if type(value) in (int, float) and low <= value <= high else None


def thermal_range(samples, target=None):
    values = [value for value in samples[-MAX_SAMPLES:]
              if number(value, *_GRAPH_BOUNDS) is not None]
    if number(target, *_GRAPH_BOUNDS) is not None:
        values.append(target)
    if not values:
        return -30, 300
    lo, hi = min(values), max(values)
    padding = max(2, (hi - lo) * .16)
    return lo - padding, hi + padding


def spark(samples, width, ascii=False):
    width = min(width, MAX_COLS)
    if width < 1:
        return ""
    levels = "._-:=+*#" if ascii else "▁▂▃▄▅▆▇█"
    readings = [number(value, *_GRAPH_BOUNDS) for value in samples[-min(width, MAX_SAMPLES):]]
    present = [value for value in readings if value is not None]
    if not present:
        return " " * width
    lo, hi = min(present), max(present)
    if hi == lo:
        return "".join(" " if value is None else levels[0] for value in readings).rjust(width)
    return "".join(
        " " if value is None else levels[round((value - lo) / (hi - lo) * (len(levels) - 1))]
        for value in readings
    ).rjust(width)


def braille(samples, width, rows, lo, hi, target=None, ascii=False):
    width, rows = min(width, MAX_COLS), min(rows, MAX_ROWS)
    lo, hi = number(lo, -20_000, 20_000), number(hi, -20_000, 20_000)
    if width < 1 or rows < 1 or lo is None or hi is None or lo >= hi:
        return []
    x_scale, y_scale = (1, 1) if ascii else (2, 4)
    pixels_w, pixels_h = width * x_scale, rows * y_scale
    readings = samples[-min(pixels_w, MAX_SAMPLES):]
    grid = [bytearray(width) for _ in range(rows)]
    dots = ((1, 8), (2, 16), (4, 32), (64, 128))

    def position(value):
        return pixels_h - 1 - round((value - lo) / (hi - lo) * (pixels_h - 1))

    def pixel(x, y, reference=False):
        col = x // x_scale
        grid[y // y_scale][col] |= (1 if reference else 2) if ascii else dots[y % 4][x % 2]

    if number(target, lo, hi) is not None:
        for x in range(0, pixels_w, x_scale * 2):
            pixel(x, position(target), True)
    last = None
    for x, value in enumerate(readings, pixels_w - len(readings)):
        if number(value, lo, hi) is None:
            last = None
            continue
        y = position(value)
        pixel(x, y)
        if last is not None:
            for step in range(min(last, y) + 1, max(last, y)):
                pixel(x, step)
        last = y
    if ascii:
        return ["".join(" .*#"[cell] for cell in row) for row in grid]
    return ["".join(chr(0x2800 + cell) if cell else " " for cell in row) for row in grid]


def target_row(target, rows, lo, hi):
    rows = min(rows, MAX_ROWS)
    lo, hi = number(lo, -20_000, 20_000), number(hi, -20_000, 20_000)
    if rows < 1 or lo is None or hi is None or lo >= hi or number(target, lo, hi) is None:
        return None
    # Match the sub-cell locations used by the four-dot Braille rows.
    return (4 * rows - 1 - round((target - lo) / (hi - lo) * (4 * rows - 1))) // 4
