"""Parallax, an adaptive Textual/Rich Neon concept."""

from __future__ import annotations

import math
import os
from collections import deque
from dataclasses import dataclass
from typing import Any

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, Static

from graphs import braille, spark
from model import Demo
from trace import install_signals, mark


NAME = "PARALLAX"
TRACKS = ("hotend", "bed", "chamber")
TITLES = {"hotend": "HOTEND", "bed": "BUILD PLATE", "chamber": "CHAMBER"}
SCALES = {"hotend": (0, 250), "bed": (0, 120), "chamber": (0, 65)}
MIN_SPANS = {"hotend": 12.0, "bed": 8.0, "chamber": 6.0}
VIEWS = {"dashboard": "Flight deck", "console": "Console", "observation": "Signal log"}
THEMES = ("neon", "instrument", "mono")
SCHEMES = {
    "neon": ("#eaf5ff", "#92aac4", "#64e4ff", "#b5a7ff", "#ffd182", "#69ebbf", "#ff9b9e"),
    "instrument": ("#f2efe5", "#b2b5a1", "#bede9f", "#ddc19b", "#f2d891", "#b9e7ca", "#ffae95"),
    "mono": ("#ffffff", "#b8b8b8", "#ffffff", "#ffffff", "#ffffff", "#ffffff", "#ffffff"),
}


@dataclass(frozen=True)
class Tone:
    head: str
    dim: str
    cyan: str
    iris: str
    amber: str
    ready: str
    alarm: str


def safe(value: object, limit: int = 100) -> str:
    raw = str(value)[:limit]
    return "".join(char if char.isprintable() else "?" for char in raw)


def value_or(value: object, precision: int = 1, suffix: str = "") -> str:
    return f"{value:.{precision}f}{suffix}" if type(value) in {int, float} else "--"


def duration(value: object) -> str:
    if type(value) not in {int, float}:
        return "--:--"
    minutes, seconds = divmod(int(value), 60)
    return f"{minutes:02d}:{seconds:02d}"


def rule(fraction: float | None, width: int, ascii_mode: bool) -> str:
    fill = round(max(0.0, min(1.0, fraction or 0.0)) * width)
    on, off = ("#", "-") if ascii_mode else ("━", "┄")
    return on * fill + off * (width - fill)


def window_for_plot(values: Any, pixels: int) -> list[float | None]:
    """Spread available sample cells across the viewport without filling gaps."""
    samples = list(values)[-96:]
    if not samples:
        return []
    if len(samples) == 1:
        return samples
    return [samples[round(index * (len(samples) - 1) / max(1, pixels - 1))]
            for index in range(pixels)]


def scale_for(track: str, values: Any, target: float | None) -> tuple[int, int]:
    measured = [value for value in values if value is not None]
    if target is not None:
        measured.append(target)
    if not measured:
        return SCALES[track]
    minimum, maximum = min(measured), max(measured)
    span = max(MIN_SPANS[track], (maximum - minimum) * 1.25)
    center = (minimum + maximum) / 2
    step = 2 if track != "hotend" else 5
    return math.floor((center - span / 2) / step) * step, math.ceil((center + span / 2) / step) * step


