"""Terminal-independent missing-aware graph cells."""

import math


def spark(samples, width, ascii=False):
    levels = "._-:=+*#" if ascii else "▁▂▃▄▅▆▇█"
    series = list(samples)[-width:] if width > 0 else []
    values = [value for value in series if value is not None and math.isfinite(value)]
    if not values:
        return " " * width
    low, high = min(values), max(values)
    scale = (len(levels) - 1) / (high - low) if high > low else 0
    return "".join(" " if value is None or not math.isfinite(value)
                   else levels[int((value - low) * scale)] for value in series).rjust(width)


def braille(samples, width, rows, lo, hi, target=None, ascii=False):
    if width < 1 or rows < 1 or not hi > lo:
        return []
    x_scale, y_scale = (1, 1) if ascii else (2, 4)
    pixels_w, pixels_h = width * x_scale, rows * y_scale
    series = list(samples)[-pixels_w:]
    grid = [[0] * width for _ in range(rows)]
    dots = ((1, 8), (2, 16), (4, 32), (64, 128))

    def position(value):
        return pixels_h - 1 - round((value - lo) / (hi - lo) * (pixels_h - 1))

    def pixel(x, y, reference=False):
        if 0 <= y < pixels_h:
            cell = grid[y // y_scale]
            col = x // x_scale
            cell[col] |= (1 if reference else 2) if ascii else dots[y % 4][x % 2]

    if target is not None and math.isfinite(target):
        for x in range(0, pixels_w, x_scale * 2):
            pixel(x, position(target), True)
    last = None
    for offset, value in enumerate(series, pixels_w - len(series)):
        if value is None or not math.isfinite(value):
            last = None
            continue
        y = position(value)
        pixel(offset, y)
        if last is not None:
            for point in range(max(0, min(last, y) + 1), min(pixels_h, max(last, y))):
                pixel(offset, point)
        last = y
    return ["".join(" .*#" [cell] if ascii else chr(0x2800 + cell) if cell else " "
                    for cell in row) for row in grid]
