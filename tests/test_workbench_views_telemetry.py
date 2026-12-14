from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
import unittest

from klipipe.workbench._model import ConnectionState, FieldState, FieldValue, Generation, KlippyState
from klipipe.workbench.normalize import normalize_field
from klipipe.workbench.provider import GenericMoonrakerProvider
from klipipe.workbench.state import StateStore
from klipipe.workbench.ui import graphs
from klipipe.workbench.ui.deck_layout import LayoutPreferences, resolve_deck
from klipipe.workbench.ui.screen import Screen, cells, clip
from klipipe.workbench.ui.telemetry import (
    PANELS, PanelSpec, connection_text, draw_deck, draw_job, draw_scope, field_text,
    select_panels,
)

from .workbench_u1_fixture import DISCOVERY_METADATA, OBJECTS, STATUS


class RecordingWindow:
    encoding = "UTF-8"

    def __init__(self, rows, columns):
        self.size = rows, columns
        self.writes = []
        self.backgrounds = []

    def getmaxyx(self):
        return self.size

    def bkgd(self, char, style):
        self.backgrounds.append((char, style))

    def addstr(self, y, x, text, style):
        rows, cols = self.size
        if not (0 <= y < rows and 0 <= x < cols and x + cells(text) <= cols - (y == rows - 1)):
            raise AssertionError(f"out-of-bounds write {(y, x, text)} in {self.size}")
        if not text.isprintable():
            raise AssertionError("unprintable data reached addstr")
        self.writes.append((y, x, text, style))

    def transcript(self):
        return "\n".join(text for _, _, text, _ in self.writes)


class RecordingColors:
    A_NORMAL = 0
    A_BOLD = 1
    A_DIM = 2
    A_UNDERLINE = 4
    COLOR_PAIRS = 64
    error = RuntimeError

    def __init__(self, colors=256):
        self.COLORS = colors
        self.setup_active = False
        self.starts = self.inits = 0

    @contextmanager
    def setup(self):
        self.setup_active = True
        try:
            yield
        finally:
            self.setup_active = False

    def has_colors(self):
        return self.COLORS > 0

    def start_color(self):
        if not self.setup_active:
            raise AssertionError("terminal-writing color setup outside nonblocking context")
        self.starts += 1

    def init_pair(self, pair, foreground, background):
        if not self.setup_active or max(foreground, background) >= self.COLORS:
            raise AssertionError("unsafe color pair setup")
        self.inits += 1

    @staticmethod
    def color_pair(pair):
        return pair * 256


def start_store(provider, objects, metadata=None):
    store = StateStore(clock=lambda: 10)
    generation = store.begin_connection()
    store.set_connection(generation, ConnectionState.CONNECTED)
    generation = store.set_klippy(generation, KlippyState.READY)
    capabilities = provider.discover(objects, metadata)
    store.set_capabilities(generation, capabilities)
    return store, generation, capabilities


def publish(store, provider, generation, capabilities, status, *, at=11, baseline=False):
    update = provider.apply(capabilities, generation, status, baseline=baseline, received_monotonic=at)
    if not store.apply(update):
        raise AssertionError("synthetic update was not applied")


