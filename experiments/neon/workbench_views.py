"""Diagnostic pages for the selected PHASEGLASS demonstration."""

from __future__ import annotations

import re
from itertools import islice
import textwrap
import unicodedata


TOP = 3
MAX_DISPLAY_TEXT = 512


def width(text):
    if text.isascii():
        return len(text)
    return sum(0 if unicodedata.category(ch) in ("Mn", "Me", "Cf")
               else 2 if unicodedata.east_asian_width(ch) in ("W", "F")
               else 1 for ch in text)


def draft_window(text, cursor, capacity, editing, ascii_mode):
    """Add a display-only cursor and move the viewport around it."""
    if capacity < 1:
        return ""
    text = text[:MAX_DISPLAY_TEXT] if not editing else text
    cursor = min(len(text), max(0, cursor))
    caret = ("|" if ascii_mode else "▏") if editing else ""
    marked = text[:cursor] + caret + text[cursor:]
    if width(marked) <= capacity:
        return marked
    if not editing:
        return marked[:max(0, capacity - 1)] + "~"
    used = width(caret)
    start = end = cursor
    while start > 0 and used + width(text[start - 1]) <= max(0, capacity - 2):
        start -= 1
        used += width(text[start])
    while end < len(text) and used + width(text[end]) <= max(0, capacity - 2):
        used += width(text[end])
        end += 1
    return ("<" if start else "") + text[start:cursor] + caret + text[cursor:end] + (
        ">" if end < len(text) else ""
    )


def field(s, y, x, w, value, cursor, editing, placeholder):
    s.put(y, x, ">" if s.ascii else "›", "accent")
    if value or editing:
        view = draft_window(value, cursor, w - 2, editing, s.ascii)
        s.put(y, x + 2, view, "type" if editing else "dim", width=w - 2)
    else:
        s.put(y, x + 2, placeholder, "dim", width=w - 2)


