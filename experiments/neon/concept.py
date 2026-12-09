"""FIELDNOTES, a prompt_toolkit diagnostic journal for Project Neon."""

import asyncio
import json
import os
import signal
from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.containers import ConditionalContainer
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.processors import BeforeInput
from prompt_toolkit.output.color_depth import ColorDepth
from prompt_toolkit.styles import DynamicStyle, Style
from wcwidth import wcwidth

from graphs import spark
from model import CATALOG, Demo, MockEndpoint
from trace import mark


PAGES = {"d": "LEDGER", "c": "CONSOLE", "o": "OBSERVATION", "a": "AFTERIMAGE", "p": "PALETTE"}
COMMANDS = tuple(sorted(name for name, _ in CATALOG))
FILTERS = ("ALL", "LIVE", "HISTORY", "GAPS")
THEMES = ("neon", "instrument", "mono")
FIXTURES = Path(__file__).resolve().parents[2] / "docs" / "examples" / "afterimage"

STYLES = {
    "neon": Style.from_dict({
        "": "bg:#190f21 #e7d9e9",
        "head": "bg:#39223f #ffe1ef bold",
        "notice": "bg:#39223f #ffc284 bold",
        "accent": "#f3a7d7 bold", "muted": "#b7a3be", "line": "#735779",
        "live": "#7bdfd0 bold", "history": "#ddb0fa bold", "warn": "#ffc284 bold",
        "rail": "bg:#21162a #c7b2cd", "active": "bg:#563350 #ffebf6 bold",
        "selected": "bg:#322139 #ffeaf5 bold", "footer": "bg:#332039 #eacde6",
        "input": "bg:#302339 #ffdced", "value": "#fce7f4 bold",
    }),
    "instrument": Style.from_dict({
        "": "bg:#121c1d #e1e8dd",
        "head": "bg:#213636 #eef6e9 bold", "notice": "bg:#213636 #f2c67e bold",
        "accent": "#bdd7a6 bold", "muted": "#a2b5ae", "line": "#557472",
        "live": "#8bdecd bold", "history": "#adc6e3 bold", "warn": "#f2c67e bold",
        "rail": "bg:#182727 #bacfc1", "active": "bg:#354d3d #e8fbd7 bold",
        "selected": "bg:#29403e #edf5e8 bold", "footer": "bg:#263a3a #d3e5dc",
        "input": "bg:#263a3a #e0f3dc", "value": "#e9f8df bold",
    }),
    "mono": Style.from_dict({
        "head": "reverse bold", "notice": "reverse bold", "accent": "bold",
        "live": "bold", "history": "underline", "warn": "bold underline",
        "active": "reverse bold", "selected": "underline bold", "footer": "reverse",
        "input": "underline", "value": "bold",
    }),
}


def safe(text, limit=180):
    """Keep control characters out of peer-like display text."""
    return "".join(char if char.isprintable() else ascii(char)[1:-1]
                   for char in str(text)[:limit])[:limit]


def fit(text, width, pad=False):
    used = 0
    result = []
    for char in str(text):
        cells = max(wcwidth(char), 0)
        if used + cells > width:
            break
        result.append(char)
        used += cells
    if pad:
        result.append(" " * max(width - used, 0))
    return "".join(result)


def cells(spans, width, fill=""):
    row = []
    remaining = width
    for style, text in spans:
        part = fit(text, remaining)
        row.append((style, part))
        remaining -= sum(max(wcwidth(char), 0) for char in part)
        if remaining <= 0:
            break
    if remaining > 0:
        row.append((fill, " " * remaining))
    return row


def span(style, text):
    return ("class:" + style if style else "", str(text))


def temperature(value):
    return "—" if value is None else f"{value:.1f}"


def plain_value(field):
    if not field["available"]:
        return "unavailable"
    value = field["value"]
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)


@lru_cache(maxsize=2)
def snapshot_pair(case):
    snapshots = []
    for variant in ("before", "after"):
        name = "leaked" if case == "mixed" and variant == "before" else case
        with (FIXTURES / f"{name}-{variant}.json").open() as source:
            snapshots.append(json.load(source, parse_float=Decimal))
    return (*snapshots, (FIXTURES / f"{case}-compare.txt").read_text())


