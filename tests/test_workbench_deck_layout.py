"""Pure PHASEGLASS Deck preference, geometry, and assignment tests."""

from dataclasses import replace
from itertools import combinations, permutations
import unittest
from unittest.mock import patch

from klipipe.workbench._model import EntityKind, FieldState, FieldValue, Generation, MAX_ENTITIES, MAX_OBJECT_ID
from klipipe.workbench.state import Entity
from klipipe.workbench.ui.deck_layout import (
    FallbackReason, Grid, LayoutPreferences, Rect, resolve_deck, resolve_geometry,
)


def entity(object_id, *, kind=EntityKind.SENSOR, label="Sensor"):
    return Entity(object_id, kind, label, {})


def visible(layout):
    return tuple(pane.entity_id for pane in layout.panes if pane.entity_id is not None)


class GridAndGeometryTests(unittest.TestCase):
    def test_grid_dimensions_accept_only_supported_integer_counts(self):
        for columns in range(1, 4):
            for rows in range(1, 3):
                with self.subTest(columns=columns, rows=rows):
                    expected = Grid(columns, rows)
                    self.assertEqual(resolve_geometry(120, 36, expected).grid, expected)
        for dimensions in ((0, 1), (4, 1), (3, 0), (3, 3), (-1, 2),
                           (True, 2), (2, False), (3.0, 2), ("3", 2)):
            with self.subTest(dimensions=dimensions), self.assertRaises((TypeError, ValueError)):
                Grid(*dimensions)

    def test_automatic_grid_at_panel_and_terminal_boundaries(self):
        for columns, rows, grid, fallback in (
            (160, 48, Grid(3, 2), None),
            (120, 36, Grid(3, 2), None),
            (77, 30, Grid(3, 2), None),
            (76, 30, Grid(3, 1), FallbackReason.REDUCED_GRID),
            (77, 29, Grid(3, 1), FallbackReason.REDUCED_GRID),
            (80, 24, Grid(3, 1), FallbackReason.REDUCED_GRID),
            (68, 20, Grid(3, 1), FallbackReason.REDUCED_GRID),
            (67, 20, Grid(1, 1), FallbackReason.COMPACT),
            (68, 19, Grid(1, 1), FallbackReason.COMPACT),
            (31, 15, Grid(1, 1), FallbackReason.COMPACT),
            (30, 15, None, FallbackReason.BELOW_MINIMUM),
            (31, 14, None, FallbackReason.BELOW_MINIMUM),
        ):
            with self.subTest(columns=columns, rows=rows):
                actual = resolve_geometry(columns, rows)
                self.assertEqual(actual.grid, grid)
                self.assertEqual(actual.fallback, fallback)

    def test_minimum_compact_view_keeps_scope_and_reading_index(self):
        actual = resolve_geometry(31, 15)
        self.assertEqual(actual.scopes, (Rect(3, 0, 6, 31),))
        self.assertEqual(actual.summary, Rect(9, 0, 4, 31))
        self.assertIsNone(actual.lower_band)

    def test_cover_does_not_create_panes_or_lower_panels(self):
        actual = resolve_geometry(0, 0, Grid(3, 2))
        self.assertIsNone(actual.grid)
        self.assertEqual(actual.scopes, ())
        self.assertIsNone(actual.lower_band)
        self.assertIsNone(actual.summary)
        self.assertEqual(actual.fallback, FallbackReason.BELOW_MINIMUM)

    def test_invalid_viewport_and_preferred_grid_inputs_are_rejected(self):
        for columns, rows in ((-1, 20), (80, -1), (80.0, 30), (80, True)):
            with self.subTest(columns=columns, rows=rows), self.assertRaises((TypeError, ValueError)):
                resolve_geometry(columns, rows)
        with self.assertRaises((TypeError, ValueError)):
            resolve_geometry(80, 30, (3, 2))
        with self.assertRaises((TypeError, ValueError)):
            LayoutPreferences(grid=(3, 2))

    def test_explicit_grid_can_reduce_and_recover_on_resize(self):
        preference = LayoutPreferences(grid=Grid(3, 2))
        instruments = tuple(entity(f"temperature_sensor sensor_{i}") for i in range(8))
        original = resolve_deck(preference, 80, 36, instruments, instruments[6].object_id)
        for columns, rows in ((80, 24), (31, 15), (30, 14), (1024, 300), (80, 36)) * 2:
            with self.subTest(columns=columns, rows=rows):
                resized = resolve_deck(preference, columns, rows, instruments, instruments[6].object_id)
                self.assertEqual(preference.grid, Grid(3, 2))
                if (columns, rows) == (80, 24):
                    self.assertEqual(resized.geometry.grid, Grid(3, 1))
                    self.assertEqual(resized.geometry.fallback, FallbackReason.REDUCED_GRID)
                if (columns, rows) == (80, 36):
                    self.assertEqual(resized, original)

    def test_panels_respect_virtual_viewport_gutters_and_chrome(self):
        for columns, rows, preference in ((31, 15, None), (68, 20, None),
                                           (120, 36, Grid(1, 2)), (79, 31, None),
                                           (10**8, 10**8, None)):
            with self.subTest(columns=columns, rows=rows, preference=preference):
                actual = resolve_geometry(columns, rows, preference)
                self.assertEqual((actual.columns, actual.rows), (min(columns, 512), min(rows, 128)))
                sections = actual.scopes + tuple(
                    rect for rect in (actual.summary, actual.lower_band) if rect is not None
                )
                self.assertEqual(len(actual.scopes), actual.grid.columns * actual.grid.rows)
                self.assertEqual(actual.scopes[0].y, 3)
                for rect in sections:
                    self.assertGreater(rect.width, 0)
                    self.assertGreater(rect.height, 0)
                    self.assertGreaterEqual(rect.y, 3)
                    self.assertGreaterEqual(rect.x, 0)
                    self.assertLessEqual(rect.x + rect.width, actual.columns)
                    self.assertLessEqual(rect.y + rect.height, actual.rows - 2)
                for first, second in combinations(sections, 2):
                    self.assertTrue(first.x + first.width <= second.x or second.x + second.width <= first.x
                                    or first.y + first.height <= second.y or second.y + second.height <= first.y)
                for i in range(1, actual.grid.columns):
                    previous, current = actual.scopes[i - 1:i + 1]
                    self.assertEqual(current.x, previous.x + previous.width + 1)
                if actual.grid.rows == 2:
                    self.assertEqual(actual.scopes[actual.grid.columns].y,
                                     actual.scopes[0].y + actual.scopes[0].height + 1)
                if actual.lower_band:
                    self.assertEqual(actual.lower_band.y + actual.lower_band.height, actual.rows - 2)


