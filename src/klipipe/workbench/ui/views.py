"""Ported PHASEGLASS navigation and read-only presentation."""

from dataclasses import replace
from enum import Enum
from math import ceil

from .._model import MAX_SAMPLES, ConnectionState, EntityKind, FieldState
from ..events import EventKind
from .deck_layout import AUTO_GRID, FallbackReason, Grid, LayoutPreferences, resolve_deck, resolve_geometry
from .instrument_editor import InstrumentEditor
from .screen import Screen, THEMES, cells
from .telemetry import draw_deck, draw_job, draw_scope, empty_deck_status


class Action(Enum):
    CATALOG = "catalog"
    REFRESH = "refresh_catalog"
    DISCLOSE = "disclose"
    HIDE = "hide"
    QUIT = "quit"


_LINK = {
    ConnectionState.DISCONNECTED: "disconnected",
    ConnectionState.CONNECTING: "connecting",
    ConnectionState.AUTH_REJECTED: "auth rejected",
    ConnectionState.TLS_FAILED: "TLS failed",
    ConnectionState.CONNECTED: "connected",
    ConnectionState.LINK_UNHEALTHY: "unhealthy",
}
_FILTERS = ("all", "live", "history", "boundaries")


def _age(seconds):
    if seconds is None:
        return None
    return 0 if seconds < 2 else min(10000, int(seconds))


def _retry(snapshot, now):
    value = snapshot.retry_at_monotonic
    return None if value is None else max(0, ceil(value - now))


def _event_style(event):
    detail = event.observation
    if detail and detail.event_type == "observation_gap":
        return "!", "warn", "gap · " + (detail.reason or "unknown")
    if event.kind is EventKind.CONSOLE:
        return "R", "live", "live response"
    if detail and detail.event_type == "command_observed":
        return "H", "target", "observed command · " + (detail.continuity or "inferred")
    return "·", "dim", event.text


def _event_window(entries, height, detailed, scroll=0):
    offset = min(scroll, max(0, len(entries) - 1))
    bottom = len(entries) - offset
    slots = max(1, height - (5 if detailed else 2))
    return entries[max(0, bottom - slots):bottom]


def _field_key(field, now):
    # Keep receipts that can change the visible age, and omit the timestamp
    # itself so a re-report of the same value does not refresh an idle frame.
    age = _age(field.age(now)) if field.state in (FieldState.STALE, FieldState.REPORTED,
                                                 FieldState.DERIVED) else None
    return field.value, field.state, field.source, field.generation, age


def _fields_key(groups, now):
    return tuple((name, tuple((key, _field_key(field, now)) for key, field in fields.items()))
                 for name, fields in groups.items())


def _grid_text(grid):
    return f"{grid.columns}x{grid.rows}"


def _effective_grid_text(geometry):
    text = _grid_text(geometry.grid)
    if geometry.fallback is FallbackReason.COMPACT:
        return text + " (compact)"
    if geometry.fallback is FallbackReason.REDUCED_GRID:
        return text + " (fit)"
    return text