class ScreenAndGraphTests(unittest.TestCase):
    def test_all_palettes_setup_only_in_nonblocking_context(self):
        for count in (16, 256):
            with self.subTest(colors=count), patch.dict("os.environ", clear=True):
                window, colors = RecordingWindow(24, 80), RecordingColors(count)
                screen = Screen(window, colors, color_setup=colors.setup)
                screen.theme("instrument")
                screen.theme("mono")
                screen.theme("neon")
                self.assertEqual((colors.starts, colors.inits), (1, 16))
                self.assertEqual(len(set(window.backgrounds)), 3)
        with patch.dict("os.environ", {"NO_COLOR": ""}):
            window, colors = RecordingWindow(24, 80), RecordingColors()
            screen = Screen(window, colors, color_setup=colors.setup)
            screen.theme("instrument")
            self.assertEqual((colors.starts, colors.inits), (0, 0))

    def test_actual_write_boundary_escapes_controls_and_counts_unicode_cells(self):
        window = RecordingWindow(24, 80)
        screen = Screen(window, RecordingColors())
        self.assertEqual((cells("界e\u0301!"), clip("界e\u0301!", 3)), (4, "界e\u0301"))
        self.assertEqual(clip("\u0301界", 2), "界")
        hostile = "\x1b[2J\x1b]0;title\x07\x1bPraw\x1b\\\x9bX\x00\u202e\ncontinued"
        screen.put(2, 2, hostile)
        escaped = window.writes[-1][2]
        for token in (r"\x1b[2J", r"\x1b]0;title", r"\x1bPraw", r"\x9b", r"\x00", r"\u202e",
                      r"\ncontinued"):
            self.assertIn(token, escaped)
        screen.right(3, 25, escaped)
        self.assertNotIn(r"\\x1b", window.writes[-1][2])

    def test_graphs_keep_gaps_and_never_scale_unbounded_or_nonfinite_values(self):
        values = [float("nan"), float("inf"), -float("inf"), 1e308, 10**400, True,
                  -273.15, -273.15, None, 2_000]
        lo, hi = graphs.thermal_range(values, target=None)
        self.assertLess(lo, -273.15)
        self.assertGreater(hi, 2_000)
        for ascii_mode in (False, True):
            with self.subTest(ascii=ascii_mode):
                points = graphs.braille(values, 31, 7, lo, hi, 200, ascii_mode)
                self.assertEqual([cells(line) for line in points], [31] * 7)
                self.assertTrue(any(line.strip() for line in points))
                self.assertEqual(graphs.braille([1, None, 10], 3, 4, 0, 12, ascii=True)[-2][1], " ")
                self.assertEqual(graphs.spark([12, None, 12], 3, ascii_mode)[1], " ")
        self.assertEqual(graphs.thermal_range([17, 17]), (15, 19))
        self.assertEqual(graphs.thermal_range([True, 10**400]), (-30, 300))
        self.assertIsNone(graphs.target_row(1e308, 31, -1e308, 1e308))
        self.assertEqual(graphs.braille([1], 10, 10, 1, 1), [])


