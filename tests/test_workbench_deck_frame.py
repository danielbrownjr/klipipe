"""Frame-key behavior for the production Deck controller."""

from dataclasses import replace
import unittest

from klipipe.workbench._model import EntityKind, Generation
from klipipe.workbench.state import Entity, Snapshot, ThermalSample
from klipipe.workbench.ui.views import Workbench


SIZE = (77, 30)


def heaters(prefix):
    return tuple(Entity(f"heater_generic {prefix}{i}", EntityKind.HEATER, f"{prefix}{i}", {})
                 for i in range(6))


class DeckFrameTests(unittest.TestCase):
    def setUp(self):
        self.view = Workbench(None)
        self.visible = heaters("middle")
        self.after = heaters("z")
        self.snapshot = Snapshot(entities=self.visible + self.after)
        self.view.deck_selection = self.visible[0].object_id

    def key(self, snapshot):
        layout = self.view.deck_layout(snapshot, SIZE)
        return self.view.frame_key(snapshot, SIZE, 10, None, layout=layout)

    def test_frame_key_tracks_page_number_when_pane_assignments_stay_put(self):
        moved = replace(self.snapshot, entities=heaters("a") + self.visible)
        first = self.view.deck_layout(self.snapshot, SIZE)
        second = self.view.deck_layout(moved, SIZE)
        self.assertEqual(first.panes, second.panes)
        self.assertEqual((first.page_index, second.page_index), (0, 1))
        self.assertNotEqual(self.key(self.snapshot), self.key(moved))

    def test_deck_frame_key_uses_history_for_visible_scopes_only(self):
        sample = (ThermalSample(Generation(), 2, 25, 60),)
        visible_update = replace(self.snapshot, histories={self.visible[-1].object_id: sample})
        other_page_update = replace(self.snapshot, histories={self.after[0].object_id: sample})
        original = self.key(self.snapshot)
        self.assertNotEqual(original, self.key(visible_update))
        self.assertEqual(original, self.key(other_page_update))


if __name__ == "__main__":
    unittest.main()
