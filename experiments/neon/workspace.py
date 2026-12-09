"""Framework-free, synthetic-only workbench for the Neon experiment."""

from collections import deque
from copy import copy
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
import re
import sys

from model import CATALOG, MAX_COMMAND_BYTES, Event, MockEndpoint, safe_text


CASES = ("rounding", "mixed", "restored", "leaked")
MAX_OFFERS = 8
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*", re.ASCII)
_FIRST = re.compile(r"^ *([A-Za-z_][A-Za-z0-9_]*)?(?= |$)", re.ASCII)
_CATALOG_NAMES = dict(CATALOG)
_EDITOR_KEYS = {
    "left": "\x1b[D", "right": "\x1b[C", "home": "\x01", "end": "\x05",
    "up": "\x1b[A", "down": "\x1b[B", "delete": "\x1b[3~",
    "backspace": "\x7f", "clear": "\x15", "eof": "\x04",
}


@dataclass(frozen=True)
class Difference:
    field: str
    before: str | None
    after: str | None
    disposition: str
    rounding: bool


@dataclass(frozen=True)
class Comparison:
    before_at: str | None
    after_at: str | None
    rows: tuple[Difference, ...]
    output: str
    code: int


def _classic(repo):
    """Use Klipipe from the experimental checkout when it is not installed."""
    sys.path.insert(0, str(repo / "src"))
    try:
        return import_module("klipipe.editor"), import_module("klipipe.snapshot")
    finally:
        sys.path.pop(0)


def _display(entry):
    if not entry["available"]:
        return None
    value = entry["value"]
    return str(value).lower() if type(value) is bool else str(value)


