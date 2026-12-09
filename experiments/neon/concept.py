"""PHASEGLASS, a synthetic instrument cluster drawn with curses."""

from __future__ import annotations

import curses
import os
from pathlib import Path
import sys
import time
import unicodedata
from collections import deque
from copy import deepcopy

from graphs import braille, spark
from model import Demo
from trace import install_signals, mark
from workbench_views import afterimage, console, palette
from workspace import Workspace


ROOT = Path(__file__).resolve().parents[2]


CHANNELS = ("hotend", "bed", "chamber")
RANGES = {"hotend": (0, 270), "bed": (0, 110), "chamber": (0, 75)}
THEMES = ("neon", "instrument", "mono")

# Background, outline, main type, quiet type, live, target, warn, accent.
NEON_256 = (234, 60, 255, 245, 80, 221, 203, 141)
INSTRUMENT_256 = (235, 102, 230, 145, 187, 179, 167, 151)
NEON_BASIC = (0, 4, 7, 7, 6, 3, 1, 5)
INSTRUMENT_BASIC = (0, 2, 7, 7, 2, 3, 1, 6)
ROLES = ("base", "edge", "type", "dim", "live", "target", "warn", "accent")
EDITOR_KEYS = {
    curses.KEY_LEFT: "left", curses.KEY_RIGHT: "right", curses.KEY_HOME: "home",
    curses.KEY_END: "end", curses.KEY_UP: "up", curses.KEY_DOWN: "down",
    curses.KEY_DC: "delete", curses.KEY_BACKSPACE: "backspace",
}
CASES = ("rounding", "mixed", "restored", "leaked")
ASCII_SYMBOLS = str.maketrans({"—": "-", "–": "-", "◇": "*", "·": ".", "↗": "T",
                                "°": " ", "↑": "^", "↓": "v", "×": "x", "…": "~"})


def safe_text(value):
    text = str(value)
    if text.isprintable():
        return text
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def cell_width(char):
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def cells(text):
    return len(text) if text.isascii() else sum(map(cell_width, text))


def clip(text, width):
    if width <= 0:
        return ""
    if text.isascii():
        return text[:width]
    result = []
    for ch in text:
        size = cell_width(ch)
        if size > width:
            break
        result.append(ch)
        width -= size
    return "".join(result)


class Screen:
    def __init__(self, window, ascii_mode=False):
        self.window = window
        self.ascii = ascii_mode
        self.h, self.w = window.getmaxyx()
        self.theme("mono")

    def theme(self, name):
        if name == "mono" or os.environ.get("NO_COLOR") is not None or not curses.has_colors():
            self.styles = {
                "base": curses.A_NORMAL, "edge": curses.A_DIM, "type": curses.A_BOLD,
                "dim": curses.A_DIM, "live": curses.A_BOLD, "target": curses.A_NORMAL,
                "warn": curses.A_BOLD | curses.A_UNDERLINE, "accent": curses.A_BOLD,
            }
        else:
            colors = (INSTRUMENT_256 if name == "instrument" else NEON_256) if curses.COLORS >= 256 else (
                INSTRUMENT_BASIC if name == "instrument" else NEON_BASIC)
            self.styles = {}
            for index, (role, color) in enumerate(zip(ROLES, colors), 1):
                curses.init_pair(index, color, colors[0])
                standout = curses.A_BOLD if role in ("type", "live", "warn", "accent") else 0
                self.styles[role] = curses.color_pair(index) | standout
        self.window.bkgd(" ", self.styles["base"])

    @property
    def hr(self):
        return "-" if self.ascii else "─"

    @property
    def vr(self):
        return "|" if self.ascii else "│"

    def put(self, y, x, value, role="type", width=None, trusted=False):
        if not (0 <= y < self.h and 0 <= x < self.w):
            return
        limit = self.w - x - (y == self.h - 1)
        if width is not None:
            limit = min(limit, width)
        text = str(value) if trusted else safe_text(value)
        if self.ascii:
            text = text.translate(ASCII_SYMBOLS).encode("ascii", "replace").decode()
        shown = clip(text, limit)
        if shown:
            try:
                self.window.addstr(y, x, shown, self.styles[role])
            except curses.error:
                # Terminal size can change between getmaxyx and a write.
                pass

    def rule(self, y, x, n, role="edge"):
        self.put(y, x, self.hr * n, role)

    def panel(self, y, x, h, w, title, role="live"):
        if h < 3 or w < 7:
            return
        corners = "++++" if self.ascii else "╭╮╰╯"
        self.put(y, x, corners[0] + self.hr * (w - 2) + corners[1], "edge")
        for row in range(1, h - 1):
            self.put(y + row, x, self.vr, "edge")
            self.put(y + row, x + w - 1, self.vr, "edge")
        self.put(y + h - 1, x, corners[2] + self.hr * (w - 2) + corners[3], "edge")
        self.put(y, x + 2, f" {title} ", role, width=w - 4)

    def right(self, y, stop, text, role="dim", floor=0):
        available = stop - floor
        if available <= 0:
            return
        shown = clip(safe_text(text), available)
        self.put(y, stop - cells(shown), shown, role, width=available)


