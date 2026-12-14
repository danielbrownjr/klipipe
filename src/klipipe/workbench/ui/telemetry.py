"""The generic PHASEGLASS deck, scopes and job detail."""

from collections.abc import Callable
from dataclasses import dataclass
from math import ceil

from .._model import MAX_SAMPLES, EntityKind, FieldState
from ..state import Snapshot
from .deck_layout import MIN_WIDE_DECK, DeckLayout, Rect, segments
from .graphs import braille, number, spark, target_row, thermal_range
from .screen import Screen, cells


_THERMAL_RANGE = (-273.15, 2_000)
_PRESENT = {FieldState.REPORTED, FieldState.DERIVED, FieldState.STALE}
_CURRENT = {FieldState.REPORTED, FieldState.DERIVED}


def connection_text(snapshot):
    return snapshot.connection.value.replace("_", " ")


def klippy_text(snapshot):
    return snapshot.klippy.value


def age_text(seconds):
    elapsed = number(seconds, 0, 2 * 10**12)
    if elapsed is None:
        return "—"
    if elapsed < 2:
        return "<2s"
    if elapsed >= 10_000:
        return "9999s+"
    return f"{int(elapsed)}s"


def _delay(snapshot, now):
    deadline = number(snapshot.retry_at_monotonic, -10**12, 10**12)
    if deadline is None:
        return None
    return max(0, ceil(deadline - now))


def _temperature(value):
    raw = number(value, *_THERMAL_RANGE)
    return None if raw is None else f"{raw:.1f}°C"


def _percent(value):
    raw = number(value, 0, 1)
    return None if raw is None else f"{100 * raw:.1f}%"


def _positive_integer(value, hi=10_000_000):
    raw = number(value, 0, hi)
    return None if raw is None else str(int(raw))


def _duration(value):
    raw = number(value, 0, 316_224_000)
    if raw is None:
        return None
    hours, rest = divmod(int(raw), 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}" if hours else f"{minutes:02}:{seconds:02}"


def _text(value):
    return value if type(value) is str and value else None


def _position(value):
    if type(value) is not tuple or not 4 <= len(value) <= 16:
        return None
    coords = [number(coord, -100_000_000, 100_000_000) for coord in value[:3]]
    return None if any(coord is None for coord in coords) else " ".join(
        f"{axis}{coord:.1f}" for axis, coord in zip("XYZ", coords)
    )


def field_text(field, formatter=_text):
    """Make nonreported field state readable even with no color."""
    state = field.state
    if state not in _PRESENT:
        return state.name
    shown = formatter(field.value)
    if shown is None:
        # A normalized empty string is still a reported value.
        shown = "—" if type(field.value) is str and not field.value else "MALFORMED"
    return shown if state is FieldState.REPORTED else f"{state.name} {shown}"


def _history(snapshot, entity):
    """Return one generation's samples, plus the count excluded at its boundary."""
    records = snapshot.histories.get(entity.object_id, ())[-MAX_SAMPLES:]
    if not records:
        return (), None, 0
    # The accepted store orders by inbound generation. Never join epochs, even
    # when a fresh generation has only one or no present thermal measurements.
    generation = records[-1].generation
    start = len(records) - 1
    while start > 0 and records[start - 1].generation == generation:
        start -= 1
    return tuple(number(sample.temperature, *_THERMAL_RANGE) for sample in records[start:]), generation, start


def _fixed_range(entity):
    # Instrument scales are viewing presets, not claimed operating limits.
    if entity.object_id == "heater_bed" or entity.kind is EntityKind.SENSOR:
        return -30, 120
    return -30, 300