class Workbench:
    """One bounded presentation session with no network or command editor."""

    def __init__(self, curses_module, *, theme="neon", ascii_mode=False, comparison=None, error=None,
                 preferences=None, save_preferences=None):
        self.curses = curses_module
        self.theme = theme
        self.ascii_mode = ascii_mode
        self.comparison = comparison
        self.comparison_error = error
        self.page = "deck"
        self.previous = "deck"
        self.preferences = LayoutPreferences() if preferences is None else preferences
        self.save_preferences = save_preferences
        self.preference_status = ("", "")
        self.draft_grid = None
        self.instrument_editor = None
        self.deck_selection = None
        self.autoscale = True
        self.disclosure_since = None
        self.filter = 0
        self.scroll = 0
        self.held = None
        self.filter_text = ""
        self.editing = False
        self.selected = 0
        self.diff_row = 0
        self.screen = None

    def key(self, key, snapshot, now, size):
        if self.page == "catalog" and self.editing:
            if key in (27, 10, 13, self.curses.KEY_ENTER):
                self.editing = False
            elif key in (8, 127, self.curses.KEY_BACKSPACE):
                self.filter_text = self.filter_text[:-1]
                self.selected = 0
            elif (0 <= key < 128 and (chr(key).isalnum() or chr(key) in "_.-")
                  and len(self.filter_text) < 32):
                self.filter_text += chr(key).upper()
                self.selected = 0
            return None
        if key == ord("q"):
            return Action.QUIT
        if self.instrument_editor is not None and key not in (ord("?"), ord("h"), ord("t")):
            if self.page == "instruments":
                self._instrument_key(key, self.shown(snapshot, now)[0], size)
            elif key == 27:
                self.page = "instruments"
            return None
        if self.page == "layout" and key not in (ord("?"), ord("h"), ord("t")):
            self._layout_key(key)
            return None
        if key == ord("l") and self.page == "deck":
            self.draft_grid = self.preferences.grid
            self.page = "layout"
        elif key == ord("i") and self.page == "deck":
            layout = self.deck_layout(snapshot, size)
            self.instrument_editor = InstrumentEditor(self.preferences, layout.selected_id)
            self.page = "instruments"
        elif key == ord("d"):
            self.page = "deck"
        elif key == ord("f"):
            self.page = "deck" if self.page == "scope" else "scope"
        elif key in (ord("o"), ord("c")):
            self.page, self.scroll = ("observer" if key == ord("o") else "responses"), 0
        elif key == ord("p") and self.page != "catalog":
            self.page, self.selected, self.filter_text = "catalog", 0, ""
            return Action.CATALOG
        elif key == ord("r") and self.page == "catalog":
            return Action.REFRESH
        elif key == ord("/") and self.page == "catalog":
            self.editing = True
        elif key == ord("a"):
            self.page = "afterimage"
        elif key == ord("j"):
            self.page, self.scroll = "job", 0
        elif key in (ord("?"), ord("h")):
            if self.page == "help":
                self.page = self.previous
            else:
                self.previous, self.page = self.page, "help"
        elif key == ord("s"):
            self.autoscale = not self.autoscale
        elif key == ord("v"):
            if self.disclosure_since is None:
                self.disclosure_since = now
                return Action.DISCLOSE
            self.disclosure_since = None
            # Do not retain a previously disclosed snapshot after opting out.
            self.held = None
            return Action.HIDE
        elif key == ord("x") and self.page == "observer":
            self.filter = (self.filter + 1) % len(_FILTERS)
            self.scroll = 0
        elif key == ord("t"):
            self.theme = THEMES[(THEMES.index(self.theme) + 1) % len(THEMES)]
        elif key == ord(" ") and self.page in ("deck", "scope"):
            self.held = (snapshot, now) if self.held is None else None
        elif ord("1") <= key <= ord("3") and self.page in ("deck", "scope"):
            ids = self.deck_layout(snapshot, size).ordered_ids
            if ids:
                self.deck_selection = ids[min(len(ids) - 1, key - ord("1"))]
        elif key in (self.curses.KEY_UP, self.curses.KEY_DOWN, ord("["), ord("]")):
            step = -1 if key in (self.curses.KEY_UP, ord("[")) else 1
            self._move(step, snapshot, now, size)
        return None

    def _layout_key(self, key):
        grid = self.draft_grid or AUTO_GRID
        if key in (10, 13, self.curses.KEY_ENTER):
            self._commit_preferences(replace(self.preferences, grid=self.draft_grid))
            self.page = "deck"
        elif key == 27:
            self.page = "deck"
        elif ord("1") <= key <= ord("3"):
            self.draft_grid = Grid(key - ord("0"), grid.rows)
        elif key == ord("r"):
            self.draft_grid = Grid(grid.columns, 2 if grid.rows == 1 else 1)
        elif key == ord("a"):
            self.draft_grid = None

    def _instrument_key(self, key, snapshot, size):
        editor = self.instrument_editor
        if key in (10, 13, self.curses.KEY_ENTER):
            if editor.draft != self.preferences:
                requested = self.deck_selection
                if requested is None:
                    requested = resolve_deck(self.preferences, *size, snapshot.entities).selected_id
                newly_hidden = set(editor.draft.hidden).difference(self.preferences.hidden)
                self._commit_preferences(editor.draft)
                if requested is None or requested in newly_hidden:
                    requested = resolve_deck(self.preferences, *size, snapshot.entities).selected_id
                self.deck_selection = requested
        elif key != 27:
            if key == self.curses.KEY_UP:
                key = ord("[")
            elif key == self.curses.KEY_DOWN:
                key = ord("]")
            if 0 <= key < 128 and chr(key) in "[]-+xpr":
                editor.edit(chr(key), snapshot.entities)
            return
        self.instrument_editor = None
        self.page = "deck"

    def _commit_preferences(self, preferences):
        if preferences != self.preferences:
            self.preferences = preferences
            if self.save_preferences is not None:
                self.save_preferences(preferences)

    def _preference_notice(self):
        state, reason = self.preference_status
        pages = ("deck", "layout", "instruments")
        if self.page == "help" and self.previous in pages:
            return reason
        if self.page in pages:
            return state
        return ""

    def _move(self, step, snapshot, now, size):
        if self.page in ("observer", "responses"):
            self.scroll = max(0, min(max(0, len(self.events(snapshot)) - 1), self.scroll - step))
        elif self.page == "catalog":
            self.selected = max(0, min(max(0, len(self.names(snapshot, now)) - 1), self.selected + step))
        elif self.page == "job":
            self.scroll = max(0, min(16, self.scroll + step))
        elif self.page == "afterimage" and self.comparison is not None:
            self.diff_row = (self.diff_row + step) % len(self.comparison.rows)
        elif self.page in ("deck", "scope"):
            layout = self.deck_layout(snapshot, size)
            ids = layout.ordered_ids
            if ids:
                self.deck_selection = ids[(ids.index(layout.selected_id) + step) % len(ids)]

    def shown(self, snapshot, now):
        return self.held if self.held is not None else (snapshot, now)

    def deck_layout(self, snapshot, size):
        if self.page in ("deck", "scope"):
            shown = self.held[0] if self.held is not None else snapshot
            return resolve_deck(self.preferences, *size, shown.entities, self.deck_selection)
        return None

    def names(self, snapshot, now):
        catalog = snapshot.catalog
        if catalog.expires_at is not None and now >= catalog.expires_at:
            return ()
        return tuple(name for name in catalog.names[:512] if self.filter_text in name.upper())

    def events(self, snapshot):
        wanted = "live" if self.page == "responses" else _FILTERS[self.filter]
        entries = snapshot.events[-256:]
        if wanted == "live":
            return tuple(e for e in entries if e.kind is EventKind.CONSOLE)
        if wanted == "history":
            return tuple(e for e in entries if e.kind is EventKind.HISTORY)
        if wanted == "boundaries":
            return tuple(e for e in entries if e.kind not in (EventKind.HISTORY, EventKind.CONSOLE)
                         or (e.observation and e.observation.event_type == "observation_gap"))
        return entries

    def frame_key(self, snapshot, size, now, resumed_at, *, layout):
        """Compare visible state without using snapshot identity or receipt ticks."""
        shown, stamp = self.shown(snapshot, now)
        _, height = size
        awaiting = resumed_at is not None and (
            snapshot.last_message_monotonic is None or snapshot.last_message_monotonic < resumed_at
        )
        chrome = (size, self.page, self.theme, self.held is not None, snapshot.connection,
                  snapshot.klippy, snapshot.generation, snapshot.retry_attempt, _retry(snapshot, now),
                  awaiting, self._preference_notice())
        if self.page in ("observer", "responses"):
            return (chrome, self.page, self.filter, self.disclosure_since, self.scroll,
                    snapshot.unknown_events, _event_window(self.events(snapshot), height - 5, True, self.scroll))
        if self.page == "catalog":
            expired = snapshot.catalog.expires_at is not None and now >= snapshot.catalog.expires_at
            return (chrome, snapshot.catalog.status, expired, snapshot.catalog.limited, self.names(snapshot, now),
                    self.selected, self.editing, self.filter_text)
        if self.page == "afterimage":
            return (chrome, self.diff_row)
        if self.page == "help":
            return (chrome, self.previous)
        if self.page == "layout":
            return (chrome, self.draft_grid)
        if self.page == "instruments":
            limited = shown.capabilities is not None and shown.capabilities.limited
            return (chrome, limited, self.instrument_editor.content(shown.entities))
        if self.page == "job":
            return (chrome, self.scroll, _fields_key(snapshot.status, now), snapshot.retry_attempt,
                    _age(snapshot.connection_age(now)), snapshot.software_version)

        entities = {entity.object_id: entity for entity in shown.entities}
        selected = layout.selected_id
        ordered = layout.ordered_ids
        if self.page == "scope":
            scope_ids = row_ids = (selected,) if selected is not None else ()
            placement = ordered.index(selected) if selected is not None else None
        else:
            scope_ids = tuple(pane.entity_id for pane in layout.panes if pane.entity_id is not None)
            row_ids = tuple(dict.fromkeys((*scope_ids, *layout.summary_ids)))
            placement = (layout.panes, layout.summary_ids, layout.page_index,
                         self._deck_status(layout.geometry))
        rows = tuple(entities[object_id] for object_id in row_ids)
        values = _fields_key({e.object_id: e.fields for e in rows}, stamp)
        histories = tuple(tuple((s.generation, s.temperature, s.target)
                                for s in shown.histories.get(object_id, ())[-MAX_SAMPLES:])
                          for object_id in scope_ids if entities[object_id].kind is not EntityKind.FAN)
        limited = shown.capabilities is not None and shown.capabilities.limited
        common = (chrome, selected, placement, self.autoscale, shown.baseline_received, len(ordered), limited,
                  tuple((e.object_id, e.label, e.kind) for e in rows), values, histories)
        if not ordered:
            return (common, bool(shown.entities), shown.capabilities is not None,
                    empty_deck_status(shown, stamp, layout.geometry.rows))
        if self.page == "scope" or layout.geometry.lower_band is None:
            return common
        lower_h = layout.geometry.lower_band.height
        return (common, shown.capabilities, _fields_key(shown.status, stamp), _age(shown.connection_age(stamp)),
                _retry(shown, stamp), shown.retry_attempt, shown.software_version,
                self.disclosure_since, _event_window(shown.events, lower_h, False))

    def render(self, window, snapshot, now, resumed_at, color_setup, *, layout):
        if self.screen is None:
            self.screen = Screen(window, self.curses, ascii_mode=self.ascii_mode, color_setup=color_setup)
        s = self.screen
        s.resize()
        s.theme(self.theme)
        shown, stamp = self.shown(snapshot, now)
        self._header(s, snapshot, now, resumed_at)
        if self.page == "deck":
            def activity(screen, y, x, height, width):
                self._timeline(screen, shown, y, x, height, width, detailed=False)
            draw_deck(s, shown, now=stamp, layout=layout, layout_status=self._deck_status(layout.geometry),
                      autoscale=self.autoscale, activity=activity)
        elif self.page == "scope":
            draw_scope(s, shown, now=stamp, layout=layout, autoscale=self.autoscale)
        elif self.page in ("observer", "responses"):
            self._timeline(s, snapshot, 3, 0, s.h - 5, s.w)
        elif self.page == "catalog":
            self._catalog(s, snapshot, now)
        elif self.page == "afterimage":
            self._afterimage(s)
        elif self.page == "job":
            draw_job(s, snapshot, now=now, offset=self.scroll)
        elif self.page == "help":
            self._help(s)
        elif self.page == "layout":
            self._layout_settings(s)
        elif self.page == "instruments":
            self._instrument_settings(s, shown)
        self._footer(s)

    def _deck_status(self, geometry):
        grid = self.preferences.grid
        preferred = grid or AUTO_GRID
        label = "Auto" if grid is None else "Layout"
        if geometry.grid == preferred:
            return f"{label} {_effective_grid_text(geometry)}"
        return f"{label} {_grid_text(preferred)} > {_effective_grid_text(geometry)}"

    def _layout_settings(self, s):
        preview = resolve_geometry(s.w, s.h, self.draft_grid)
        preferred = f"Auto ({_grid_text(AUTO_GRID)})" if self.draft_grid is None else _grid_text(self.draft_grid)
        s.panel(3, 0, s.h - 5, s.w, "DECK LAYOUT", "accent")
        lines = (f"Preferred {preferred}", f"Effective {_effective_grid_text(preview)}",
                 "1-3 Columns  r Toggle rows", "a Auto", "Enter Apply  Esc Cancel")
        for row, text in enumerate(lines, 4):
            s.put(row, 2, text, "type", width=s.w - 4)

    def _instrument_settings(self, s, snapshot):
        status, object_id, controls, notice = self.instrument_editor.content(snapshot.entities)
        title = "INSTRUMENTS / LIMITED" if snapshot.capabilities and snapshot.capabilities.limited else "INSTRUMENTS"
        width = s.w - 4
        s.panel(3, 0, s.h - 5, s.w, title, "accent")
        s.put(2, 1, notice, "target", width=s.w - 2)
        s.put(4, 2, status, "live", width=width)
        # Admitted canonical IDs are bounded ASCII with credentials excluded
        # by the provider. Wrap the full ID even when Deck labels clip.
        for row, offset in enumerate(range(0, len(object_id), width), 5):
            s.put(row, 2, object_id[offset:offset + width], "type", width=width)
        s.put(s.h - 6, 2, "[ ] Pick  -/+ Move", "dim", width=width)
        s.put(s.h - 5, 2, controls, "type", width=width)
        s.put(s.h - 4, 2, "Enter Apply  Esc Cancel", "type", width=width)

    def _header(self, s, snapshot, now, resumed_at):
        s.put(0, 1, "PHASEGLASS", "accent")
        if s.w >= 40:
            s.put(0, 12, " / KliPipe NEON" if s.w >= 68 else " / KliPipe", "dim")
        s.right(0, s.w - 1, self.theme.upper(), "target", floor=26 if s.w >= 68 else 14)
        link = _LINK[snapshot.connection]
        role = "live" if snapshot.connection is ConnectionState.CONNECTED else "warn"
        if s.w < 40 and len(link) > 4:
            link = {"disconnected": "down", "connecting": "wait", "connected": "up",
                    "auth rejected": "auth", "TLS failed": "TLS", "unhealthy": "weak"}[link]
        state = f"Link: {link} · Klippy: {snapshot.klippy.value}"
        s.put(1, 1, state, role, width=s.w - 2)
        right = ""
        retry = _retry(snapshot, now)
        if self.held is not None and self.page in ("deck", "scope"):
            right = "HOLD"
        elif retry is not None:
            right = f"RETRY {snapshot.retry_attempt} / {retry}s"
        elif resumed_at is not None and (snapshot.last_message_monotonic is None
                                         or snapshot.last_message_monotonic < resumed_at):
            right = "AWAITING FRAME"
        s.right(1, s.w - 1, right, "target", floor=cells(state) + 3)
        s.rule(2, 0, s.w)

    def _footer(self, s):
        s.rule(s.h - 2, 0, s.w)
        notice = self._preference_notice()
        if notice:
            s.put(s.h - 2, 1, notice, "target", width=s.w - 2)
        if self.editing:
            detail = "Type filter · Enter/Esc done"
        elif self.page in ("layout", "instruments"):
            detail = "t Theme  ? Help  q Exit"
        elif self.page == "deck":
            if s.w >= 88:
                detail = "i Instruments  l Layout  f Scope  j Job  c Live  o Obs  p Catalog  a Diff  t Theme  ? q"
            elif s.w >= 68:
                detail = "i Instruments  l Layout  f Scope  j Job  p Cat  o Obs  ? Help  q"
            else:
                detail = "i Instruments l Layout f ? q"
        elif s.w >= 88:
            detail = "d Deck  f Scope  j Job  c Live  o Observe  p Catalog  a Afterimage  t Theme  ? Help  q Exit"
        elif s.w >= 68:
            detail = "d Deck  f Scope  j Job  c Live  o Observe  p Catalog  a Diff  t Theme  ? Help  q"
        elif s.w >= 40:
            detail = "d Deck f Scope o Obs p Cat a Diff ? q"
        else:
            detail = "d Deck f/o/p/a ? Help q"
        s.put(s.h - 1, 1, detail, "accent", width=s.w - 2)

    def _timeline(self, s, snapshot, y, x, height, width, detailed=True):
        if height < 3 or width < 7:
            return
        title = "LIVE RESPONSES" if self.page == "responses" else "OBSERVER / ACTIVITY"
        s.panel(y, x, height, width, title)
        entries = self.events(snapshot) if detailed else snapshot.events[-256:]
        rows = _event_window(entries, height, detailed, self.scroll if detailed else 0)
        for i, event in enumerate(rows):
            mark, role, body = _event_style(event)
            gen = event.generation
            prefix = f"{mark} {gen.connection}/{gen.klippy}" if detailed and width >= 48 else mark
            if (self.disclosure_since is not None and event.received_monotonic >= self.disclosure_since
                    and event.observation and event.observation.excerpt):
                body += " · " + event.observation.excerpt
            s.put(y + i + 1, x + 2, prefix, role, width=width - 4)
            offset = 3 + cells(prefix)
            s.put(y + i + 1, x + offset, body, "type", width=width - offset - 2)
        if not rows:
            s.put(y + 1, x + 2, "No activity in this window", "dim", width=width - 4)
        if detailed:
            s.rule(y + height - 4, x + 2, width - 4)
            mode = "TEXT DISCLOSED" if self.disclosure_since is not None else "METADATA ONLY"
            source = "live" if self.page == "responses" else _FILTERS[self.filter]
            s.put(y + height - 3, x + 2, f"{mode} · {source}", "target", width=width - 4)
            s.put(y + height - 2, x + 2, f"v Text  x Filter · unknown {snapshot.unknown_events}", "dim",
                  width=width - 4)

    def _catalog(self, s, snapshot, now):
        s.panel(3, 0, s.h - 5, s.w, "COMMAND CATALOG / READ ONLY", "accent")
        catalog = snapshot.catalog
        names = self.names(snapshot, now)
        selected = min(self.selected, max(0, len(names) - 1))
        stage = catalog.status.value.replace("_", " ")
        if catalog.expires_at is not None and now >= catalog.expires_at:
            stage = "expired"
        limited = " · LIMITED" if catalog.limited else ""
        s.put(4, 2, f"{stage.upper()} · {len(names)} match{'' if len(names) == 1 else 'es'}{limited}",
              "target")
        s.put(5, 2, f"/ Filter: {self.filter_text or '—'}", "live")
        rows = max(1, s.h - 10)
        first = min(max(0, selected - rows // 2), max(0, len(names) - rows))
        for i, name in enumerate(names[first:first + rows], first):
            current = i == selected
            s.put(6 + i - first, 2, ("> " if current else "  ") + name,
                  "accent" if current else "type", width=s.w - 4)
        if not names:
            s.put(7, 2, "No matching validated names" if stage == "ready" else "Discovery is on demand",
                  "dim", width=s.w - 4)
        s.put(s.h - 4, 2, f"r Refresh · {selected + 1}/{len(names)}" if names else "r Refresh",
              "dim", width=s.w - 4)

    def _afterimage(self, s):
        result = self.comparison
        if result is None:
            s.panel(3, 0, s.h - 5, s.w, "AFTERIMAGE / LAB RECORD", "accent")
            s.put(5, 2, self.comparison_error or "Select two local snapshots when opening this session",
                  "target", width=s.w - 4)
            return
        counts = f"{result.changed} changed · {result.equal} equal · {result.unavailable} unavailable"
        s.panel(3, 0, s.h - 5, s.w, "AFTERIMAGE / LAB RECORD", "accent")
        value_width = (s.w - 12) // 4
        widest = max(len(row.before_text or "") for row in result.rows)
        widest = max(widest, max(len(row.after_text or "") for row in result.rows))
        if s.w >= 85 and s.h >= 19 and widest <= value_width:
            s.put(4, 2, "BEFORE / " + result.before_time, "dim", width=s.w // 2 - 2)
            s.put(4, s.w // 2, "AFTER / " + result.after_time, "dim", width=s.w // 2 - 2)
            s.rule(5, 2, s.w - 4)
            for column, label in enumerate(("MODE FIELD", "BEFORE", "AFTER", "FINDING")):
                s.put(6, 2 + column * (value_width + 2), label, "dim", width=value_width)
            for i, row in enumerate(result.rows):
                role = "target" if row.status == "changed" else "dim"
                finding = "~ CHANGED" if row.rounding else row.status.upper()
                label = row.field.removeprefix("gcode_move.").replace("_", " ").capitalize()
                for j, (value, style) in enumerate(((label, "type"), (row.before_text or "—", "type"),
                                                     (row.after_text or "—", role), (finding, role))):
                    s.put(8 + i, 2 + j * (value_width + 2), value, style, width=value_width)
            if any(row.rounding for row in result.rows):
                s.put(13, 2, "~ Difference is consistent with floating-point rounding.", "target", width=s.w - 4)
            if any(row.difference_outside_display for row in result.rows):
                s.put(14, 2, "Change beyond displayed digits.", "target", width=s.w - 4)
            s.put(s.h - 4, 2, counts, "type", width=s.w - 4)
        else:
            row = result.rows[self.diff_row % len(result.rows)]
            label = row.field.removeprefix("gcode_move.").replace("_", " ").capitalize()
            s.put(4, 2, f"{self.diff_row + 1}/{len(result.rows)} {label}", "accent", width=s.w - 4)
            y = 5
            width = s.w - 6
            for prefix, value in (("B ", row.before_text or "—"), ("A ", row.after_text or "—")):
                for i in range(0, len(value), width):
                    s.put(y, 2, (prefix if i == 0 else "  ") + value[i:i + width], "type")
                    y += 1
            marker = "~ CHANGED · rounding" if row.rounding else row.status.upper()
            if row.difference_outside_display:
                marker = "Change beyond shown digits"
            s.put(min(y, s.h - 4), 2, marker, "target", width=s.w - 4)
            if y < s.h - 5:
                s.put(s.h - 4, 2, "[ ] Field · " + counts, "dim", width=s.w - 4)

    def _help(self, s):
        s.panel(3, 0, s.h - 5, s.w, "INSTRUMENT KEYS", "accent")
        if self.previous == "instruments":
            lines = ("Arrows / [ ] Choose",
                     "- / + Move within pin group",
                     "p Pin or unpin thermal",
                     "x Hide or show instrument",
                     "Missing means unavailable",
                     "r Reset all Deck settings",
                     "Enter Apply  Esc Cancel",
                     "? Return to editor")
            for i, text in enumerate(lines, 4):
                s.put(i, 2, text, "type", width=s.w - 4)
            return
        context = {
            "catalog": "/ Filter · r Refresh catalog",
            "observer": "x Source filter · v Text disclosure",
            "responses": "v Text disclosure · [ ] History",
            "afterimage": "[ ] Compare another field",
            "layout": "Enter Apply · Esc Cancel",
        }.get(self.previous, "s Scale · Space Hold snapshot")
        rows = (context, "d Deck · f Focus · j Job", "l Deck layout", "i Instruments",
                "1–3 / ↑↓ / [ ] Channel or scroll", "o Observe · c Live responses",
                "p Catalog · a Afterimage", "t Theme · ? Return · q Exit")
        for i, text in enumerate(rows, 4):
            if i >= s.h - 3:
                break
            s.put(i, 2, text, "live" if i == 4 else "type", width=s.w - 4)