def duration(seconds):
    if not isinstance(seconds, (float, int)):
        return "—"
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02}:{minutes:02}:{secs:02}" if hours else f"{minutes:02}:{secs:02}"


def numeric(value, unit="", decimals=0):
    if not isinstance(value, (float, int)):
        return "—"
    return f"{value:.{decimals}f}{unit}"


def bar(value, width, ascii_mode):
    if not isinstance(value, (float, int)):
        return "-" * width
    count = min(width, max(0, round(value * width)))
    return (("#" if ascii_mode else "━") * count + ("." if ascii_mode else "·") * (width - count))


class Phaseglass:
    def __init__(self, screen, options):
        self.s = Screen(screen, options.ascii)
        self.s.theme(options.theme)
        self.options = options
        self.demo = Demo(options.seed, options.scenario)
        self.workspace = Workspace(self.demo, ROOT)
        self.console_warning = ""
        self.observation_filter = 0
        self.editing = False
        self.query = ""
        self.query_cursor = 0
        self.match_index = 0
        self.comparison_case = 0
        self.comparisons = {}
        self.frozen = None
        self.page = "deck"
        self.channel = 0
        self.autoscale = True
        self.disclose = False
        self.scroll = 0
        self.theme = options.theme
        self.host_samples = deque(maxlen=150)
        self.finished = False
        self.exit_status = 0
        self.frame_count = 0

    @property
    def shown(self):
        return self.frozen if self.frozen is not None else self.demo

    def quit(self, signum=None):
        self.finished = True
        if signum is not None:
            self.exit_status = 128 + signum

    def key(self, key):
        if key == "\x11":
            self.quit()
        elif self.page == "console" and self.editing:
            self.console_key(key)
        elif self.page == "palette" and self.palette_key(key):
            return
        elif key == "q":
            self.quit()
        elif key == "d":
            self.page = "deck"
        elif key == "f":
            self.page = "deck" if self.page == "focus" else "focus"
        elif key == "o":
            self.page, self.scroll = "observer", 0
        elif key == "c":
            self.page, self.scroll, self.editing = "console", 0, False
        elif key == "p":
            self.page, self.editing = "palette", False
            self.query, self.query_cursor, self.match_index = "", 0, 0
        elif key == "a":
            self.page = "afterimage"
        elif key == "i" and self.page == "console":
            self.editing = True
        elif key in ("[", "]") and self.page == "afterimage":
            self.comparison_case = (self.comparison_case + (1 if key == "]" else -1)) % len(CASES)
        elif key in ("?", "h"):
            self.page = "help"
        elif key == "s":
            self.autoscale = not self.autoscale
        elif key == "v":
            self.disclose = self.workspace.toggle_observation_text()
        elif key == "x" and self.page == "observer":
            self.observation_filter = (self.observation_filter + 1) % 4
            self.scroll = 0
        elif key == "t":
            self.theme = THEMES[(THEMES.index(self.theme) + 1) % len(THEMES)]
            self.s.theme(self.theme)
        elif key == " ":
            self.frozen = deepcopy(self.demo) if self.frozen is None else None
        elif key in ("1", "2", "3"):
            self.channel = int(key) - 1
        elif key in (curses.KEY_UP, curses.KEY_DOWN):
            step = -1 if key == curses.KEY_UP else 1
            if self.page in ("observer", "console"):
                self.scroll = max(0, min(len(self.shown.events), self.scroll - step))
            else:
                self.channel = (self.channel + step) % len(CHANNELS)

    def console_key(self, key):
        result = None
        if self.workspace.pasting:
            if isinstance(key, str):
                result = self.workspace.edit(key)
        elif key == "\t":
            self.editing = False
        elif key == "\x07":
            reply = self.workspace.submit()
            if reply:
                self.console_warning = ""
                mark(self.options, "submit", count=self.workspace.request_count,
                     size=len(self.workspace.endpoint.requests[-1]))
        elif key in EDITOR_KEYS:
            result = self.workspace.edit(EDITOR_KEYS[key])
        elif isinstance(key, str):
            result = self.workspace.edit(key)
        if result and result[0] == "warning":
            self.console_warning = result[1]

    def palette_key(self, key):
        if key == "i" and not self.editing:
            self.editing = True
        elif key in ("\t", "\x1b") and self.editing:
            self.editing = False
        elif key in (curses.KEY_UP, curses.KEY_DOWN):
            matches = self.workspace.suggest(self.query)
            delta = 1 if key == curses.KEY_DOWN else -1
            self.match_index = max(0, min(len(matches) - 1, self.match_index + delta))
        elif key in ("\n", "\r", curses.KEY_ENTER):
            matches = self.workspace.suggest(self.query)
            if matches and self.workspace.choose(matches[min(self.match_index, len(matches) - 1)][0]):
                self.page, self.editing = "console", False
        elif self.editing:
            if key in (curses.KEY_BACKSPACE, "\b", "\x7f") and self.query_cursor:
                self.query = self.query[:self.query_cursor - 1] + self.query[self.query_cursor:]
                self.query_cursor -= 1
            elif key == curses.KEY_LEFT:
                self.query_cursor = max(0, self.query_cursor - 1)
            elif key == curses.KEY_RIGHT:
                self.query_cursor = min(len(self.query), self.query_cursor + 1)
            elif (isinstance(key, str) and key.isascii() and (key.isalnum() or key == "_")
                  and len(self.query) < 64):
                self.query = self.query[:self.query_cursor] + key + self.query[self.query_cursor:]
                self.query_cursor += 1
            self.match_index = 0
        else:
            return False
        return True

    def workbench(self):
        screen = self.s
        if self.page == "console":
            output = [f"{event.tick:04} {'LOCAL' if event.source == 'mock' else 'LIVE'}  "
                      f"{event.text or 'response · metadata only'}" for event in self.workspace.console()]
            if self.console_warning:
                output.append(f"Draft · {self.console_warning}")
            if self.scroll:
                offset = min(self.scroll, max(0, len(output) - 1))
                output = output[:len(output) - offset] + [f"History · {offset} newer records"]
            console(screen, self.workspace.draft, self.workspace.cursor,
                    self.editing, output, self.workspace.request_count)
        elif self.page == "palette":
            palette(screen, self.query, self.query_cursor, self.editing,
                    self.workspace.suggest(self.query), self.match_index, self.workspace.catalog_status)
        elif self.page == "afterimage":
            case = CASES[self.comparison_case]
            if case not in self.comparisons:
                self.comparisons[case] = self.workspace.afterimage(case)
            comparison = self.comparisons[case]
            rows = [(row.field.removeprefix("gcode_move."), row.before or "—", row.after or "—",
                     "changed · rounding" if row.rounding else row.disposition)
                    for row in comparison.rows]
            count_line = comparison.output.strip().splitlines()[-1]
            disposition = f"{count_line} · code {comparison.code}"
            afterimage(screen, case, comparison.before_at, comparison.after_at, rows, disposition)
        else:
            self.dashboard()

    def header(self):
        s = self.s
        frame = self.shown.frame
        compact = s.w < 65
        connection = str(frame.connection).upper()
        state = str(frame.state).upper()
        symbol = "!" if ("DISCONNECT" in connection or "OFFLINE" in connection) else "◇"
        s.put(0, 1, "PHASEGLASS", "accent")
        if s.w >= 36:
            s.put(0, 12, " / KliPipe" if compact else " / KliPipe NEON", "dim")
        s.right(0, s.w - 1, "SYNTHETIC" if compact else "SYNTHETIC TELEMETRY", "target",
                23 if s.w >= 36 else 13)
        detail = f"{symbol} {connection} · {state}"
        freeze = "HOLD" if self.frozen is not None else f"{self.options.fps} fps max"
        if s.w < 36:
            s.put(1, 1, detail, "warn" if symbol == "!" else "live", width=s.w - 2)
            if self.frozen is not None:
                s.right(1, s.w - 1, freeze, "target", cells(detail) + 2)
        else:
            s.put(1, 1, detail, "warn" if symbol == "!" else "live", width=s.w - 14)
            theme = f"{self.theme.upper()} / " if s.w >= 68 else ""
            s.right(1, s.w - 1, f"{theme}{freeze} / {frame.tick:04d}", "dim", max(20, s.w - 40))
        s.rule(2, 0, s.w)

    def footer(self):
        s = self.s
        s.rule(s.h - 2, 0, s.w)
        if self.editing and self.page == "console":
            legend = "Tab leave  ^G Send  ↑↓ Recall"
        elif self.editing and self.page == "palette":
            legend = "Tab leave  Enter copy  ↑↓ Select"
        elif s.w >= 70:
            legend = ("d Deck  f Scope  c Console  o Observe  p Palette  a Afterimage  t Theme  ? Help  q Exit"
                      if s.w >= 91 else "d Deck f Scope c Console o Obs p Palette a Diff t Theme ? q")
        elif s.w >= 43:
            legend = "d Deck  c Con  o Obs  p Pal  a Diff  ? Keys"
        elif s.w >= 40:
            legend = "d Deck c Con o Obs p Pal a Diff ? q"
        else:
            legend = "d Deck c/o/p/a ? Help q Exit"
        s.put(s.h - 1, 1, legend, "accent")

    def range_for(self, key, readings, target):
        if not self.autoscale:
            return RANGES[key]
        values = [reading for reading in readings if isinstance(reading, (int, float))]
        if isinstance(target, (int, float)):
            values.append(target)
        if not values:
            return RANGES[key]
        lo, hi = min(values), max(values)
        pad = max(2, (hi - lo) * 0.16)
        return max(0, lo - pad), hi + pad

    def scope(self, key, y, x, h, w, active=False):
        s = self.s
        if h < 6 or w < 16:
            return
        sensor = self.shown.channels[key]
        current = sensor.current
        quality = str(sensor.quality).upper()
        bad = quality in ("STALE", "UNAVAILABLE", "MISSING") or current is None
        title = str(sensor.label).upper()
        s.panel(y, x, h, w, title, "accent" if active else ("warn" if bad else "live"))
        unit = "C" if s.ascii else "°C"
        current_label = numeric(current, unit, 1)
        s.put(y + 1, x + 2, current_label, "warn" if bad else "type", width=w - 4)
        target = sensor.target
        target_label = (("T " if s.ascii else "↗ ") + numeric(target, unit)
                        if target is not None else "NO TARGET")
        if cells(current_label) + cells(target_label) + 5 <= w:
            s.right(y + 1, x + w - 2, target_label, "target", x + 2)
        readings = list(self.shown.samples.get(key, ()))
        low, high = self.range_for(key, readings, target)
        graph_h = h - 4
        graph_w = w - 4
        rows = braille(readings, graph_w, graph_h, low, high, target=target, ascii=s.ascii)
        if isinstance(rows, str):
            rows = rows.splitlines()
        ref_row = round((high - target) * (graph_h - 1) / (high - low)) if isinstance(target, (int, float)) else -1
        for index, row in enumerate(rows[:graph_h]):
            role = "target" if index == ref_row else ("dim" if bad else "live")
            s.put(y + 2 + index, x + 2, row, role, width=graph_w)
        if not any(value is not None for value in readings):
            s.put(y + 2 + graph_h // 2, x + 2, "NO SAMPLES", "warn", width=graph_w)
        scale = f"{low:.0f}–{high:.0f}{unit}" if not s.ascii else f"{low:.0f}-{high:.0f}C"
        s.put(y + h - 2, x + 2, scale, "dim", width=w - 4)
        status = quality if bad else ("AUTO" if self.autoscale else "FIXED")
        if cells(scale) + len(status) + 5 <= w:
            s.right(y + h - 2, x + w - 2, status, "warn" if bad else "dim", x + 2)
        if not bad and isinstance(target, (int, float)) and w >= 32:
            delta = f"{current - target:+.1f}" + (" C" if s.ascii else "°")
            s.put(y + h - 2, x + (w - cells(delta)) // 2, delta, "target")

    def job_panel(self, y, x, h, w):
        s = self.s
        frame = self.shown.frame
        s.panel(y, x, h, w, "JOB / RUN", "accent")
        job = frame.job or "No active job"
        if cells(job) > w - 4:
            job = clip(job, w - 5) + "~"
        s.put(y + 1, x + 2, job, "type", width=w - 4)
        progress = numeric(frame.progress, "%", 1)
        fraction = frame.progress / 100 if isinstance(frame.progress, (int, float)) else None
        s.put(y + 2, x + 2, bar(fraction, max(1, w - 13), s.ascii), "live", width=w - 4)
        s.right(y + 2, x + w - 2, progress, "type", x + 2)
        if h >= 6:
            s.put(y + 3, x + 2, f"ELAPSED {duration(frame.elapsed)}", "dim", width=w - 4)
            s.put(y + 4, x + 2, f"EST REM {duration(frame.eta)}", "dim", width=w - 4)
        if h >= 8:
            s.put(y + 6, x + 2, "JOB TIMING · SIM ESTIMATE", "target", width=w - 4)

    def host_panel(self, y, x, h, w):
        s = self.s
        frame = self.shown.frame
        s.panel(y, x, h, w, "HOST / SAMPLE")
        entries = (
            ("CPU", numeric(frame.cpu, "%")), ("RAM", numeric(frame.memory, "%")),
            ("MCU", numeric(frame.mcu, "%")), ("FAN", numeric(frame.fan, "%")),
            ("RTT", numeric(frame.latency, " ms", 1)), ("AGE", numeric(frame.age, " s", 1)),
        )
        if h <= 7:
            for index in range(0, len(entries), 2):
                left, right = entries[index:index + 2]
                row = y + index // 2 + 1
                s.put(row, x + 2, " ".join(left), "type", width=(w - 4) // 2)
                s.right(row, x + w - 2, " ".join(right), "dim", x + w // 2)
            if self.host_samples:
                s.put(y + 5, x + 2, spark(self.host_samples, w - 4, ascii=s.ascii), "live", width=w - 4)
        else:
            for offset, (label, value) in enumerate(entries, 1):
                s.put(y + offset, x + 2, label, "dim", width=w - 4)
                s.right(y + offset, x + w - 2, value, "type", x + 7)
                if label == "CPU" and self.host_samples and w >= 24:
                    graph = spark(self.host_samples, max(1, w - 16), ascii=s.ascii)
                    s.put(y + offset, x + 7, graph, "live", width=w - 16)

    def event_label(self, event):
        source = str(event.source).lower()
        kind = str(event.kind)
        if "gap" in kind or "fail" in kind or "disconnect" in kind:
            return "!", "warn"
        if "history" in source or "store" in source or "command" in kind:
            return "H", "target"
        if "response" in source or "response" in kind:
            return "R", "live"
        return "·", "dim"

    def event_panel(self, y, x, h, w, detailed=False, responses=False):
        s = self.s
        title = "LIVE RESPONSES" if responses else "OBSERVER / ACTIVITY"
        s.panel(y, x, h, w, title)
        records = [event for event in self.shown.events if event.source != "mock"]
        if detailed and self.observation_filter:
            wanted = ("", "response", "history", "session")[self.observation_filter]
            records = [event for event in records if event.source == wanted]
        if detailed and self.scroll:
            records = records[:-self.scroll]
        rows = h - (5 if detailed else 2)
        for index, event in enumerate(records[-max(1, rows):], 1):
            token, role = self.event_label(event)
            badge = f"{event.tick:03} {token}" if w >= 28 else token
            s.put(y + index, x + 2, badge, role, width=w - 4)
            body = event.text if self.disclose and event.text else str(event.kind).replace("_", " ")
            s.put(y + index, x + 3 + len(badge), body, "type", width=w - len(badge) - 5)
        if not records:
            s.put(y + 2, x + 2, "No activity in this window", "dim", width=w - 4)
        if detailed:
            s.rule(y + h - 4, x + 2, w - 4)
            mode = "BODIES VISIBLE" if self.disclose else "METADATA ONLY"
            source = ("ALL", "LIVE", "HISTORY", "SESSION")[self.observation_filter]
            s.put(y + h - 3, x + 2, f"{mode} · {source}", "target", width=w - 4)
            s.put(y + h - 2, x + 2, "R live H history ! gap  x filter v text", "dim", width=w - 4)

    def dashboard(self):
        s = self.s
        if s.w < 68:
            h = max(7, s.h - 11)
            key = CHANNELS[self.channel]
            self.scope(key, 3, 0, h, s.w, active=True)
            y = h + 3
            for index, sensor_key in enumerate(CHANNELS):
                sensor = self.shown.channels[sensor_key]
                style = "accent" if self.channel == index else "dim"
                s.put(y + index, 2, f"{index + 1} {sensor.label}", style, width=s.w - 11)
                s.right(y + index, s.w - 2, numeric(sensor.current, "°C" if not s.ascii else "C", 1),
                        "type", s.w - 11)
            if y + 4 < s.h - 2:
                s.put(y + 4, 2, f"RTT {numeric(self.shown.frame.latency, ' ms', 1)}", "dim")
                s.right(y + 4, s.w - 2, f"AGE {numeric(self.shown.frame.age, ' s', 1)}", "dim", s.w // 2)
            return

        lower_h = max(7, min(14, (s.h - 4) // 3))
        scope_h = s.h - lower_h - 5
        spacing = 1
        first_w = (s.w - 2) // 3
        positions = (0, first_w + spacing, 2 * (first_w + spacing))
        sizes = (first_w, first_w, s.w - positions[2])
        for index, key in enumerate(CHANNELS):
            self.scope(key, 3, positions[index], scope_h, sizes[index], active=self.channel == index)
        lower_y = 3 + scope_h
        self.job_panel(lower_y, positions[0], lower_h, sizes[0])
        self.host_panel(lower_y, positions[1], lower_h, sizes[1])
        self.event_panel(lower_y, positions[2], lower_h, sizes[2])

    def focus(self):
        s = self.s
        key = CHANNELS[self.channel]
        self.scope(key, 3, 0, s.h - 9, s.w, active=True)
        y = s.h - 5
        s.put(y, 1, "SCOPE / RANGE", "accent")
        s.put(y + 1, 1, "1–3 channel   s scale   Space hold" if not s.ascii else
              "1-3 channel   s scale   Space hold", "dim")

    def help(self):
        s = self.s
        s.panel(3, 0, s.h - 5, s.w, "INSTRUMENT KEYS", "accent")
        rows = (
            ("d / f", "Deck or enlarged scope"), ("1–3 / ↑↓", "Choose channel / scroll"),
            ("s / Space", "Automatic scale or hold"), ("o / c", "Observer or live responses"),
            ("v", "Disclose synthetic text"), ("t", "Cycle palettes"), ("q / Ctrl-Q", "Exit"),
        )
        for index, (binding, meaning) in enumerate(rows, 4):
            if index >= s.h - 3:
                break
            s.put(index, 2, clip(binding, 11), "live", width=11)
            s.put(index, 14, meaning, "type", width=s.w - 16)

    def draw(self):
        s = self.s
        s.h, s.w = s.window.getmaxyx()
        s.window.erase()
        if s.h < 15 or s.w < 31:
            s.put(0, 0, "PHASEGLASS · SYNTHETIC", "accent")
            s.put(2, 0, "Resize to 31 columns × 15 rows.", "type")
            s.put(3, 0, "q Exit", "dim")
        else:
            self.header()
            if self.page == "focus":
                self.focus()
            elif self.page == "help":
                self.help()
            elif self.page == "observer":
                self.event_panel(3, 0, s.h - 5, s.w, detailed=True)
            else:
                self.workbench()
            self.footer()
        s.window.noutrefresh()
        curses.doupdate()
        self.frame_count += 1
        mark(self.options, "first" if self.frame_count == 1 else "frame", cols=s.w, rows=s.h)

    def evolve(self):
        self.demo.advance()
        self.host_samples.append(self.demo.frame.cpu)


def run(options):
    try:
        curses.setupterm(fd=sys.stdout.fileno())
    except curses.error:
        print("neon: no terminfo description for this terminal", file=sys.stderr)
        return 2

    def main(window):
        window.keypad(True)
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        ui = Phaseglass(window, options)
        install_signals(ui.quit)
        ui.draw()
        # Acquisition and presentation have separate deadlines. Late ticks
        # coalesce instead of building a render backlog.
        sample_period = .1
        render_period = 1.0 / options.fps
        if options.scenario in ("idle", "disconnected"):
            render_period = max(.5, render_period)
        now = time.monotonic()
        next_sample, next_draw = now + sample_period, now + render_period
        dirty = False
        try:
            os.write(sys.stdout.fileno(), b"\x1b[?2004h")
            while not ui.finished:
                deadline = min(next_sample, next_draw) if dirty else next_sample
                wait = max(1, min(100, round((deadline - time.monotonic()) * 1000)))
                window.timeout(wait)
                try:
                    key = window.get_wch()
                except curses.error:
                    key = None
                now = time.monotonic()
                keys = [key] if key is not None else []
                if keys:
                    window.timeout(0)
                    for _ in range(63):
                        try:
                            keys.append(window.get_wch())
                        except curses.error:
                            break
                for pressed in keys:
                    if pressed != curses.KEY_RESIZE:
                        ui.key(pressed)
                    if ui.finished:
                        break
                if now >= next_sample:
                    next_sample = now + sample_period
                    ui.evolve()
                    dirty = True
                if not ui.finished and (keys or (dirty and now >= next_draw)):
                    ui.draw()
                    dirty = False
                    next_draw = now + render_period
                    if curses.KEY_RESIZE in keys:
                        mark(options, "resize", cols=ui.s.w, rows=ui.s.h)
                    if any(pressed != curses.KEY_RESIZE for pressed in keys):
                        mark(options, "input", cols=ui.s.w, rows=ui.s.h)
        finally:
            try:
                os.write(sys.stdout.fileno(), b"\x1b[?2004l")
            except OSError:
                pass
        return ui.exit_status

    return curses.wrapper(main)