def console(s, draft, cursor, editing, output, request_count):
    """Render the mock's replies separately from the single-line input."""
    bottom = s.h - 2
    compose = bottom - 5
    wide = s.w >= 88
    rail_w = min(32, s.w // 3) if wide else 0
    log_w = s.w - rail_w - 1 if wide else s.w
    log_h = compose - TOP
    s.panel(TOP, 0, log_h, log_w, "CONSOLE / LOCAL MOCK", "accent")
    s.put(TOP + 1, 2, "SIMULATED RESPONSES", "target", width=log_w - 4)
    if not wide:
        s.right(TOP + 1, log_w - 2, f"Sent {request_count}", "live", floor=22)
    response_slots = max(0, log_h - 3)
    replies = []
    for reply in reversed(tuple(islice(reversed(output), response_slots))):
        replies.extend(textwrap.wrap(str(reply)[:MAX_DISPLAY_TEXT], max(12, log_w - 7)) or [""])
    if not replies and response_slots:
        s.put(TOP + 2, 2, "Waiting for an explicit submission", "dim", width=log_w - 4)
    for idx, reply in enumerate(replies[-response_slots:] if response_slots else ()):
        row = TOP + 2 + idx
        s.put(row, 2, "<", "live")
        s.put(row, 4, reply, "type", width=log_w - 6)
    if wide:
        x = log_w + 1
        s.panel(TOP, x, log_h, rail_w, "MOCK LINK")
        for offset, (label, role) in enumerate((
            ("LOCAL  /  SIMULATION", "target"), (f"{request_count} requests sent", "live"),
            ("", "dim"), ("Input is a draft.", "dim"),
            ("Ctrl-G submits to the mock.", "dim"), ("Replies are simulated.", "dim"),
        ), 1):
            if offset >= log_h - 1:
                break
            s.put(TOP + offset, x + 2, label, role, width=rail_w - 4)
    s.panel(compose, 0, 5, s.w, "ACTIVE DRAFT" if editing else "COMMAND DRAFT", "accent")
    field(s, compose + 1, 2, s.w - 4, draft, cursor, editing, "No command drafted")
    if editing:
        help_line = "Ctrl-G sends  /  Tab leaves"
    else:
        help_line = "i Edit  /  Local mock only"
    s.put(compose + 3, 2, help_line, "target", width=s.w - 4)


def palette(s, query, cursor, editing, matches, selected, status):
    """Render a bounded command index without implying permission to execute."""
    bottom = s.h - 2
    wide = s.w >= 90
    rail_w = 30 if wide else 0
    index_w = s.w - rail_w - 1 if wide else s.w
    s.panel(TOP, 0, bottom - TOP, index_w, "COMMAND INDEX", "accent")
    field(s, TOP + 1, 2, index_w - 4, query, cursor, editing, "Type a literal name prefix")
    available = tuple(islice(matches, 8))
    state_label = str(status).upper()
    badge = f"CATALOG / {state_label}"
    s.put(TOP + 2, 2, badge, "target" if state_label == "CURRENT" else "warn", width=index_w - 4)
    slots = max(0, min(8, bottom - TOP - 7))
    result_label = f"{min(len(available), slots)}/{len(available)} shown"
    if len(badge) + len(result_label) + 5 <= index_w:
        s.right(TOP + 2, index_w - 2, result_label, "dim", len(badge) + 3)
    s.rule(TOP + 3, 2, index_w - 4)
    offset = min(max(0, selected - slots + 1), max(0, len(available) - slots))
    if not available and slots:
        s.put(TOP + 4, 2, "No eligible names", "dim", width=index_w - 4)
    for index, (name, label) in enumerate(available[offset:offset + slots], offset):
        active = index == selected
        role = "accent" if active else "type"
        row = TOP + 4 + index - offset
        glyph = ("+" if s.ascii else "▸") if active else " "
        s.put(row, 2, glyph, role)
        macro = "[macro]" if label and str(label).lower() == "macro" else ""
        reserve = len(macro) + 1 if macro and index_w > 38 else 0
        s.put(row, 4, name, role, width=index_w - 6 - reserve)
        if reserve:
            s.right(row, index_w - 2, macro, "target", 5)
        elif macro and len(str(name)) + len(macro) + 8 <= index_w:
            s.right(row, index_w - 2, macro, "target", 5)
    s.put(bottom - 3, 2, "Enter copies to draft", "accent", width=index_w - 4)
    s.put(bottom - 2, 2, "Tab leaves search" if editing else "i Edit search", "dim",
          width=index_w - 4)
    if wide:
        x = index_w + 1
        s.panel(TOP, x, bottom - TOP, rail_w, "CATALOG / EVIDENCE")
        for row, (text, role) in enumerate((
            ("SYNTHETIC HANDLER NAMES", "target"), ("Literal prefix filter", "type"),
            ("", "dim"), ("[macro]  Declared object", "live"),
            ("", "dim"), ("Enter copies text only.", "dim"),
            ("Manual submit stays in", "dim"), ("the local mock console.", "dim"),
        ), TOP + 1):
            if row >= bottom - 1:
                break
            s.put(row, x + 2, text, role, width=rail_w - 4)


STATUS_CODES = {
    "changed": ("+", "live", "CHANGED"),
    "equal": ("=", "dim", "EQUAL"),
    "rounding": ("~", "target", "CHANGED"),
    "unavailable": ("?", "warn", "UNAVAILABLE"),
}


def state(status):
    value = str(status).lower()
    if "round" in value:
        return "rounding"
    if "unavail" in value or "missing" in value:
        return "unavailable"
    return "changed" if value.startswith(("changed", "differ")) else "equal"


def exact_pair(before, after, ascii_mode):
    return f"{before} {'->' if ascii_mode else '→'} {after}"


def compact_verdict(disposition):
    values = re.search(r"(\d+)\s+changed.*?(\d+)\s+equal.*?(\d+)\s+unavailable", disposition, re.I)
    if values:
        code = re.search(r"code\s+(\d+)", disposition, re.I)
        suffix = f" #{code[1]}" if code else ""
        return f"{values[1]} changed/{values[2]} equal/{values[3]} n/a{suffix}"
    return disposition


def compact_label(label):
    key = str(label).lower().replace("_", " ")
    if "coord" in key or "xyz" in key:
        return "Coords"
    if "speed" in key:
        return "Speed"
    if "extrud" in key or "flow" in key:
        return "Flow" if "factor" in key or "flow" in key else "Extrude"
    return label


def compact_record(s, scenario, before_time, after_time, rows, disposition):
    bottom = s.h - 2
    s.put(TOP, 1, f"AFTERIMAGE / {str(scenario).upper()}", "accent", width=s.w - 2)
    s.put(TOP + 1, 1, f"B {before_time}", "dim", width=s.w - 2)
    s.put(TOP + 2, 1, f"A {after_time}", "dim", width=s.w - 2)
    index = TOP + 3
    max_width = s.w - 3
    legend = ""
    for label, before, after, status in rows:
        kind = state(status)
        glyph, role, _ = STATUS_CODES[kind]
        if kind == "rounding":
            legend = "~ FP rounding is possible"
        if kind == "unavailable" and not legend:
            legend = "? Missing evidence"
        values = exact_pair(before, after, s.ascii)
        if s.w <= 40:
            label = compact_label(label)
        full = f"{glyph} {label}  {values}"
        if width(full) <= max_width:
            s.put(index, 1, full, role, width=max_width)
            index += 1
        else:
            s.put(index, 1, f"{glyph} {label}", role, width=max_width)
            index += 1
            for part in textwrap.wrap(values, max_width - 2, break_long_words=True):
                s.put(index, 3, part, role, width=max_width - 2)
                index += 1
    summary = compact_verdict(disposition)
    s.put(min(index, bottom - 1), 1, summary, "accent", width=max_width)
    if legend and index + 1 < bottom:
        s.put(index + 1, 1, legend, "target", width=max_width)


def afterimage(s, scenario, before_time, after_time, rows, disposition):
    """Render verified observations in a lab record with exact value strings."""
    if s.w < 80 or s.h < 24:
        compact_record(s, scenario, before_time, after_time, rows, disposition)
        return

    bottom = s.h - 2
    w = s.w
    record_h = min(17, bottom - TOP - 4)
    s.panel(TOP, 0, record_h, w, "AFTERIMAGE / LAB RECORD", "accent")
    s.put(TOP + 1, 2, f"FIXTURE / {str(scenario).upper()}", "target", width=w - 4)
    s.right(TOP + 1, w - 2, "[ ] Change fixture", "dim", w // 2)
    midpoint = w // 2
    s.put(TOP + 2, 2, f"BEFORE / {before_time}", "dim", width=midpoint - 3)
    s.put(TOP + 2, midpoint, f"AFTER / {after_time}", "dim", width=w - midpoint - 2)
    s.rule(TOP + 3, 2, w - 4)
    left = max(17, w // 4)
    right = left + 1 + max(20, w // 5)
    status_col = right + 1 + max(20, w // 5)
    s.put(TOP + 4, 2, "MODE FIELD", "dim", width=left - 3)
    s.put(TOP + 4, left, "BEFORE", "dim", width=right - left - 1)
    s.put(TOP + 4, right, "AFTER", "dim", width=status_col - right - 1)
    s.put(TOP + 4, status_col, "FINDING", "dim", width=w - status_col - 2)

    rounding = False
    for index, (label, before, after, status) in enumerate(rows, TOP + 6):
        kind = state(status)
        rounding |= kind == "rounding"
        glyph, role, meaning = STATUS_CODES[kind]
        field_name = str(label).replace("_", " ").capitalize()
        if width(field_name) > left - 3:
            field_name = compact_label(label)
        s.put(index, 2, field_name, "type", width=left - 3)
        s.put(index, left, before, "dim", width=right - left - 1)
        s.put(index, right, after, role, width=status_col - right - 1)
        s.put(index, status_col, f"{glyph} {meaning}", role, width=w - status_col - 2)
    if rounding:
        s.put(TOP + 11, 2, "~ Difference is consistent with floating-point rounding.", "target", width=w - 4)
    y = TOP + record_h
    h = bottom - y
    s.panel(y, 0, h, w, "COMPARISON", "accent")
    s.put(y + 1, 2, disposition, "type", width=w - 4)
    s.put(y + 2, 2, "Observed changes do not establish cause or complete state preservation.", "dim",
          width=w - 4)