@dataclass(frozen=True)
class LocalRecord:
    tick: int
    source: str
    kind: str
    text: str


def event_identity(event):
    return str(getattr(event, "kind", "")).lower() + " " + str(getattr(event, "source", "")).lower()


def badge(event):
    identity = event_identity(event)
    if any(marker in identity for marker in ("gap", "failure", "lost", "ambiguous")):
        return "GAP", "warn"
    if any(marker in identity for marker in ("history", "command", "retained")):
        return "HISTORY", "history"
    if any(marker in identity for marker in ("response", "live", "broadcast")):
        return "LIVE", "live"
    if "mock" in identity:
        return "MOCK", "accent"
    return "LOCAL", "muted"


class Fieldnotes:
    def __init__(self, options):
        self.options = options
        self.demo = Demo(options.seed, options.scenario)
        self.page = "d"
        self.theme = options.theme
        self.filter = 0
        self.pinned = None
        self.index = 0
        self.disclosed = False
        self.after_case = "rounding"
        self.endpoint = MockEndpoint()
        self.local = deque(maxlen=24)
        self.sent = deque(maxlen=32)
        self.recalled = None
        self.saved = ""
        self.old_cursor = 0
        self.valid_document = Document()
        self.replacing = False
        self.note = ""
        self.first = True
        self.reported_size = None
        self.actual_size = None
        self.formatted = FormattedTextControl(self.render, focusable=True, show_cursor=False)
        self.command = Buffer(multiline=False, on_text_changed=self.safe_buffer)
        self.query = Buffer(multiline=False, on_text_changed=self.safe_query)
        self.draft_control = BufferControl(buffer=self.command,
                                           input_processors=[BeforeInput("  mock › ", style="class:accent")])
        self.query_control = BufferControl(buffer=self.query,
                                           input_processors=[BeforeInput("  find › ", style="class:accent")])
        layout = Layout(HSplit([
            Window(self.formatted, wrap_lines=False),
            ConditionalContainer(Window(self.draft_control, height=1, style="class:input"), filter=Condition(lambda: self.page == "c")),
            ConditionalContainer(Window(self.query_control, height=1, style="class:input"), filter=Condition(lambda: self.page == "p")),
        ]))
        self.bindings = KeyBindings()
        self.configure_keys()
        self.app = Application(layout=layout, full_screen=True, mouse_support=False,
                               min_redraw_interval=0.015, style=DynamicStyle(lambda: STYLES[self.current_theme]),
                               color_depth=self.depth, key_bindings=self.bindings, after_render=self.after_render)
        self.app.ttimeoutlen = 0.15

    @property
    def current_theme(self):
        return "mono" if os.environ.get("NO_COLOR") else self.theme

    def depth(self):
        if self.current_theme == "mono":
            return ColorDepth.DEPTH_1_BIT
        if os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
            return ColorDepth.DEPTH_24_BIT
        return None

    def stop(self, result=0):
        if self.app.is_running:
            self.app.exit(result=result)

    def safe_buffer(self, buffer):
        if self.replacing:
            return
        text = buffer.text
        if len(text) > 512 or len(text.encode("utf-8", "surrogatepass")) > 512 or any(not char.isprintable() for char in text):
            self.replacing = True
            buffer.set_document(self.valid_document)
            self.replacing = False
            self.note = "Draft kept · printable input ≤512 UTF-8 bytes"
        else:
            self.valid_document = buffer.document

    def safe_query(self, buffer):
        text = buffer.text
        clean = "".join(char for char in text[:80] if char.isascii() and (char.isalnum() or char == "_"))
        if clean != text:
            buffer.set_document(Document(clean, len(clean)))

    def navigate(self, page):
        self.page = page
        self.index = 0
        self.app.layout.focus(self.formatted)

    def action(self):
        if self.page in ("d", "o"):
            self.pinned = None if self.pinned is not None else tuple(self.demo.events)
            self.index = 0
        elif self.page == "a":
            self.after_case = "mixed" if self.after_case == "rounding" else "rounding"
        elif self.page == "p":
            self.query.reset()
        else:
            self.note = "Mock console · Enter alone records a request"

    def edit_history(self, direction):
        if not self.sent:
            return
        if self.recalled is None:
            if direction > 0:
                return
            self.saved, self.old_cursor = self.command.text, self.command.cursor_position
            self.valid_document = self.command.document
            self.recalled = len(self.sent)
        position = min(max(self.recalled + direction, 0), len(self.sent))
        self.recalled = position
        if position == len(self.sent):
            self.command.set_document(Document(self.saved, self.old_cursor))
            self.recalled = None
        else:
            text = self.sent[position]
            self.command.set_document(Document(text, len(text)))

    def submit(self):
        exact = self.command.text
        if not exact.strip():
            return
        response = self.endpoint.submit(exact)
        if response is None:
            return
        self.sent.append(exact)
        tick = self.demo.frame.tick
        self.local.append(LocalRecord(tick, "mock", "local request", exact))
        self.local.append(LocalRecord(tick, "mock", "simulated success", response))
        self.recalled = None
        self.command.reset()
        mark(self.options, "submit", size=len(exact.encode("utf-8")))

    def offer(self):
        matches = self.matches()
        frame = self.demo.frame
        if frame.connection != "LINK UP" or frame.age is None or frame.age > 5:
            self.note = "Catalog stale or unavailable"
            return
        if not matches:
            self.note = "No matching synthetic candidates"
            return
        name = matches[min(self.index, len(matches) - 1)]
        self.command.set_document(Document(name, len(name)))
        self.navigate("c")
        self.app.layout.focus(self.draft_control)
        self.note = "Inserted into draft · Enter submits to mock"

    def matches(self):
        needle = self.query.text.upper()
        return [name for name in COMMANDS if name.startswith(needle)][:8]

    def evidence(self):
        source = self.pinned if self.pinned is not None else tuple(self.demo.events)
        choice = FILTERS[self.filter]
        return [event for event in reversed(source) if choice == "ALL" or badge(event)[0] == choice]

    def configure_keys(self):
        keys = self.bindings
        browsing = Condition(lambda: self.app.layout.current_control is self.formatted)
        drafting = Condition(lambda: self.app.layout.current_control is self.draft_control)
        querying = Condition(lambda: self.app.layout.current_control is self.query_control)

        def bound(key, handler, filter=browsing):
            def invoke(event):
                handler()
                mark(self.options, "input")
            keys.add(key, filter=filter)(invoke)

        for key in PAGES:
            bound(key, lambda page=key: self.navigate(page))
        bound("q", self.stop)
        keys.add("c-q")(lambda event: self.stop())
        keys.add("c-c")(lambda event: self.stop(130))
        bound("f", self.action)
        bound("v", lambda: setattr(self, "disclosed", not self.disclosed))
        bound("t", lambda: setattr(self, "theme", THEMES[(THEMES.index(self.theme) + 1) % len(THEMES)]))
        bound("x", self.next_filter)
        bound("down", lambda: self.move(1))
        bound("up", lambda: self.move(-1))
        bound("down", lambda: self.edit_history(1), drafting)
        bound("up", lambda: self.edit_history(-1), drafting)
        bound("down", lambda: self.move(1), querying)
        bound("up", lambda: self.move(-1), querying)
        bound("enter", self.focus_or_offer)
        bound("enter", self.submit, drafting)
        bound("enter", self.offer, querying)
        bound("escape", lambda: self.app.layout.focus(self.formatted), drafting | querying)

    def next_filter(self):
        self.filter = (self.filter + 1) % len(FILTERS)
        self.index = 0

    def move(self, direction):
        count = len(self.matches()) if self.page == "p" else len(self.evidence())
        self.index = max(0, min(self.index + direction, count - 1))

    def focus_or_offer(self):
        if self.page == "c":
            self.app.layout.focus(self.draft_control)
        elif self.page == "p":
            self.app.layout.focus(self.query_control)

    def shell(self, width):
        frame = self.demo.frame
        if width >= 65:
            product = "  KLI / FIELDNOTES   ·   PROJECT NEON"
        else:
            product = "  FIELDNOTES / NEON"
        if self.options.ascii:
            product = product.replace("·", "/")
        notice = " SIMULATED "
        left = width - len(notice)
        header = cells([span("head", product)], left, "class:head") + cells([span("notice", notice)], len(notice), "class:notice")
        age = "—" if frame.age is None else f"{frame.age:.1f}s"
        tone = "live" if frame.connection == "LINK UP" else "warn"
        state = f" / {frame.state}"
        more = f"    sample age {age}"
        rows = [
            header,
            [span(tone, f"  {frame.connection}"), span("", state),
             span("muted", more if width >= 45 else "")],
        ]
        if width < 100 or self.page not in ("d", "o"):
            thermal = []
            for name, key in (("T0", "hotend"), ("BED", "bed")):
                sensor = self.demo.channels[key]
                if sensor.current is None:
                    value = "—"
                else:
                    digits = 1 if width >= 52 else 0
                    value = f"{sensor.current:.{digits}f}C"
                quality = "!" if sensor.quality == "stale" else ""
                thermal.append(span("warn" if quality else "muted", f"  {name} {value}{quality}"))
            if frame.progress is not None:
                thermal.append(span("live", f"  {frame.progress:.1f}% JOB"))
            rows.append(thermal)
        return rows

    def navigation(self, width, height):
        rail = [[span("muted", "  WORKSPACE")], []]
        for index, (key, title) in enumerate(PAGES.items(), start=1):
            pointer = ">" if key == self.page else " "
            style = "active" if key == self.page else "rail"
            rail.append([span(style, f" {pointer} {index:02d} {title}")])
        rail.extend(([], [span("muted", "  LENS")], [],
                     [span("rail", f"  {FILTERS[self.filter]}")],
                     [span("warn" if self.pinned is not None else "live", "  PINNED" if self.pinned is not None else "  FOLLOWING")],
                     [], [span("muted", "  INPUT")], [span("rail", "  f  pin / live")], [span("rail", "  x  filter")],
                     [span("rail", "  v  show text")], [span("rail", "  t  theme")]))
        return [cells(rail[i] if i < len(rail) else [], width, "class:rail") for i in range(height)]

    def ledger(self, width, available):
        events = self.evidence()
        pinned = self.pinned is not None
        heading = "EVIDENCE LEDGER" if self.page == "d" else "OBSERVATION TIMELINE"
        privacy = "TEXT SHOWN" if self.disclosed else "METADATA ONLY"
        badge_style = "warn" if pinned or self.disclosed else "muted"
        stage = "PINNED" if pinned else "LIVE"
        if width >= 48:
            subtitle = f"  {stage}  /  {FILTERS[self.filter]} SOURCES  /  {privacy}"
        else:
            subtitle = f"  {stage} / {privacy}"
        rows = [[span("accent", f"  {heading}")], [span(badge_style, subtitle)], [],
                [span("muted", "  TICK   ORIGIN    RECORD")]]
        if pinned and width >= 48:
            rows.append([span("warn", "  Evidence frozen · telemetry remains live")])
        elif width >= 48:
            rows.append([span("line", "  " + self.rule * max(0, width - 4))])
        count = max(1, available - len(rows))
        if not events:
            rows.extend(([span("muted", "  No matching observations")],
                         [span("muted", "  Change filter with x")]))
            return rows
        selected = min(self.index, len(events) - 1)
        start = max(0, selected + 1 - count)
        for index, event in enumerate(events[start:start+count], start=start):
            label, tone = badge(event)
            selected_style = "selected" if selected == index else "muted"
            case = safe(event.kind).replace("_", " ")
            detail = case if not self.disclosed else safe(event.text, 92)
            pointer = ">" if index == selected else " "
            rows.append([span(selected_style, f" {pointer}{event.tick:04d} "),
                         span(tone, f"{label:<8}"), span(selected_style, " " + detail)])
        return rows

    def inspector(self, width):
        frame = self.demo.frame
        title = [[span("accent", " EVIDENCE INSPECTOR")], [span("line", " " + self.rule * (width - 2))]]
        events = self.evidence()
        if events:
            event = events[min(self.index, len(events)-1)]
            label, tone = badge(event)
            title.extend(([span(tone, f" {label} "), span("value", "@" + str(event.tick).zfill(4))],
                          [span("", " " + safe(event.kind).replace("_", " "))]))
            reasons = {
                "LIVE": " Independent push response",
                "HISTORY": " Retained command evidence",
                "GAP": " Continuity not established",
                "LOCAL": " Session boundary",
            }
            title.append([span("muted", reasons.get(label, " Local simulated result"))])
        if self.disclosed and events:
            title.append([span("warn", " " + safe(event.text, width - 2))])
        title.extend(([], [span("accent", " CURRENT RUN")]))
        if frame.job is None:
            title.append([span("muted", " No active synthetic job")])
        else:
            title.append([span("value", " " + safe(frame.job, width - 2))])
            filled = int(frame.progress // 10)
            ink = "#" if self.options.ascii else "▰"
            empty = "-" if self.options.ascii else "▱"
            title.append([span("live", " " + ink * filled), span("line", empty * (10-filled)),
                          span("value", f" {frame.progress:.1f}%")])
            title.append([span("muted", f" ~{frame.eta // 60}m left (est.)")])
        title.extend(([], [span("accent", " THERMAL TRACE")]))
        for key, sensor in self.demo.channels.items():
            quality = "!" if sensor.quality == "stale" else "·" if sensor.current is not None else "-"
            title.append([span("warn" if quality == "!" else "muted", f" {quality} {sensor.label:<12} "),
                          span("value", temperature(sensor.current) + (" C" if sensor.current is not None else ""))])
            title.append([span("live", "   " + spark(self.demo.samples[key], min(19, width - 3), ascii=self.options.ascii))])
            if sensor.target is not None and width >= 27:
                title[-1].append(span("muted", f" {sensor.target:g}t"))
        if frame.latency is not None:
            title.extend(([], [span("muted", f" Host {frame.cpu:4.1f}% CPU · {frame.latency:.1f} ms")]))
        return title

    def console(self, width):
        rows = [[span("accent", "  SIMULATED CONSOLE")], [span("muted", "  Local mock endpoint / no transport")], []]
        if not self.local:
            rows.extend(([span("live", "  Local command sink armed")],
                         [span("muted", "  Enter focuses the draft")],
                         [span("muted", "  Esc preserves draft; arrows recall")]))
        for log in reversed(self.local):
            rows.append([span("history" if log.kind == "local request" else "live", f"  {log.tick:04d} "),
                         span("value", safe(log.text, width - 7))])
        if self.command.text and self.app.layout.current_control is not self.draft_control:
            rows.append([span("muted", "  Draft preserved · Enter to edit")])
        return rows

    def afterimage(self, width):
        before, after, report = snapshot_pair(self.after_case)
        rows = [[span("accent", "  AFTERIMAGE / EXACT DIFF")], [span("muted", f"  Fixture: {self.after_case.upper()}   f change case")], [],
                [span("muted", "  Before " + before["captured_at"])],
                [span("muted", "  After  " + after["captured_at"])], []]
        for key, left in before["fields"].items():
            right = after["fields"][key]
            good = left["available"] and right["available"]
            equal = good and left["value"] == right["value"]
            tone = "muted" if equal else "warn" if not good else "history"
            label = "EQUAL" if equal else "N/A" if not good else "CHANGED"
            values = f"{plain_value(left)} -> {plain_value(right)}"
            if width >= 67:
                rows.append([span(tone, f"  {label:>7}   {key:<22} "), span("value", values)])
            else:
                rows.extend(([span(tone, f"  {label:<7} {key}")], [span("value", "     " + values)]))
        if "floating-point" in report:
            rows.extend(([span("muted", "  Consistent with floating-point")], [span("muted", "  rounding; values remain different.")]))
        rows.extend(([], [span("accent", "  " + report.splitlines()[-1])],
                     [span("muted", "  Sampled states do not establish cause.")]))
        return rows

    def palette(self, width):
        rows = [[span("accent", "  COMMAND PALETTE")], [span("muted", "  Synthetic read-only catalog")], []]
        frame = self.demo.frame
        if frame.connection != "LINK UP" or frame.age is None or frame.age > 5:
            rows.append([span("warn", "  Catalog stale or unavailable")])
            return rows
        matches = self.matches()
        if not matches:
            rows.append([span("muted", "  No prefix matches")])
            return rows
        for index, name in enumerate(matches):
            selected = min(self.index, len(matches)-1) == index
            role = "selected" if selected else ""
            meta = next((kind for cmd, kind in CATALOG if cmd == name), None)
            rows.append([span(role, ("  > " if selected else "    ") + name),
                         span("history", "   macro" if meta else "")])
        rows.extend(([], [span("muted", "  Enter inserts into the draft")]))
        return rows

    @property
    def rule(self):
        return "-" if self.options.ascii else "─"

    def footer(self, width):
        if self.page == "p":
            tips = "  Enter choose   Up/Down select   Esc nav   q quit"
        elif self.page == "c":
            tips = "  Enter edit/send   Esc nav   Ctrl-Q quit"
        elif self.page == "a":
            tips = "  f fixture   d ledger   q quit"
        else:
            tips = ("  f pin  x filter  v text  q quit" if width < 56
                    else "  f pin / live   x filter   v disclose   ↑↓ inspect   t theme   q quit")
        if self.options.ascii:
            tips = tips.replace("↑↓", "Up/Dn")
        return cells([span("footer", tips)], width, "class:footer")

    def render(self):
        size = self.app.output.get_size()
        width, height = size.columns, size.rows
        self.actual_size = (width, height)
        if width < 24 or height < 12:
            return FormattedText([
                span("accent", "FIELDNOTES / SIM\n"), span("muted", "Resize to 24×12  q quit")
            ])
        needs_input = self.page in ("c", "p")
        line_count = height - int(needs_input)
        wide = width >= 100 and self.page in ("d", "o")
        rail_width = (19 if width >= 70 else 0)
        sidebar = (29 if wide else 0)
        body_width = width - rail_width - sidebar - bool(sidebar)
        rows = [cells(row, width) for row in self.shell(width)]
        if not rail_width:
            entries = [span("active" if key == self.page else "rail", f" {key.upper()} {title[:3]} ")
                       for key, title in PAGES.items()]
            if width < 36:
                entries = [span("active" if key == self.page else "rail", f" {key.upper()} ")
                           for key in PAGES]
            rows.append(cells(entries, width, "class:rail"))
        rows.append(cells([span("line", self.rule * width)], width))
        details = self.note if self.note and self.page in ("c", "p") else ""
        content_height = max(0, line_count - len(rows) - 1 - bool(details))
        if self.page in ("d", "o"):
            center = self.ledger(body_width, content_height)
        else:
            center = {"a": self.afterimage, "c": self.console, "p": self.palette}[self.page](body_width)
        rail = self.navigation(rail_width, content_height) if rail_width else None
        right = self.inspector(sidebar) if sidebar else None
        for i in range(content_height):
            row = rail[i] if rail is not None else []
            row += cells(center[i] if i < len(center) else [], body_width)
            if right is not None:
                row += [span("line", "|" if self.options.ascii else "│")]
                row += cells(right[i] if i < len(right) else [], sidebar)
            rows.append(row)
        if details:
            rows.append(cells([span("warn", "  " + details)], width))
        rows.append(self.footer(width))
        flat = []
        for index, row in enumerate(rows):
            flat.extend(row)
            if index + 1 < len(rows):
                flat.append(("", "\n"))
        return FormattedText(flat)

    def after_render(self, _app):
        if self.first:
            self.first = False
            mark(self.options, "first")
        if self.actual_size != self.reported_size:
            self.reported_size = self.actual_size
            if self.actual_size is not None:
                width, height = self.actual_size
                mark(self.options, "resize", width=width, height=height)
        mark(self.options, "frame")

    async def tick(self):
        delay = 1 / self.options.fps
        while True:
            await asyncio.sleep(delay)
            self.demo.advance()
            self.app.invalidate()

    async def play(self):
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(signum, self.stop, 128 + signum)
        try:
            return await self.app.run_async(pre_run=lambda: self.app.create_background_task(self.tick()),
                                            handle_sigint=False)
        finally:
            for signum in (signal.SIGINT, signal.SIGTERM):
                loop.remove_signal_handler(signum)


def run(options):
    return asyncio.run(Fieldnotes(options).play())