def _scope(screen, snapshot, entity, y, x, h, w, *, now, autoscale, active):
    current = snapshot.field(entity.object_id, "temperature")
    target = snapshot.field(entity.object_id, "target")
    stale = current.state is FieldState.STALE
    tone = "accent" if active else ("live" if current.state in _CURRENT else "warn")
    screen.panel(y, x, h, w, entity.label, tone)
    width = w - 4
    current_label = field_text(current, _temperature)
    target_label = ("T " if screen.ascii else "↗ ") + field_text(target, _temperature)
    label_fits = cells(current_label) + cells(target_label) + 1 <= width
    screen.put(y + 1, x + 2, current_label, "type" if current.state in _CURRENT else "warn",
               width=width)
    if label_fits:
        screen.right(y + 1, x + w - 2, target_label, "target", x + 2)
    else:
        screen.put(y + 2, x + 2, target_label, "target", width=width)

    series, generation, earlier = _history(snapshot, entity)
    stale_trace = stale or (generation is not None and generation != snapshot.generation)
    target_value = number(target.value, *_THERMAL_RANGE) if target.state in _CURRENT and not stale_trace else None
    lo, hi = thermal_range(series, target_value) if autoscale else _fixed_range(entity)
    graph_y = y + (2 if label_fits else 3)
    rows = y + h - 2 - graph_y
    if rows > 0:
        if any(value is not None and lo <= value <= hi for value in series):
            reference = (rows - 1 - round((target_value - lo) / (hi - lo) * (rows - 1))
                         if screen.ascii and target_value is not None and lo <= target_value <= hi
                         else target_row(target_value, rows, lo, hi))
            for row, dots in enumerate(braille(series, width, rows, lo, hi, target_value, screen.ascii)):
                role = "dim" if stale_trace else ("target" if row == reference else "live")
                screen.put(graph_y + row, x + 2, dots, role, width)
        else:
            label = "OFF SCALE" if any(value is not None for value in series) else "NO SAMPLES"
            screen.put(graph_y + rows // 2, x + 2, label, "dim", width)

    footer = y + h - 2
    field_age = age_text(current.age(now))
    if stale_trace:
        boundary = f"G{generation.connection}.{generation.klippy}" if generation is not None else ""
        text = f"STALE {boundary} · {field_age}"
        screen.put(footer, x + 2, text, "warn", width)
        return
    scale = f"{lo:.0f}–{hi:.0f}°C"
    mode = f"{'AUTO' if autoscale else 'FIXED'} · {field_age}"
    if cells(scale) + cells(mode) + 1 > width:
        mode = field_age
    screen.put(footer, x + 2, scale, "dim", width)
    screen.right(footer, x + w - 2, mode, "dim", x + 3 + cells(scale))
    if earlier and width >= 34:
        label = f"{earlier} prior gen"
        if cells(scale) + cells(mode) + cells(label) + 4 <= width:
            screen.put(footer, x + 3 + cells(scale), label, "target")


def _fan(screen, snapshot, entity, y, x, h, w, *, now, active):
    screen.panel(y, x, h, w, entity.label, "accent" if active else "live")
    speed = snapshot.field(entity.object_id, "speed")
    rpm = snapshot.field(entity.object_id, "rpm")
    screen.put(y + 1, x + 2, f"FAN {field_text(speed, _percent)}", "type", width=w - 4)
    screen.put(y + 2, x + 2, f"RPM {field_text(rpm, _positive_integer)}", "type", width=w - 4)
    if h >= 5:
        screen.put(y + h - 2, x + 2, f"Field age {age_text(speed.age(now))}", "dim", width=w - 4)


def _draw_measurement(screen, snapshot, entity, y, x, h, w, *, now, autoscale, active):
    if entity.kind is EntityKind.FAN:
        _fan(screen, snapshot, entity, y, x, h, w, now=now, active=active)
    else:
        _scope(screen, snapshot, entity, y, x, h, w, now=now, autoscale=autoscale, active=active)


def _summary(screen, snapshot, entities, layout: DeckLayout, rect: Rect):
    for offset, object_id in enumerate(layout.summary_ids):
        entity = entities[object_id]
        is_fan = entity.kind is EntityKind.FAN
        field = snapshot.field(entity.object_id, "speed" if is_fan else "temperature")
        reading = field_text(field, _percent if is_fan else _temperature)
        label_width = max(8, rect.width - 8 - min(cells(reading), 18))
        selected = object_id == layout.selected_id
        mark = ">" if selected else " "
        y = rect.y + offset
        screen.put(y, rect.x + 1, f"{mark} {entity.label}", "accent" if selected else "dim", label_width)
        screen.right(y, rect.x + rect.width - 2, reading, "type", rect.x + label_width + 1)
    limited = " · LIMITED" if snapshot.capabilities and snapshot.capabilities.limited else ""
    index = layout.ordered_ids.index(layout.selected_id) + 1
    screen.put(rect.y + rect.height - 1, rect.x + 2,
               f"{index}/{len(layout.ordered_ids)} entities{limited}", "dim", rect.width - 4)


@dataclass(frozen=True, slots=True)
class PanelSpec:
    """Internal static panel composition contract. Empty capabilities are universal."""

    identifier: str
    required_any: tuple[str, ...]
    min_cols: int
    min_rows: int
    priority: int
    render: Callable


def _job_lines(snapshot):
    scale = snapshot.field("virtual_sdcard", "progress")
    display = snapshot.field("display_status", "progress")
    current = snapshot.field("print_stats", "info.current_layer")
    total = snapshot.field("print_stats", "info.total_layer")
    elapsed = snapshot.field("print_stats", "print_duration")
    return (
        ("State", field_text(snapshot.field("print_stats", "state"))),
        ("File", field_text(snapshot.field("print_stats", "filename"))),
        ("File progress", field_text(scale, _percent)),
        ("Display progress", field_text(display, _percent)),
        ("Layers", f"{field_text(current, _positive_integer)} / {field_text(total, _positive_integer)}"),
        ("Print duration", field_text(elapsed, _duration)),
        ("Total duration", field_text(snapshot.field("print_stats", "total_duration"), _duration)),
    )


def _link_lines(snapshot, now):
    retry = _delay(snapshot, now)
    return (
        ("Link", connection_text(snapshot)),
        ("Klippy", klippy_text(snapshot)),
        ("Frame age", age_text(snapshot.connection_age(now))),
        ("Retry", f"#{snapshot.retry_attempt} in {retry}s" if retry is not None else "—"),
        ("Commanded extruder", field_text(snapshot.field("toolhead", "extruder"))),
        ("Idle", field_text(snapshot.field("idle_timeout", "state"))),
        ("Position", field_text(snapshot.field("toolhead", "position"), _position)),
        ("Homed", field_text(snapshot.field("toolhead", "homed_axes"))),
        ("State message", field_text(snapshot.field("webhooks", "state_message"))),
    )


def _panel_lines(screen, y, x, h, w, title, lines):
    screen.panel(y, x, h, w, title, "accent")
    slots = h - 2
    if slots < 1:
        return
    width = w - 4
    for index, (label, value) in enumerate(lines[:slots], 1):
        screen.put(y + index, x + 2, f"{label} {value}", "type" if index == 1 else "dim", width)
    if len(lines) > slots and h >= 6:
        screen.right(y + h - 1, x + w - 2, " j details ", "accent", x + 2)


def _job_panel(screen, snapshot, now, y, x, h, w, activity):
    # The wide deck keeps the original filename-first panel. Detail view names
    # every source and can show the remaining values.
    lines = _job_lines(snapshot)
    screen.panel(y, x, h, w, "JOB / RUN", "accent")
    width = w - 4
    screen.put(y + 1, x + 2, lines[1][1], "type", width)
    progress = snapshot.field("virtual_sdcard", "progress")
    label = f"File {field_text(progress, _percent)}"
    bar_width = width - cells(label) - 3
    value = number(progress.value, 0, 1) if progress.state in _CURRENT else None
    if value is not None and bar_width >= 4:
        filled = round(bar_width * value)
        bar = ("#" if screen.ascii else "━") * filled + ("." if screen.ascii else "·") * (bar_width - filled)
        screen.put(y + 2, x + 2, bar, "live", bar_width)
        screen.right(y + 2, x + w - 2, label, "type", x + 2 + bar_width)
    else:
        screen.put(y + 2, x + 2, label, "dim", width)
    ordered = (lines[0], lines[5], lines[4], lines[3], lines[6])
    for offset, (title, shown) in enumerate(ordered[:max(0, h - 4)], 3):
        screen.put(y + offset, x + 2, f"{title} {shown}", "dim", width)
    if len(ordered) > h - 4:
        screen.right(y + h - 1, x + w - 2, " j details ", "accent", x + 2)


def _link_panel(screen, snapshot, now, y, x, h, w, activity):
    lines = _link_lines(snapshot, now)
    _panel_lines(screen, y, x, h, w, "LINK / KLIPPY", lines)


def _activity_panel(screen, snapshot, now, y, x, h, w, activity):
    if activity is not None:
        activity(screen, y, x, h, w)
    else:
        screen.panel(y, x, h, w, "OBSERVER / ACTIVITY")
        screen.put(y + 1, x + 2, f"{len(snapshot.events)} retained events", "dim", width=w - 4)


PANELS = (
    PanelSpec("job", ("print_stats", "virtual_sdcard", "display_status"), 20, 7, 10, _job_panel),
    PanelSpec("link", (), 20, 7, 20, _link_panel),
    PanelSpec("activity", (), 20, 7, 30, _activity_panel),
)


def select_panels(snapshot, columns, rows, *, registry=PANELS):
    """Fit each capability-based panel deterministically into a lower-band slot."""
    capabilities = snapshot.capabilities
    known = set(capabilities.status_objects) if capabilities is not None else set()
    return tuple(
        panel for panel in sorted(registry, key=lambda p: (p.priority, p.identifier))
        if panel.min_cols <= columns and panel.min_rows <= rows
        and (not panel.required_any or not known.isdisjoint(panel.required_any))
    )


def empty_deck_status(snapshot, now, rows):
    return _link_lines(snapshot, now)[:max(0, rows - 9)]


def _empty_deck(screen, snapshot, now, rows, columns, *, recovery):
    h, w = rows - 5, columns
    screen.panel(3, 0, h, w, "THERMAL / STATUS")
    if snapshot.entities:
        label = "All instruments hidden"
        screen.put(5, 2, recovery, "type", w - 4)
    elif snapshot.capabilities:
        label = "No generic telemetry discovered"
    else:
        label = "Waiting for telemetry discovery"
    screen.put(4, 2, label, "dim", w - 4)
    if snapshot.capabilities and snapshot.capabilities.limited:
        screen.right(3, w - 2, " LIMITED ", "warn", floor=23)
    for offset, (title, value) in enumerate(empty_deck_status(snapshot, now, rows), 6):
        screen.put(offset, 2, f"{title} {value}", "type", w - 4)


def _deck_header(screen, snapshot, layout, status):
    width = layout.geometry.columns
    page = ""
    if layout.geometry.lower_band is not None and layout.page_index is not None:
        first = layout.page_index * len(layout.panes)
        count = len(layout.ordered_ids)
        last = min(first + len(layout.panes), count)
        limited = " · LIMITED" if snapshot.capabilities and snapshot.capabilities.limited else ""
        page = f" {first + 1}–{last}/{count} entities{limited} "
    right_start = width - 1 - cells(page)
    screen.put(2, 1, f" {status} ", "target", width=right_start - 2)
    if page:
        screen.right(2, width - 1, page, "target", floor=right_start)


def draw_deck(screen: Screen, snapshot: Snapshot, *, now: float, layout: DeckLayout,
              layout_status: str, autoscale=True, activity=None):
    geometry = layout.geometry
    if geometry.grid is None:
        return
    _deck_header(screen, snapshot, layout, layout_status)
    if not layout.ordered_ids:
        _empty_deck(screen, snapshot, now, geometry.rows, geometry.columns, recovery="i Restore or reset")
        return

    entities = {entity.object_id: entity for entity in snapshot.entities}
    for pane in layout.panes:
        rect = pane.rect
        if pane.entity_id is not None:
            _draw_measurement(screen, snapshot, entities[pane.entity_id], rect.y, rect.x,
                              rect.height, rect.width, now=now, autoscale=autoscale,
                              active=pane.entity_id == layout.selected_id)
        else:
            screen.panel(rect.y, rect.x, rect.height, rect.width, "INSTRUMENTS")
            screen.put(rect.y + 1, rect.x + 2, "No more entities", "dim", rect.width - 4)
    if geometry.summary is not None:
        _summary(screen, snapshot, entities, layout, geometry.summary)
    if geometry.lower_band is not None:
        band = geometry.lower_band
        panels = select_panels(snapshot, (band.width - 2) // 3, band.height)[:3]
        for panel, (x, width) in zip(panels, segments(band.width, len(panels))):
            panel.render(screen, snapshot, now, band.y, band.x + x, band.height, width, activity)


def draw_scope(screen: Screen, snapshot: Snapshot, *, now: float, layout: DeckLayout, autoscale=True):
    geometry = layout.geometry
    if geometry.grid is None:
        return
    h, w = geometry.rows, geometry.columns
    if layout.selected_id is None:
        _empty_deck(screen, snapshot, now, h, w, recovery="d Deck to restore")
        return
    index = layout.ordered_ids.index(layout.selected_id)
    entity = next(entity for entity in snapshot.entities if entity.object_id == layout.selected_id)
    _draw_measurement(screen, snapshot, entity, 3, 0, h - 8, w, now=now,
                      autoscale=autoscale, active=True)
    units = "speed" if entity.kind is EntityKind.FAN else "temperature"
    field = snapshot.field(entity.object_id, units)
    limited = " · LIMITED" if snapshot.capabilities and snapshot.capabilities.limited else ""
    screen.put(h - 5, 2, f"SCOPE {index + 1}/{len(layout.ordered_ids)}{limited} · Field {age_text(field.age(now))}",
               "accent", w - 4)
    if entity.kind is not EntityKind.FAN:
        samples, generation, prior = _history(snapshot, entity)
        if prior or (generation is not None and generation != snapshot.generation):
            screen.put(h - 4, 2, f"{prior} earlier samples excluded · single generation", "dim", w - 4)
        elif field.state is FieldState.DERIVED:
            screen.put(h - 4, 2, f"Source {field.source}", "dim", w - 4)
        elif w >= 44 and samples:
            screen.put(h - 4, 2, spark(samples, min(30, w - 4), screen.ascii), "live")
    screen.put(h - 3, 2, "↑↓ instrument · s scale", "dim", w - 4)


def draw_job(screen: Screen, snapshot: Snapshot, *, now: float, offset=0):
    """Job and connection detail. Narrow pages use a bounded scroll offset."""
    if screen.w >= MIN_WIDE_DECK and screen.h >= 16:
        for (x, width), title, lines in zip(
            segments(screen.w, 2), ("JOB / RUN", "LINK / KLIPPY"),
            (_job_lines(snapshot), _link_lines(snapshot, now)),
        ):
            _panel_lines(screen, 3, x, screen.h - 5, width, title, lines)
        return
    all_lines = _job_lines(snapshot) + _link_lines(snapshot, now)
    rows = screen.h - 7
    offset = min(max(0, offset), max(0, len(all_lines) - rows))
    title = f"JOB / LINK {offset + 1}–{min(offset + rows, len(all_lines))}/{len(all_lines)}"
    _panel_lines(screen, 3, 0, screen.h - 5, screen.w, title, all_lines[offset:offset + rows])