class Workspace:
    """Keep advisory discovery, editing and explicit mock submission separate."""

    def __init__(self, demo, repo_root, secret=""):
        self.demo = demo
        self.repo = Path(repo_root)
        editor, self.snapshot = _classic(self.repo)
        self.editor = editor.LineEditor()
        self.endpoint = MockEndpoint()
        self.secret = secret
        self.show_text = False
        self._overflow = False
        self._paste_origin = None
        self._comparisons = {}
        self._console = deque(maxlen=100)

    @property
    def draft(self):
        return self.editor.text

    @property
    def cursor(self):
        return self.editor.cursor

    @property
    def request_count(self):
        return self.endpoint.count

    @property
    def pasting(self):
        return self.editor._paste is not None

    @property
    def catalog_status(self):
        frame = self.demo.frame
        if frame.connection != "LINK UP" or frame.age is None:
            return "unavailable"
        if frame.age > 5:
            return "stale"
        return "current"

    def _first(self):
        match = _FIRST.match(self.draft)
        if match is None:
            return None
        token = match[1] or ""
        start = match.start(1) if token else match.end()
        end = start + len(token)
        if start <= self.cursor <= end:
            return start, end
        return None

    def suggest(self, prefix=None):
        """Return a bounded list of literal first-token matches from this fixture."""
        if self.catalog_status != "current":
            return ()
        if prefix is None:
            span = self._first()
            if span is None:
                return ()
            prefix = self.draft[span[0]:self.cursor]
        if not isinstance(prefix, str) or len(prefix) > 64:
            return ()
        if prefix and not _TOKEN.fullmatch(prefix):
            return ()
        prefix = prefix.upper()
        return tuple(sorted(
            (name, label) for name, label in CATALOG
            if name.startswith(prefix) and not (self.secret and self.secret in name)
        ))[:MAX_OFFERS]

    def choose(self, name):
        """Apply a catalog choice to the draft without invoking Enter."""
        # The display cap bounds suggestions, not the exact validated name.
        if (not isinstance(name, str) or self.catalog_status != "current" or name not in _CATALOG_NAMES
                or self.pasting or self.editor._mode is not None or (self.secret and self.secret in name)):
            return False
        span = self._first()
        if span is None:
            return False
        start, end = span
        complete = self.draft[:start] + name + self.draft[end:]
        if len(complete.encode("utf-8")) > MAX_COMMAND_BYTES:
            return False
        editor = copy(self.editor)
        editor.key("\x15")
        for char in complete:
            editor.key(char)
        if editor.text != complete:
            return False
        for _ in range(len(complete) - (start + len(name))):
            for char in _EDITOR_KEYS["left"]:
                editor.key(char)
        self.editor = editor
        self._overflow = False
        return True

    def type_text(self, text):
        """Insert one bounded printable block and keep a rejected paste atomic."""
        if (self.pasting or self.editor._mode is not None or not isinstance(text, str)
                or len(text) > MAX_COMMAND_BYTES
                or any(not char.isprintable() for char in text)
                or len(self.draft.encode("utf-8")) + len(text.encode("utf-8")) > MAX_COMMAND_BYTES):
            return False
        for char in text:
            self.editor.key(char)
        return True

    def edit(self, key):
        """Process a supported editing key without ever submitting a command."""
        if not isinstance(key, str):
            return None
        if len(key) == 1:
            if (self.pasting or self.editor._mode is not None
                    or key in ("\x1b", "\x8f", "\x90", "\x98", "\x9b", "\x9d", "\x9e", "\x9f")):
                return self._control_key(key)
            if key in ("\r", "\n"):
                return None
        if key not in _EDITOR_KEYS:
            if len(key) == 1 and key.isprintable():
                if not self.type_text(key):
                    self._overflow = True
                    return ("warning", "Draft over the mock byte limit")
            return None
        before = self.draft
        result = None
        for char in _EDITOR_KEYS[key]:
            result = self.editor.key(char)
        if self.draft != before or key == "clear":
            self._overflow = False
        return result

    def _control_key(self, char):
        # WP4's parser keeps split replies and bracketed paste out of ordinary
        # editing. Keep a draft checkpoint until a whole paste has validated
        # against Neon's lower mock limit.
        was_pasting = self.pasting
        original = copy(self.editor) if char == "~" and not was_pasting else None
        result = self.editor.key(char)
        if not was_pasting and self.pasting:
            # The pinned parser enters paste only on a '~' terminator.
            original._mode = None
            original._sequence = ""
            self._paste_origin = original
        elif was_pasting and not self.pasting:
            if len(self.draft.encode("utf-8")) > MAX_COMMAND_BYTES:
                self.editor = self._paste_origin
                result = ("warning", "Paste exceeds the mock byte limit")
            self._paste_origin = None
        return result

    def submit(self):
        """Dispatch one explicit line to the local sink and return its simulated reply."""
        if (self._overflow or self.pasting or self.editor._mode is not None or not self.draft.strip()
                or len(self.draft.encode("utf-8")) > MAX_COMMAND_BYTES):
            return None
        action = self.editor.key("\r")
        if action is None or action[0] != "submit":
            return None
        reply = self.endpoint.submit(action[1])
        if reply is not None:
            self._console.append(Event(self.demo.frame.tick, "mock", "response", reply))
        return reply

    def toggle_observation_text(self):
        self.show_text = not self.show_text
        return self.show_text

    def observations(self):
        """Retain source and continuity labels with independently disclosed bodies."""
        return tuple(
            Event(event.tick, event.source, event.kind,
                  safe_text(event.text, self.secret) if self.show_text else "")
            for event in self.demo.events if event.source != "mock"
        )

    def console(self):
        live = [event for event in self.observations() if event.source == "response"]
        return tuple(sorted((*live, *self._console), key=lambda event: event.tick))

    def afterimage(self, case="rounding"):
        """Read the shipped exact fixtures and expose the production comparison."""
        if case not in CASES:
            return Comparison(None, None, (), "Unknown Afterimage fixture", 2)
        if case in self._comparisons:
            return self._comparisons[case]
        root = self.repo / "docs" / "examples" / "afterimage"
        first = "leaked" if case == "mixed" else case
        try:
            before = self.snapshot.read_snapshot(str(root / f"{first}-before.json"))
            after = self.snapshot.read_snapshot(str(root / f"{case}-after.json"))
        except OSError:
            return Comparison(None, None, (), "Afterimage fixtures unavailable", 1)
        except ValueError:
            return Comparison(None, None, (), "Invalid Afterimage fixture", 2)
        output, code = self.snapshot.compare(before, after)
        rounding = set()
        field = None
        for line in output.splitlines():
            if line.startswith("gcode_move."):
                field = line.partition(":")[0].removeprefix("gcode_move.")
            elif line == "  (consistent with floating-point rounding)":
                rounding.add(field)
        rows = []
        for field in self.snapshot.FIELDS:
            left = before["fields"][field]
            right = after["fields"][field]
            if not (left["available"] and right["available"]):
                status = "unavailable"
            elif left["value"] == right["value"]:
                status = "equal"
            else:
                status = "changed"
            rows.append(Difference(field, _display(left), _display(right), status, field in rounding))
        comparison = Comparison(before["captured_at"], after["captured_at"], tuple(rows), output, code)
        self._comparisons[case] = comparison
        return comparison