class GenericTelemetryViewsTests(unittest.TestCase):
    def test_deck_reaches_every_admitted_entity_in_all_layout_tiers(self):
        sizes = ((160, 48), (120, 36), (80, 24), (40, 20), (32, 16), (31, 15))
        provider = GenericMoonrakerProvider()
        for count in (0, 1, 3, 4, 32):
            objects = ["extruder" if not n else f"extruder{n}" for n in range(count)]
            if count == 32:
                objects[31:] = ["fan_generic case", "heater_generic overflow"]
            store, generation, capabilities = start_store(provider, objects)
            status = {name: {"temperature": 30 + i} for i, name in enumerate(objects) if "fan" not in name}
            status["fan_generic case"] = {"speed": .4, "rpm": 988}
            publish(store, provider, generation, capabilities, status, baseline=True)
            snap = store.snapshot()
            self.assertEqual(len(snap.entities), count)
            for columns, rows in sizes:
                with self.subTest(count=count, size=(columns, rows)):
                    window = RecordingWindow(rows, columns)
                    screen = Screen(window, RecordingColors())
                    selected = snap.entities[-1].object_id if count else None
                    layout = resolve_deck(LayoutPreferences(), columns, rows, snap.entities, selected)
                    draw_deck(screen, snap, now=15, layout=layout, layout_status="Auto 3x2")
                    output = window.transcript()
                    if count == 0:
                        self.assertIn("No generic telemetry", output)
                    elif count == 32:
                        self.assertIn("fan_generic case", output)
                        self.assertIn("RPM 988", output)
                        self.assertIn("LIMITED", output)
                    else:
                        self.assertIn(objects[-1], output)

    def test_automatic_threshold_keeps_titles_panes_and_deck_status_in_bounds(self):
        provider = GenericMoonrakerProvider()
        objects = tuple(f"extruder{number}" for number in range(7)) + ("print_stats",)
        store, generation, capabilities = start_store(provider, objects)
        publish(store, provider, generation, capabilities, STATUS, baseline=True)
        snap = store.snapshot()
        for columns, rows, pane_count in ((77, 30, 6), (76, 30, 3), (77, 29, 3)):
            for ascii_mode in (False, True):
                with self.subTest(columns=columns, rows=rows, ascii_mode=ascii_mode):
                    window = RecordingWindow(rows, columns)
                    screen = Screen(window, RecordingColors(), ascii_mode=ascii_mode)
                    layout = resolve_deck(LayoutPreferences(), columns, rows, snap.entities)
                    status = "Auto 3x2" if pane_count == 6 else "Auto 3x2 > 3x1 (fit)"
                    draw_deck(screen, snap, now=15, layout=layout, layout_status=status)
                    self.assertEqual(len(layout.panes), pane_count)
                    written = [(y, x, text) for y, x, text, _ in window.writes]
                    for pane in layout.panes:
                        self.assertIn((pane.rect.y, pane.rect.x + 2, f" {pane.entity_id} "),
                                      written)
                    self.assertNotIn(f" extruder{pane_count} ", window.transcript())
                    labels = [(x, text) for y, x, text, _ in window.writes if y == 2]
                    self.assertEqual(len(labels), 2)
                    self.assertIn(status, labels[0][1])
                    self.assertLessEqual(labels[0][0] + cells(labels[0][1]), labels[1][0])
                    if pane_count == 6:
                        for title in ("JOB / RUN", "LINK / KLIPPY", "OBSERVER / ACTIVITY"):
                            self.assertTrue(any(y == layout.geometry.lower_band.y and text.strip() == title
                                                for y, _, text, _ in window.writes))

    def test_partial_pages_have_empty_slots_without_fake_measurements(self):
        provider = GenericMoonrakerProvider()
        store, generation, capabilities = start_store(provider, ("extruder",))
        publish(store, provider, generation, capabilities, STATUS, baseline=True)
        snap = store.snapshot()
        window = RecordingWindow(30, 77)
        screen = Screen(window, RecordingColors())
        layout = resolve_deck(LayoutPreferences(), 77, 30, snap.entities)
        draw_deck(screen, snap, now=15, layout=layout, layout_status="Auto 3x2")
        output = window.transcript()
        self.assertIn("61.0°C", output)
        self.assertEqual(output.count("No more entities"), 5)
        self.assertNotIn("No generic telemetry", output)

    def test_source_and_availability_distinctions_and_generic_only_u1_panels(self):
        provider = GenericMoonrakerProvider()
        store, generation, capabilities = start_store(provider, OBJECTS, DISCOVERY_METADATA)
        publish(store, provider, generation, capabilities, STATUS, baseline=True)
        window = RecordingWindow(36, 120)
        screen = Screen(window, RecordingColors())
        draw_job(screen, store.snapshot(), now=18)
        output = window.transcript()
        for expected in ("File progress 20.0%", "Display progress 30.0%", "Layers 21 / 76",
                         "Commanded extruder extruder1", "Position X-15.0 Y42.0 Z13.5",
                         "Link connected", "Klippy ready", "Idle Printing"):
            self.assertIn(expected, output)
        for unsupported in ("exception_manager", "machine_state_manager", "CPU", "RAM", "T1"):
            self.assertNotIn(unsupported, output)
        window.writes.clear()
        snap = store.snapshot()
        draw_scope(screen, snap, now=18,
                   layout=resolve_deck(LayoutPreferences(), 120, 36, snap.entities, "extruder"))
        self.assertIn("61.0°C", window.transcript())
        self.assertNotIn("FAULT", window.transcript())
        screen.resize()
        window.writes.clear()
        draw_scope(screen, snap, now=18,
                   layout=resolve_deck(LayoutPreferences(), 120, 36, snap.entities, "extruder3"))
        self.assertIn("MALFORMED", window.transcript())

    def test_unsupported_and_limited_capabilities_compose_deterministically(self):
        provider = GenericMoonrakerProvider()
        store, _, _ = start_store(provider, ("toolhead",))
        spec = PanelSpec("motion_example", ("toolhead",), 21, 9, 15, lambda *args: None)
        registry = (spec, *PANELS)
        observed = select_panels(store.snapshot(), 24, 10, registry=registry)
        self.assertEqual([panel.identifier for panel in observed], ["motion_example", "link", "activity"])
        observed = select_panels(store.snapshot(), 20, 10, registry=registry)
        self.assertEqual([panel.identifier for panel in observed], ["link", "activity"])

    def test_each_field_state_is_explicit_and_epoch_histories_are_separated(self):
        for state in FieldState:
            value = 10 if state in {FieldState.REPORTED, FieldState.DERIVED, FieldState.STALE} else None
            field = FieldValue(value, state, "synthetic", None, Generation())
            actual = field_text(field, str)
            expected = {
                FieldState.REPORTED: "10", FieldState.DERIVED: "DERIVED 10", FieldState.STALE: "STALE 10",
            }.get(state, state.name)
            self.assertEqual(actual, expected)
        provider = GenericMoonrakerProvider()
        store, generation, capabilities = start_store(provider, ("extruder",))
        publish(store, provider, generation, capabilities, {"extruder": {"temperature": -22}}, baseline=True)
        store.set_connection(generation, ConnectionState.LINK_UNHEALTHY)
        window = RecordingWindow(16, 32)
        screen = Screen(window, RecordingColors())
        snap = store.snapshot()
        draw_scope(screen, snap, now=18, layout=resolve_deck(LayoutPreferences(), 32, 16, snap.entities))
        self.assertIn("STALE -22.0°C", window.transcript())
        self.assertIn("STALE G1.1 · 7s", window.transcript())
        shutdown = store.set_klippy(generation, KlippyState.SHUTDOWN)
        ready = store.set_klippy(shutdown, KlippyState.READY)
        store.set_connection(ready, ConnectionState.CONNECTED)
        store.set_capabilities(ready, capabilities)
        publish(store, provider, ready, capabilities, {"extruder": {"temperature": 2_000}}, at=19,
                baseline=True)
        window.writes.clear()
        snap = store.snapshot()
        draw_scope(screen, snap, now=20, layout=resolve_deck(LayoutPreferences(), 32, 16, snap.entities))
        self.assertIn("2000.0°C", window.transcript())
        self.assertIn("1 earlier samples excluded", window.transcript())
        self.assertNotIn("-22.0", window.transcript())
        self.assertNotIn("STALE", window.transcript())

    def test_real_formatter_emits_no_secret_even_when_clipping_inside_credential(self):
        provider = GenericMoonrakerProvider("PRIVATE_test_credential")
        store, generation, capabilities = start_store(provider, ("print_stats", "webhooks"))
        future_stamp = 11
        secret = "PRIVATE_test_credential"
        filename = "0123456789界e\u0301" + secret + "\x1b[2J"
        message = secret + "\x1b]0;malicious\x07\x9b\u202e"
        normalized = normalize_field("print_stats", "filename", filename, credential=secret,
                                     generation=generation, received_monotonic=future_stamp)
        self.assertIn("[redacted]", normalized.value)
        publish(store, provider, generation, capabilities, {
            "print_stats": {"filename": filename}, "webhooks": {"state_message": message},
        }, at=future_stamp, baseline=True)
        for columns in (31, 120):
            with self.subTest(cols=columns):
                window = RecordingWindow(24, columns)
                screen = Screen(window, RecordingColors())
                for offset in (0, 12):
                    draw_job(screen, store.snapshot(), now=14, offset=offset)
                output = window.transcript()
                self.assertNotIn("PRIVATE", output)
                self.assertIn("[redacted]", output)
                self.assertIn(r"\x1" if columns == 31 else r"\x1b", output)

    def test_reconnect_disposition_is_separate_from_klippy_state(self):
        provider = GenericMoonrakerProvider()
        store, generation, _ = start_store(provider, ())
        connecting = replace(store.snapshot(), connection=ConnectionState.CONNECTING, klippy=KlippyState.UNKNOWN,
                             retry_attempt=3, retry_at_monotonic=18.2)
        window = RecordingWindow(24, 80)
        screen = Screen(window, RecordingColors())
        draw_job(screen, connecting, now=16)
        self.assertIn("Link connecting", window.transcript())
        self.assertIn("Klippy unknown", window.transcript())
        self.assertIn("Retry #3 in 3s", window.transcript())
        for state in ConnectionState:
            self.assertEqual(connection_text(replace(connecting, connection=state)), state.value.replace("_", " "))
