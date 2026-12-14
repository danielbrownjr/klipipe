"""Deck preferences, focus and invalidation during instrument editing."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

from klipipe.workbench._model import EntityKind, Generation, MAX_ENTITIES
from klipipe.workbench.state import Snapshot, ThermalSample
from klipipe.workbench.ui.deck_layout import Grid, LayoutPreferences, resolve_deck
from klipipe.workbench.ui.instrument_editor import InstrumentEditor
from klipipe.workbench.ui.views import Workbench

from .test_workbench_deck_layout import entity, visible


WIDE = (77, 30)
A, B, C = ("heater_generic " + name for name in ("alpha", "beta", "gamma"))
FAN = "fan_generic alpha"


class InstrumentEditorTests(unittest.TestCase):
    def setUp(self):
        # Upstream discovery order and display labels cannot identify an edit.
        self.entities = (entity(C), entity(FAN, kind=EntityKind.FAN), entity(B), entity(A))

    def edit(self, editor, keys, entities=None):
        for key in keys:
            editor.edit(key, self.entities if entities is None else entities)

    def order(self, editor):
        return resolve_deck(editor.draft, *WIDE, self.entities).ordered_ids

    def test_edits_keep_pin_priority_and_fan_order_by_canonical_id(self):
        editor = InstrumentEditor(LayoutPreferences(), B)
        self.edit(editor, "p]]p-")
        self.assertEqual(editor.draft.pinned, (C, B))
        self.assertEqual(self.order(editor), (C, B, A, FAN))
        self.edit(editor, "x")
        self.assertEqual(self.order(editor), (B, A, FAN))
        self.assertEqual(editor.draft.pinned, (C, B))
        self.edit(editor, "xp")
        self.assertEqual(self.order(editor), (B, A, C, FAN))
        editor.selected_id = FAN
        self.edit(editor, "p")
        self.assertEqual(editor.draft.pinned, (B,))
        self.assertIn("thermal only", editor.notice)
        self.edit(editor, "-x")
        self.assertEqual(self.order(editor), (B, A, C))
        self.edit(editor, "x")
        self.assertEqual(self.order(editor), (B, A, FAN, C))

    def test_moving_ordinary_preserves_saved_pinned_position_for_unpin(self):
        editor = InstrumentEditor(LayoutPreferences(order=(A, B, C), pinned=(B,)), C)
        self.edit(editor, "-")
        self.assertEqual(editor.draft.order, (C, B, A))
        self.assertEqual(self.order(editor), (B, C, A, FAN))
        editor.selected_id = B
        self.edit(editor, "p")
        self.assertEqual(self.order(editor), (C, B, A, FAN))

    def test_missing_hidden_item_can_be_restored_without_erasing_priority(self):
        editor = InstrumentEditor(LayoutPreferences(order=(C, B, A), pinned=(B,), hidden=(B,)), B)
        missing = tuple(item for item in self.entities if item.object_id != B)
        self.assertIn("Missing Hidden Pinned", editor.content(missing)[0])
        self.edit(editor, "x", missing)
        self.assertIn("Missing Shown Pinned", editor.content(missing)[0])
        self.assertEqual(editor.draft, LayoutPreferences(order=(C, B, A), pinned=(B,)))
        self.assertEqual(self.order(editor), (B, C, A, FAN))

    def test_capacity_rejects_new_preference_and_can_clear_a_missing_hide(self):
        hidden = tuple(f"extruder{index}" for index in range(MAX_ENTITIES))
        preferences = LayoutPreferences(hidden=hidden)
        editor = InstrumentEditor(preferences, A)
        self.edit(editor, "x")
        self.assertIs(editor.draft, preferences)
        self.assertIn("32 preferred IDs", editor.notice)
        self.assertTrue(editor.content(self.entities)[0].startswith("1/36"))
        editor.selected_id = hidden[0]
        self.edit(editor, "x")
        self.assertNotIn(hidden[0], editor.draft.hidden)
        editor.selected_id = A
        self.edit(editor, "p")
        self.assertEqual(editor.draft.pinned, (A,))
        self.assertEqual(len(set(editor.draft.hidden + editor.draft.pinned)), MAX_ENTITIES)

    def test_overflow_pins_and_reordered_discovery_across_viewports(self):
        entities = tuple(entity(f"extruder{index}") for index in range(9))
        pins = tuple(item.object_id for item in reversed(entities))
        editor = InstrumentEditor(LayoutPreferences(), pins[0])
        for pinned in pins:
            editor.selected_id = pinned
            self.edit(editor, "p", entities)
        self.assertEqual(editor.draft.pinned, pins)
        for size, pane_ids in ((WIDE, pins[6:]), ((68, 20), pins[6:]),
                               ((31, 15), pins[6:7]), ((30, 14), ()), (WIDE, pins[6:])):
            layout = resolve_deck(editor.draft, *size, reversed(entities), pins[6])
            self.assertEqual(visible(layout), pane_ids)
            self.assertEqual(layout.selected_id, pins[6])
            self.assertEqual(layout.ordered_ids, pins)


class InstrumentInteractionTests(unittest.TestCase):
    def setUp(self):
        self.view = Workbench(SimpleNamespace(KEY_ENTER=343, KEY_UP=259, KEY_DOWN=258))
        self.snapshot = Snapshot(entities=(entity(C), entity(A), entity(B)))

    def press(self, keys, snapshot=None, size=WIDE):
        for key in keys:
            self.assertIsNone(self.view.key(ord(key), snapshot or self.snapshot, 10, size))

    def test_cancel_discards_preferences_and_keeps_committed_focus(self):
        preferences = LayoutPreferences(grid=Grid(2, 1), pinned=(A,))
        self.view.preferences = preferences
        self.view.deck_selection = B
        self.press("ipx]?-d\x1bp\x1b")
        self.assertEqual(self.view.page, "deck")
        self.assertIsNone(self.view.instrument_editor)
        self.assertIs(self.view.preferences, preferences)
        self.assertEqual(self.view.deck_selection, B)

    def test_hiding_selected_transfers_focus_and_restore_cannot_steal_it(self):
        self.view.preferences = LayoutPreferences(pinned=(A,))
        self.press("ix\n")
        self.assertEqual(self.view.deck_selection, B)
        self.press("i[x\n")
        self.assertEqual(self.view.deck_layout(self.snapshot, WIDE).ordered_ids, (A, B, C))
        self.assertEqual(self.view.deck_selection, B)
        self.press("f")
        self.assertEqual(self.view.deck_layout(self.snapshot, (31, 15)).selected_id, B)

    def test_recover_from_all_hidden_without_stealing_restored_focus(self):
        self.press("ix]x]x\n")
        self.assertIsNone(self.view.deck_selection)
        self.assertEqual(self.view.deck_layout(self.snapshot, WIDE).ordered_ids, ())
        self.press("i]x\n")
        self.assertEqual(self.view.deck_selection, B)
        self.press("i[x\n")
        self.assertEqual(self.view.deck_selection, B)
        self.assertEqual(self.view.deck_layout(self.snapshot, WIDE).ordered_ids, (A, B))

    def test_missing_requested_focus_survives_an_edit_until_explicit_navigation(self):
        self.view.deck_selection = B
        missing = replace(self.snapshot, entities=(entity(C), entity(A)), generation=Generation(2, 2))
        self.press("ip\n", missing)
        self.assertEqual(self.view.deck_selection, B)
        self.assertEqual(self.view.deck_layout(missing, (31, 15)).selected_id, A)
        self.assertEqual(self.view.deck_layout(self.snapshot, WIDE).selected_id, B)
        self.press("]", missing)
        self.assertEqual(self.view.deck_layout(self.snapshot, WIDE).selected_id, C)

    def test_grid_auto_and_full_reset_are_separate_and_reset_is_cancellable(self):
        preferences = LayoutPreferences(grid=Grid(2, 2), order=(C, A), pinned=(C,), hidden=(B,))
        self.view.preferences = preferences
        self.press("la\n")
        self.assertEqual(self.view.preferences, replace(preferences, grid=None))
        self.press("l2\nir\x1b")
        self.assertEqual(self.view.preferences, preferences)
        self.press("ir\n")
        self.assertEqual(self.view.preferences, LayoutPreferences())

    def test_frame_keys_follow_visible_content_and_empty_state(self):
        def frame(snapshot):
            layout = self.view.deck_layout(snapshot, WIDE)
            return self.view.frame_key(snapshot, WIDE, 10, None, layout=layout)

        self.view.preferences = LayoutPreferences(hidden=(B,))
        original = frame(self.snapshot)
        sample = (ThermalSample(Generation(), 2, 25, 60),)
        hidden_changed = replace(self.snapshot, histories={B: sample})
        self.assertEqual(original, frame(hidden_changed))
        self.assertNotEqual(original, frame(replace(self.snapshot, histories={A: sample})))
        self.press("i")
        editing = frame(self.snapshot)
        self.assertEqual(editing, frame(hidden_changed))
        self.press("x")
        self.assertNotEqual(editing, frame(self.snapshot))
        self.press("\x1b")
        self.view.preferences = LayoutPreferences(hidden=(A, B, C))
        self.assertNotEqual(frame(self.snapshot), frame(Snapshot()))