class Parallax(App[None]):
    """A thermal field held in focus, surrounded by secondary signal panels."""

    TITLE = "Klipipe / Parallax"
    AUTO_FOCUS = None
    CSS = """
    Screen {
        background: #0a1325;
        color: #eaf5ff;
        layout: vertical;
    }
    Static { height: auto; }
    Screen.instrument { background: #151b17; color: #f2efe5; }
    Screen.mono { background: #080808; color: #ffffff; }

    #masthead {
        height: 2;
        padding: 0 2;
        background: #172941;
        content-align: left middle;
    }
    #viewnav {
        height: 2;
        padding: 0 2;
        background: #101f33;
        content-align: left middle;
    }
    #board {
        height: 1fr;
        padding: 0 1;
    }
    #main {
        width: 2fr;
        height: 1fr;
    }
    #thermal {
        height: 1fr;
        padding: 0 1;
        border: round #4298b8;
        border-title-color: #74e2f3;
        border-title-style: bold;
        background: #0e1a30;
    }
    #bands {
        height: 5;
    }
    .band {
        width: 1fr;
        height: 1fr;
        padding: 0 1;
        border: round #304864;
        border-title-color: #a6beda;
        background: #0e1a30;
    }
    .band.selected {
        border: round #52a9cb;
        border-title-color: #64e4ff;
        border-title-style: bold;
    }
    #rail {
        width: 1fr;
        height: 1fr;
    }
    .rail-card {
        height: 1fr;
        padding: 0 1;
        border: round #344c66;
        border-title-color: #b6c8df;
        border-title-style: bold;
        background: #101f33;
    }
    #rail-events { height: 1fr; }
    #ends {
        height: 2;
        padding: 0 2;
        background: #172941;
        content-align: left middle;
    }
    #special {
        height: 1fr;
        padding: 0 1;
        display: none;
    }
    #special.visible { display: block; }
    #board.hidden { display: none; }
    #page {
        height: 1fr;
        border: round #52a9cb;
        padding: 0 1;
        background: #0e1a30;
    }
    #entry {
        height: 3;
        border: round #52a9cb;
        padding: 0 1;
        background: #101f33;
        display: none;
    }
    #entry.visible { display: block; }
    #rail.hidden, #bands.hidden, #rail-events.hidden { display: none; }

    .medium #rail { width: 28; }
    .medium #bands { height: 4; }
    .medium #rail-events { display: none; }
    .compact #rail { display: none; }
    .compact #masthead, .compact #viewnav, .compact #ends { height: 1; padding: 0 1; }
    .compact #board, .compact #special { padding: 0; }
    .compact #bands { height: 4; }
    .compact .band, .compact #thermal { padding: 0; }
    .micro #bands { display: none; }
    .micro #viewnav { display: none; }
    .focus #rail { display: none; }
    .focus #bands { height: 4; }

    .instrument #masthead, .instrument #ends { background: #303b2e; }
    .instrument #viewnav, .instrument .rail-card, .instrument #entry { background: #263228; }
    .instrument #thermal, .instrument .band, .instrument #page { background: #1a251c; }
    .instrument #thermal, .instrument .band.selected, .instrument #page, .instrument #entry {
        border: round #a3b68a;
        border-title-color: #c9dfad;
    }
    .instrument .band, .instrument .rail-card { border-title-color: #b1c39b; }
    .mono #masthead, .mono #ends { background: #242424; }
    .mono #viewnav, .mono .rail-card, .mono #entry { background: #181818; }
    .mono #thermal, .mono .band, .mono #page { background: #111111; }
    .mono #thermal, .mono .band, .mono .rail-card, .mono #page, .mono #entry {
        border: round #9e9e9e;
        border-title-color: #eeeeee;
    }
    .ascii #thermal, .ascii .band, .ascii .rail-card, .ascii #page, .ascii #entry {
        border: ascii #818e9a;
    }
    """

    BINDINGS = [
        Binding("q", "quit", show=False),
        Binding("ctrl+q", "quit", show=False, priority=True),
        Binding("ctrl+c", "interrupt", show=False, priority=True),
        Binding("d", "view('dashboard')", "Flight deck"),
        Binding("c", "view('console')", "Console"),
        Binding("o", "view('observation')", "Signal log"),
        Binding("f", "focus_track", "Thermal focus"),
        Binding("right", "track(1)", show=False),
        Binding("left", "track(-1)", show=False),
        Binding("t", "cycle_tone", "Theme"),
        Binding("x", "disclosure", "Disclose text"),
        Binding("i", "edit_draft", "Edit"),
        Binding("escape", "escape", show=False, priority=True),
        Binding("question_mark", "help_screen", "Keys"),
    ]

    def __init__(self, options: Any) -> None:
        super().__init__()
        self.options = options
        self.demo = Demo(options.seed, options.scenario)
        self.neon_theme = "mono" if "NO_COLOR" in os.environ else options.theme
        self.tone = Tone(*SCHEMES[self.neon_theme])
        self.ascii_mode = options.ascii
        self.view_name = "dashboard"
        self.track_index = 0
        self.isolate_track = False
        self.disclose_text = False
        self.mock = deque(maxlen=8)
        self.has_received_frame = False
        self.widgets: dict[str, Static] = {}

    def compose(self) -> ComposeResult:
        yield Static(id="masthead")
        yield Static(id="viewnav")
        with Horizontal(id="board"):
            with Vertical(id="main"):
                yield Static(id="thermal")
                with Horizontal(id="bands"):
                    for name in TRACKS:
                        yield Static(id=name, classes="band")
            with Vertical(id="rail"):
                yield Static(id="rail-job", classes="rail-card")
                yield Static(id="rail-health", classes="rail-card")
                yield Static(id="rail-events", classes="rail-card")
        with Vertical(id="special"):
            yield Static(id="page")
            yield Input(placeholder="Type a synthetic command and press Enter", id="entry",
                        max_length=256)
        yield Static(id="ends")

    def on_mount(self) -> None:
        self.widgets = {name: self.query_one("#" + name, Static)
                        for name in ("masthead", "viewnav", "thermal", "ends", *TRACKS,
                                     "rail-job", "rail-health", "rail-events", "page")}
        for widget, title in {"rail-job": "  FLIGHT PLAN  ", "rail-health": "  DATALINK  ",
                              "rail-events": "  RECENT SIGNAL  "}.items():
            self.widgets[widget].border_title = title
        self.set_tone(self.neon_theme)
        self.screen.set_class(self.ascii_mode, "ascii")
        self.screen.set_focus(None)
        self.update_geometry()
        self.set_interval(1 / self.options.fps, self.step)
        self.call_after_refresh(self.refresh_panels)

    def on_resize(self, event: events.Resize) -> None:
        if not self.widgets:
            return
        self.update_geometry()
        mark(self.options, "resize", width=event.size.width, height=event.size.height)
        self.call_after_refresh(self.refresh_panels)

    def update_geometry(self) -> None:
        width = self.size.width
        self.screen.set_class(58 <= width < 100, "medium")
        self.screen.set_class(width < 58, "compact")
        self.screen.set_class(width < 36 or self.size.height < 17, "micro")
        self.screen.set_class(self.isolate_track, "focus")

    def set_tone(self, name: str) -> None:
        self.screen.remove_class(*THEMES)
        self.screen.add_class(name)
        self.tone = Tone(*SCHEMES[name])

    def step(self) -> None:
        self.demo.advance()
        self.refresh_panels()

    def refresh_panels(self) -> None:
        if not self.widgets:
            return
        frame = self.demo.frame
        self.draw_chrome(frame)
        if self.view_name == "dashboard":
            self.draw_dashboard(frame)
        else:
            self.draw_workspace(frame)
        if not self.has_received_frame:
            mark(self.options, "first")
            self.has_received_frame = True
        mark(self.options, "frame")

    def draw_chrome(self, frame: Any) -> None:
        c = self.tone
        width = self.size.width
        masthead = Text()
        masthead.append("KliPipe", style=f"bold {c.head}")
        masthead.append("  /  PARALLAX" if width >= 40 else " / PX", style=f"bold {c.cyan}")
        if width >= 80:
            masthead.append("   VESSEL CONTROL" if self.isolate_track else "   FLIGHT SYSTEMS",
                            style=c.dim)
        masthead.append("   SYNTHETIC" if width >= 51 else "  SIMULATED", style=f"bold {c.amber}")
        self.widgets["masthead"].update(masthead)

        nav = Text()
        if width >= 62:
            for key, page in (("D", "dashboard"), ("C", "console"), ("O", "observation")):
                selected = self.view_name == page
                nav.append(f" {key} ", style=f"bold {c.cyan}" if selected else c.dim)
                nav.append(VIEWS[page].upper() + "    ", style=f"bold {c.head}" if selected else c.dim)
            nav.append("F  THERMAL ISOLATION" if not self.isolate_track else "F  RETURN TO DECK",
                       style=c.iris)
        else:
            nav.append("D Deck  C Console  O Signals  F Focus", c.dim)
        self.widgets["viewnav"].update(nav)

        connection = safe(frame.connection, 18).upper()
        is_down = self.options.scenario == "disconnected" or any(term in connection for term in ("OFF", "DISCON", "LOSS"))
        foot = Text()
        foot.append("[DOWN] " if is_down else "[LINK] ", style=f"bold {c.alarm if is_down else c.ready}")
        if width >= 64:
            foot.append(f"{connection}   {self.neon_theme.upper()}   ", c.dim)
        if width >= 46:
            foot.append("< > TRACK   F FOCUS   T THEME   ", c.head)
        foot.append("? KEYS  Q EXIT", c.head)
        self.widgets["ends"].update(foot)

    def thermal_value(self, channel: Any) -> str:
        return value_or(channel.current, suffix=" C" if self.ascii_mode else " °C")

    def draw_dashboard(self, frame: Any) -> None:
        c = self.tone
        track = TRACKS[self.track_index]
        channel = self.demo.channels[track]
        panel = self.widgets["thermal"]
        panel.border_title = f"  0{self.track_index + 1} / THERMAL FIELD  "
        plot_width = max(8, panel.content_size.width - 5)
        compact = self.size.width < 58
        content_rows = panel.content_size.height
        chart_rows = max(1, min(content_rows - 5, 19))
        data = Text(no_wrap=True, overflow="crop")
        data.append(TITLES[track] + "   ", style=f"bold {c.iris}")
        data.append(self.thermal_value(channel), style=f"bold {c.head}")
        quality = safe(channel.quality, 18).upper()
        target = value_or(channel.target, suffix="C")
        if not compact:
            data.append(f"   SET {target}   [{quality}]", style=c.dim)
        else:
            data.append(f"\nSET {target}   [{quality}]", style=c.dim)
        data.append("\n\n" if chart_rows >= 4 else "\n")
        history = self.demo.samples[track]
        series = window_for_plot(history, plot_width if self.ascii_mode else plot_width * 2)
        lo, hi = scale_for(track, series, channel.target)
        lines = braille(series, plot_width, chart_rows, lo, hi,
                        target=channel.target, ascii=self.ascii_mode)
        if isinstance(lines, str):
            lines = lines.splitlines()
        for row, line in enumerate(lines):
            marks = {0: hi, chart_rows // 2: (hi + lo) // 2, chart_rows - 1: lo}
            edge = marks.get(row, "")
            data.append(f"{edge:>3} ", c.dim)
            data.append(str(line), c.cyan)
            data.append("\n")
        if content_rows >= 6:
            data.append("    OLDER " if not compact else "    PAST ", c.dim)
            data.append("-" * max(3, min(plot_width - 12, 14)), c.dim)
            data.append("> NOW" if self.ascii_mode else "› NOW", style=f"bold {c.head}")
            if not compact:
                data.append("    C / TARGET REFERENCE" if self.ascii_mode else "    °C / TARGET REFERENCE", c.dim)
        panel.update(data)

        for key in TRACKS:
            widget = self.widgets[key]
            sensor = self.demo.channels[key]
            widget.set_class(key == track, "selected")
            short = {"hotend": "NOZZLE", "bed": "BED", "chamber": "AIR"}[key]
            widget.border_title = f" {short} "
            band = Text(self.thermal_value(sensor), style=f"bold {c.head}")
            if widget.content_size.height > 1:
                if compact:
                    band.append("\n" + safe(sensor.quality, 8).upper(), c.dim)
                else:
                    history_width = max(3, widget.content_size.width - 1)
                    band.append("\n" + spark(self.demo.samples[key], history_width,
                                                ascii=self.ascii_mode), c.cyan)
            widget.update(band)
        self.draw_rail(frame)

    def draw_rail(self, frame: Any) -> None:
        c = self.tone
        job = self.widgets["rail-job"]
        width = max(8, job.content_size.width)
        progress = frame.progress
        ratio = progress / 100 if isinstance(progress, (int, float)) and progress > 1 else progress
        line = Text(safe(frame.job or "NO JOB", width), style=f"bold {c.head}")
        line.append("\n" + safe(frame.state, width).upper(), c.dim)
        line.append("\n" + rule(ratio, max(3, width - 6), self.ascii_mode), c.iris)
        line.append(f" {ratio * 100:>3.0f}%" if type(ratio) in {int, float} else " --%", c.head)
        line.append(f"\n{duration(frame.elapsed)} elapsed", c.dim)
        line.append(f"\n{duration(frame.eta)} est. remaining", c.dim)
        job.update(line)

        link = Text()
        for label, item in (
            ("LINK", value_or(frame.latency, 0, " ms")),
            ("AGE", value_or(frame.age, 1, " s")),
            ("HOST CPU", value_or(frame.cpu, 0, "%")),
            ("MEMORY", value_or(frame.memory, 0, "%")),
            ("MCU", value_or(frame.mcu, 0, "%")),
            ("FAN", value_or(frame.fan, 0, "%")),
        ):
            link.append(f"{label:<9}", c.dim)
            link.append(item + "\n", style=f"bold {c.head}")
        self.widgets["rail-health"].update(link)

        recent = Text()
        count = max(1, min(self.widgets["rail-events"].content_size.height, 5))
        for event in list(self.demo.events)[-count:]:
            recent.append(f"{event.tick:04}  ", c.dim)
            recent.append(safe(event.source, 10).upper().ljust(11), c.cyan)
            recent.append(safe(event.kind, max(6, width - 18)).upper() + "\n", c.head)
        self.widgets["rail-events"].update(recent)

    def draw_workspace(self, frame: Any) -> None:
        c = self.tone
        data = Text()
        if self.view_name == "help":
            self.widgets["page"].border_title = "  PARALLAX KEYS  "
            for key, hint in (("D", "Flight deck"), ("C", "Console"), ("O", "Signal log"),
                              ("F", "Isolate thermal track"), ("< >", "Choose thermal track"),
                              ("X", "Toggle synthetic payload visibility"), ("I", "Edit a mock draft"),
                              ("T", "Cycle theme"), ("ESC", "Back"), ("Q", "Exit")):
                data.append(key.ljust(5), f"bold {c.cyan}")
                data.append(hint + "\n", c.head)
        else:
            show_console = self.view_name == "console"
            self.widgets["page"].border_title = "  LOCAL CONSOLE  " if show_console else "  INDEPENDENT SIGNALS  "
            data.append("SIMULATED CONTENT   ", style=f"bold {c.amber}")
            data.append("TEXT ON\n\n" if self.disclose_text else "METADATA ONLY\n\n", c.dim)
            count = max(1, min(self.widgets["page"].content_size.height - 4, 12))
            for event in list(self.demo.events)[-count:]:
                data.append(f"{event.tick:04}  ", c.dim)
                data.append(safe(event.source, 14) + "  ", style=f"bold {c.cyan}")
                data.append((safe(event.text) if self.disclose_text else safe(event.kind)) + "\n", c.head)
            if show_console:
                for command in self.mock:
                    data.append("MOCK ACK  ", style=f"bold {c.ready}")
                    data.append(command + "\n", c.head)
                data.append("\nI EDIT DRAFT   ENTER MOCK SUBMIT", c.dim)
            else:
                data.append("\nX TOGGLE SIMULATED TEXT", c.dim)
        self.widgets["page"].update(data)

    def action_focus_track(self) -> None:
        self.action_view("dashboard")
        self.isolate_track = not self.isolate_track
        self.update_geometry()
        mark(self.options, "input")
        self.call_after_refresh(self.refresh_panels)

    def action_track(self, direction: int) -> None:
        if self.view_name == "dashboard":
            self.track_index = (self.track_index + direction) % len(TRACKS)
            mark(self.options, "input")
            self.refresh_panels()

    def action_view(self, name: str) -> None:
        self.view_name = name
        dashboard = name == "dashboard"
        self.query_one("#board").set_class(not dashboard, "hidden")
        self.query_one("#special").set_class(not dashboard, "visible")
        self.query_one("#entry").set_class(name == "console", "visible")
        self.screen.set_focus(None)
        mark(self.options, "input")
        self.call_after_refresh(self.refresh_panels)

    def action_cycle_tone(self) -> None:
        if "NO_COLOR" not in os.environ:
            self.neon_theme = THEMES[(THEMES.index(self.neon_theme) + 1) % len(THEMES)]
            self.set_tone(self.neon_theme)
            mark(self.options, "input")
            self.refresh_panels()

    def action_disclosure(self) -> None:
        self.disclose_text = not self.disclose_text
        mark(self.options, "input")
        self.refresh_panels()

    def action_help_screen(self) -> None:
        self.action_view("help")

    def action_edit_draft(self) -> None:
        if self.view_name == "console":
            self.query_one("#entry", Input).focus()

    def action_interrupt(self) -> None:
        self.exit(return_code=130)

    def action_escape(self) -> None:
        if isinstance(self.focused, Input):
            self.screen.set_focus(None)
        elif self.view_name != "dashboard":
            self.action_view("dashboard")
        elif self.isolate_track:
            self.action_focus_track()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if self.view_name == "console" and event.value.strip():
            self.mock.append(safe(event.value))
            event.input.value = ""
            self.screen.set_focus(None)
            mark(self.options, "input")
            self.refresh_panels()


def run(options: Any) -> int:
    app = Parallax(options)
    exit_status = 0

    def stop(signum: int) -> None:
        nonlocal exit_status
        exit_status = 128 + signum
        app.exit()

    install_signals(stop)
    app.run(mouse=False)
    return exit_status or app.return_code or 0