class PreferencesAndAssignmentTests(unittest.TestCase):
    def test_preferences_own_immutable_copies_of_ordered_inputs(self):
        order = ["heater_bed", "extruder1"]
        pinned = ["extruder1"]
        hidden = ["heater_bed"]
        preference = LayoutPreferences(order=order, pinned=pinned, hidden=hidden)
        order.reverse()
        pinned.clear()
        hidden.append("fan")
        self.assertIsNone(preference.grid)
        self.assertEqual(preference.order, ("heater_bed", "extruder1"))
        self.assertEqual(preference.pinned, ("extruder1",))
        self.assertEqual(preference.hidden, ("heater_bed",))

    def test_preference_validation_rejects_duplicate_invalid_and_overlimit_ids(self):
        for setting in ("order", "pinned", "hidden"):
            for ids in (("heater_bed", "heater_bed"), ("",), (" heater_bed",), ("heater_bed ",),
                        ("sensor\x1b[31m",), ("sensor-é",), ("a" * (MAX_OBJECT_ID + 1),), (None,)):
                with self.subTest(setting=setting, ids=ids), self.assertRaises((TypeError, ValueError)):
                    LayoutPreferences(**{setting: ids})
        ids = tuple(f"temperature_sensor s{i}" for i in range(MAX_ENTITIES))
        with self.assertRaises((TypeError, ValueError)):
            LayoutPreferences(order=ids, pinned=("extruder",))
        self.assertEqual(LayoutPreferences(order=ids, pinned=ids[:1], hidden=ids[:1]).order, ids)
        bounded_identity = "temperature_sensor " + "x" * (MAX_OBJECT_ID - len("temperature_sensor "))
        self.assertEqual(LayoutPreferences(pinned=(bounded_identity,)).pinned, (bounded_identity,))
        with self.assertRaises((TypeError, ValueError)):
            LayoutPreferences(order="heater_bed")

    def test_pins_hide_and_manual_order_are_stable_across_discovery_order(self):
        instruments = (
            entity("temperature_sensor Tank", label="Same label"),
            entity("temperature_sensor tank", label="Same label"),
            entity("heater_bed", kind=EntityKind.HEATER),
            entity("extruder", kind=EntityKind.EXTRUDER),
            entity("fan", kind=EntityKind.FAN),
        )
        preference = LayoutPreferences(
            order=("fan", "temperature_sensor tank"),
            pinned=("fan", "heater_bed", "extruder"),
            hidden=("heater_bed",),
        )
        expected = ("extruder", "fan", "temperature_sensor tank", "temperature_sensor Tank")
        for discovery in permutations(instruments):
            actual = resolve_deck(preference, 120, 36, discovery)
            self.assertEqual(actual.ordered_ids, expected)
            self.assertEqual(visible(actual), expected)
        restored = resolve_deck(replace(preference, hidden=()), 120, 36, instruments)
        self.assertEqual(restored.ordered_ids, ("heater_bed",) + expected)
        self.assertEqual(preference.hidden, ("heater_bed",))

    def test_default_order_preserves_case_sensitive_canonical_identity(self):
        instruments = (
            entity("temperature_sensor tank"),
            entity("temperature_sensor Tank"),
            entity("fan", kind=EntityKind.FAN),
        )
        actual = resolve_deck(LayoutPreferences(), 120, 36, instruments)
        self.assertEqual(actual.ordered_ids, ("temperature_sensor Tank", "temperature_sensor tank", "fan"))

    def test_missing_pin_returns_to_its_preferred_position(self):
        instruments = (
            entity("heater_bed", kind=EntityKind.HEATER),
            entity("extruder", kind=EntityKind.EXTRUDER),
            entity("extruder1", kind=EntityKind.EXTRUDER),
        )
        preference = LayoutPreferences(pinned=("extruder1", "heater_bed"))
        original = resolve_deck(preference, 120, 36, instruments, "extruder1")
        missing = resolve_deck(preference, 120, 36, instruments[:-1], "extruder1")
        self.assertNotIn("extruder1", missing.ordered_ids)
        self.assertIn(missing.selected_id, missing.ordered_ids)
        self.assertEqual(preference.pinned, ("extruder1", "heater_bed"))
        self.assertEqual(resolve_deck(preference, 120, 36, reversed(instruments), "extruder1"), original)

    def test_empty_cover_and_partial_decks_do_not_create_entity_ids(self):
        preference = LayoutPreferences()
        instruments = (entity("extruder", kind=EntityKind.EXTRUDER),)
        for layout in (
            resolve_deck(preference, 120, 36, ()),
            resolve_deck(LayoutPreferences(hidden=("extruder",)), 120, 36, instruments),
        ):
            self.assertEqual(layout.page_count, 0)
            self.assertIsNone(layout.selected_id)
            self.assertFalse(visible(layout))
        cover = resolve_deck(preference, 30, 15, instruments, "extruder")
        self.assertEqual(cover.page_count, 0)
        self.assertEqual(cover.selected_id, "extruder")
        self.assertEqual(cover.panes, ())
        partial = resolve_deck(preference, 120, 36, instruments)
        self.assertEqual(partial.page_count, 1)
        self.assertEqual(tuple(pane.entity_id for pane in partial.panes), ("extruder",) + (None,) * 5)
        self.assertEqual(tuple(pane.rect for pane in partial.panes), partial.geometry.scopes)

    def test_paging_is_zero_based_and_anchored_to_the_selected_identity(self):
        instruments = tuple(entity(f"temperature_sensor s{i:02}") for i in range(13))
        ids = tuple(item.object_id for item in instruments)
        for selected_index, expected_ids in ((0, ids[:6]), (7, ids[6:12]), (12, ids[12:])):
            with self.subTest(selected_index=selected_index):
                layout = resolve_deck(LayoutPreferences(), 80, 36, reversed(instruments), ids[selected_index])
                self.assertEqual(layout.page_index, selected_index // 6)
                self.assertEqual(layout.page_count, 3)
                self.assertEqual(layout.selected_id, ids[selected_index])
                self.assertEqual(visible(layout), expected_ids)
        selected = ids[7]
        narrow = resolve_deck(LayoutPreferences(), 31, 15, instruments, selected)
        self.assertEqual(narrow.page_index, 7)
        self.assertEqual(narrow.page_count, len(ids))
        self.assertEqual(narrow.summary_ids, ids[6:9])
        self.assertEqual(visible(narrow), (selected,))
        with self.assertRaises((TypeError, ValueError)):
            resolve_deck(LayoutPreferences(), 80, 36, instruments, "selected\x00")

    def test_layout_uses_entities_even_when_their_data_is_stale_or_labels_change(self):
        preference = LayoutPreferences(pinned=("temperature_sensor sensor",))
        original = entity("temperature_sensor sensor")
        stale = replace(
            original, label="Different label",
            fields={"temperature": FieldValue(22, FieldState.STALE, "sensor", 1, Generation())},
        )
        expected = resolve_deck(preference, 80, 30, (original,))
        with patch.dict("os.environ", {"NO_COLOR": "1", "TERM": "dumb"}):
            self.assertEqual(resolve_deck(preference, 80, 30, (stale,)), expected)

    def test_entity_cap_is_reused_and_input_is_validated(self):
        instruments = tuple(entity(f"temperature_sensor s{i:02}") for i in range(MAX_ENTITIES))
        expected = tuple(item.object_id for item in instruments)
        reached = set()
        for item in instruments:
            layout = resolve_deck(LayoutPreferences(), 120, 36, iter(instruments), item.object_id)
            reached.update(visible(layout))
            self.assertEqual(layout.ordered_ids, expected)
            self.assertLessEqual(len(layout.panes), 6)
        self.assertEqual(reached, set(expected))
        with self.assertRaises((TypeError, ValueError)):
            resolve_deck(LayoutPreferences(), 120, 36, instruments + (entity("extruder"),))
        with self.assertRaises((TypeError, ValueError)):
            resolve_deck(LayoutPreferences(), 120, 36, (instruments[0], instruments[0]))
        for invalid in (entity("trailing "), entity("line\nfeed"), entity("a" * (MAX_OBJECT_ID + 1))):
            with self.subTest(invalid=invalid), self.assertRaises((TypeError, ValueError)):
                resolve_deck(LayoutPreferences(), 120, 36, (invalid,))
