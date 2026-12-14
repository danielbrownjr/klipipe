"""Session-local editing of the Deck resolver's immutable preferences."""

from dataclasses import replace

from .._model import MAX_ENTITIES, EntityKind
from .deck_layout import LayoutPreferences, instrument_order


class InstrumentEditor:
    def __init__(self, preferences, selected_id):
        self.draft = preferences
        self.selected_id = selected_id
        self.notice = ""

    def _choices(self, entities):
        ordinary = instrument_order(self.draft, entities)
        return tuple(dict.fromkeys((*self.draft.pinned, *ordinary))), ordinary

    def _selected(self, choices):
        return self.selected_id if self.selected_id in choices else next(iter(choices), None)

    def edit(self, key, entities):
        self.notice = ""
        if key == "r":
            self.draft = LayoutPreferences()
            self.notice = "Reset pending"
            return
        choices, ordinary = self._choices(entities)
        selected = self._selected(choices)
        if selected is None:
            return
        self.selected_id = selected
        if key in "[]":
            step = -1 if key == "[" else 1
            self.selected_id = choices[(choices.index(selected) + step) % len(choices)]
        elif key in "-+":
            self._move(selected, ordinary, -1 if key == "-" else 1)
        elif key == "x":
            self._toggle("hidden", selected)
        elif key == "p":
            if selected not in self.draft.pinned:
                kind = next((entity.kind for entity in entities if entity.object_id == selected), None)
                if kind is None or kind is EntityKind.FAN:
                    self.notice = "Pin available thermal only"
                    return
            self._toggle("pinned", selected)

    def _update(self, field, values):
        try:
            self.draft = replace(self.draft, **{field: values})
        except ValueError:  # All edited identities are valid and distinct.
            self.notice = f"{MAX_ENTITIES} preferred IDs maximum"

    def _toggle(self, field, selected):
        values = getattr(self.draft, field)
        updated = (tuple(value for value in values if value != selected)
                   if selected in values else (*values, selected))
        self._update(field, updated)

    def _move(self, selected, ordinary, step):
        pins = self.draft.pinned
        if selected in pins:
            field, group, order = "pinned", pins, list(pins)
        else:
            field = "order"
            group = tuple(object_id for object_id in ordinary if object_id not in pins)
            order = list(ordinary)
        target = group.index(selected) + step
        if not 0 <= target < len(group):
            return
        first, second = order.index(selected), order.index(group[target])
        order[first], order[second] = order[second], order[first]
        # Save the reordered prefix and the previous explicit order. Default
        # items beyond that prefix still follow the resolver's default order.
        end = max(len(getattr(self.draft, field)), first + 1, second + 1)
        self._update(field, tuple(order[:end]))

    def content(self, entities):
        """The displayed choice and its states without depending on field values."""
        choices, _ = self._choices(entities)
        selected = self._selected(choices)
        if selected is None:
            return ("No instruments available", "", "r Reset", self.notice)
        pinned = selected in self.draft.pinned
        hidden = selected in self.draft.hidden
        available = any(entity.object_id == selected for entity in entities)
        status = (f"{choices.index(selected) + 1}/{len(choices)}"
                  f" {'Present' if available else 'Missing'}"
                  f" {'Hidden' if hidden else 'Shown'}"
                  + (" Pinned" if pinned else ""))
        pin = "Unpin" if pinned else "Pin"
        visibility = "Show" if hidden else "Hide"
        return status, selected, f"p {pin}  x {visibility}  r Reset", self.notice
