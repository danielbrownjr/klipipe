"""The generic PHASEGLASS deck, scopes and job detail."""

from collections.abc import Callable
from dataclasses import dataclass
from math import ceil

from .._model import MAX_ENTITIES, MAX_SAMPLES, ConnectionState, EntityKind, FieldState
from ..state import Snapshot
from .graphs import braille, number, spark, target_row, thermal_range
from .screen import Screen, cells


MIN_WIDE_DECK = 68
_WIDE_SCOPES = 3
_THERMAL_RANGE = (-273.15, 2_000)
_PRESENT = {FieldState.REPORTED, FieldState.DERIVED, FieldState.STALE}
_CURRENT = {FieldState.REPORTED, FieldState.DERIVED}


def thermal_entities(snapshot):
    return tuple(entity for entity in snapshot.entities[:MAX_ENTITIES] if entity.kind is not EntityKind.FAN)


def deck_entities(snapshot):
    """Thermal scopes first, then fans. Preserve discovery order within each."""
    return thermal_entities(snapshot) + tuple(
        entity for entity in snapshot.entities[:MAX_ENTITIES] if entity.kind is EntityKind.FAN
    )


def _compact_scope_height(height):
    return max(6, height - 11)


def _summary_page(entities, selected, rows):
    per_page = max(1, rows - 1)
    start = selected // per_page * per_page
    return start, entities[start:start + per_page]


def visible_deck_entities(width, height, entities, selected):
    """Return the measurements and thermal histories drawn by the current deck page."""
    if not entities:
        return (), ()
    if width < MIN_WIDE_DECK or height < 20:
        _, readings = _summary_page(entities, selected, height - _compact_scope_height(height) - 5)
        scopes = entities[selected:selected + 1]
    else:
        first = selected // _WIDE_SCOPES * _WIDE_SCOPES
        scopes = readings = entities[first:first + _WIDE_SCOPES]
    return readings, tuple(row for row in scopes if row.kind is not EntityKind.FAN)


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


def _summary(screen, snapshot, entities, selected, y, rows):
    if rows <= 0:
        return
    start, visible = _summary_page(entities, selected, rows)
    for offset, entity in enumerate(visible):
        is_fan = entity.kind is EntityKind.FAN
        field = snapshot.field(entity.object_id, "speed" if is_fan else "temperature")
        reading = field_text(field, _percent if is_fan else _temperature)
        label_width = max(8, screen.w - 8 - min(cells(reading), 18))
        mark = ">" if start + offset == selected else " "
        screen.put(y + offset, 1, f"{mark} {entity.label}", "accent" if mark == ">" else "dim", label_width)
        screen.right(y + offset, screen.w - 2, reading, "type", label_width + 1)
    limited = " · LIMITED" if snapshot.capabilities and snapshot.capabilities.limited else ""
    screen.put(y + rows - 1, 2, f"{selected + 1}/{len(entities)} entities{limited}", "dim", screen.w - 4)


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


def _segment(total, count):
    unit, spare = divmod(total - count + 1, count)
    start = 0
    for index in range(count):
        width = unit + (index < spare)
        yield start, width
        start += width + 1


def _empty_deck(screen, snapshot, now):
    h, w = screen.h - 5, screen.w
    screen.panel(3, 0, h, w, "THERMAL / STATUS")
    label = "No generic telemetry discovered" if snapshot.capabilities else "Waiting for telemetry discovery"
    screen.put(4, 2, label, "dim", w - 4)
    if snapshot.capabilities and snapshot.capabilities.limited:
        screen.right(3, w - 2, " LIMITED ", "warn", floor=23)
    for offset, (title, value) in enumerate(_link_lines(snapshot, now)[:max(0, h - 4)], 6):
        screen.put(offset, 2, f"{title} {value}", "type", w - 4)


def draw_deck(screen: Screen, snapshot: Snapshot, *, now: float, channel=0, autoscale=True, activity=None):
    entities = deck_entities(snapshot)
    if not entities:
        _empty_deck(screen, snapshot, now)
        return
    selected = channel % len(entities)
    w, h = screen.w, screen.h
    if w < MIN_WIDE_DECK or h < 20:
        scope_h = _compact_scope_height(h)
        _draw_measurement(screen, snapshot, entities[selected], 3, 0, scope_h, w,
                          now=now, autoscale=autoscale, active=True)
        y = 3 + scope_h
        _summary(screen, snapshot, entities, selected, y, h - y - 2)
        return

    lower_h = max(7, min(14, (h - 4) // 3))
    scope_h = h - lower_h - 5
    first = selected // _WIDE_SCOPES * _WIDE_SCOPES
    # Retain the three-scope visual hierarchy. Empty slots become an honest
    # instruments index, even on machines with just one admitted sensor.
    for index, (x, width) in enumerate(_segment(w, _WIDE_SCOPES)):
        position = first + index
        if position < len(entities):
            _draw_measurement(screen, snapshot, entities[position], 3, x, scope_h, width,
                              now=now, autoscale=autoscale, active=position == selected)
        else:
            screen.panel(3, x, scope_h, width, "INSTRUMENTS")
            screen.put(4, x + 2, "No further entities", "dim", width - 4)
            if index == _WIDE_SCOPES - 1 and scope_h >= 5:
                screen.put(5, x + 2, f"{len(entities)} admitted", "dim", width - 4)
    visible = min(first + _WIDE_SCOPES, len(entities))
    limited = " · LIMITED" if snapshot.capabilities and snapshot.capabilities.limited else ""
    screen.right(2, w - 2, f" {first + 1}–{visible}/{len(entities)} entities{limited} ", "target")
    y = 3 + scope_h
    panels = select_panels(snapshot, (w - 2) // 3, lower_h)[:3]
    for (x, width), panel in zip(_segment(w, len(panels)), panels):
        panel.render(screen, snapshot, now, y, x, lower_h, width, activity)


def draw_scope(screen: Screen, snapshot: Snapshot, *, now: float, channel=0, autoscale=True):
    entities = deck_entities(snapshot)
    if not entities:
        _empty_deck(screen, snapshot, now)
        return
    index = channel % len(entities)
    entity = entities[index]
    h, w = screen.h, screen.w
    _draw_measurement(screen, snapshot, entity, 3, 0, h - 8, w, now=now,
                      autoscale=autoscale, active=True)
    units = "speed" if entity.kind is EntityKind.FAN else "temperature"
    field = snapshot.field(entity.object_id, units)
    limited = " · LIMITED" if snapshot.capabilities and snapshot.capabilities.limited else ""
    screen.put(h - 5, 2, f"SCOPE {index + 1}/{len(entities)}{limited} · Field {age_text(field.age(now))}",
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
            _segment(screen.w, 2), ("JOB / RUN", "LINK / KLIPPY"),
            (_job_lines(snapshot), _link_lines(snapshot, now)),
        ):
            _panel_lines(screen, 3, x, screen.h - 5, width, title, lines)
        return
    all_lines = _job_lines(snapshot) + _link_lines(snapshot, now)
    rows = screen.h - 7
    offset = min(max(0, offset), max(0, len(all_lines) - rows))
    title = f"JOB / LINK {offset + 1}–{min(offset + rows, len(all_lines))}/{len(all_lines)}"
    _panel_lines(screen, 3, 0, screen.h - 5, screen.w, title, all_lines[offset:offset + rows])
