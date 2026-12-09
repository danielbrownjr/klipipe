"""Bounded, terminal-independent state for a single interactive command line."""

from collections import deque


MAX_LINE_BYTES = 16 * 1024
MAX_HISTORY_BYTES = 64 * 1024
MAX_HISTORY_ENTRIES = 100
_MAX_SEQUENCE = 16
_CONTROL_LIMIT = 512
_TOO_LONG = "line is full (16 KiB UTF-8 limit); delete text or clear it before sending"
_INVALID_PASTE = "paste ignored; enter one line of printable text"
_LONG_PASTE = "paste ignored; it would exceed the 16 KiB line limit"
_INCOMPLETE_CONTROL = "unfinished terminal sequence discarded"
_LONG_CONTROL = "terminal sequence exceeds the input limit; finish or cancel it"

_ESC = "\x1b"
_ST = "\x9c"
_ESCAPE_MODES = {"[": "csi", "O": "ss3", "]": "osc", "P": "string",
                 "X": "string", "^": "string", "_": "string"}
_C1_MODES = {"\x9b": "csi", "\x8f": "ss3", "\x9d": "osc", "\x90": "string",
             "\x98": "string", "\x9e": "string", "\x9f": "string"}
_PASTE_END = (_ESC + "[201~", "\x9b201~")

_CURSOR_KEYS = {"A": "older", "B": "newer", "C": "right", "D": "left", "H": "home", "F": "end"}
_CSI_KEYS = {**_CURSOR_KEYS, "1~": "home", "7~": "home", "4~": "end",
             "8~": "end", "3~": "delete"}
_EDIT_KEYS = {"\x01": "home", "\x05": "end", "\x04": "delete",
              "\x15": "clear", "\x08": "backspace", "\x7f": "backspace"}


class LineEditor:
    """Keep exact input text and a code-point cursor, apart from terminal I/O."""

    def __init__(self):
        self.text = ""
        self.cursor = 0
        self._size = 0
        self._oversize = False
        self._history: deque[str] = deque()
        self._history_bytes = 0
        self._history_index: int | None = None
        self._draft: tuple[str, int, int, bool] | None = None
        self._mode: str | None = None
        self._sequence: str | None = ""
        self._control_size = 0
        self._control_overlong = False
        self._discard_line_endings = False
        self._string_escape = False
        self._mouse_remaining = 0
        self._paste: list[str] | None = None
        self._paste_bytes = 0
        self._paste_failed: str | None = None
        self._paste_suffix = ""

    def key(self, char: str) -> tuple[str, str | None] | None:
        """Process one decoded character and return an action only when needed."""
        if self._paste is not None:
            return self._paste_key(char)
        if self._mode is not None:
            return self._control(char)
        if char == _ESC or char in _C1_MODES:
            self._start_control(char)
        elif char in "\r\n":
            if not self._discard_line_endings:
                return self._submit()
        elif char == "\x04" and not self.text:
            return "eof", None
        elif char in _EDIT_KEYS:
            self._discard_line_endings = False
            self._edit(_EDIT_KEYS[char])
        elif char.isprintable():
            self._discard_line_endings = False
            size = len(char.encode())
            if self._size + size > MAX_LINE_BYTES:
                if not self._oversize:
                    self._oversize = True
                    return "warning", _TOO_LONG
            else:
                self._insert(char, size)
        return None

    def _insert(self, text: str, size: int) -> None:
        self.text = self.text[:self.cursor] + text + self.text[self.cursor:]
        self.cursor += len(text)
        self._size += size

    def _submit(self) -> tuple[str, str]:
        if self._oversize:
            return "warning", _TOO_LONG
        submitted = self.text
        if submitted.strip():
            self._history.append(submitted)
            self._history_bytes += self._size
            while (len(self._history) > MAX_HISTORY_ENTRIES
                   or self._history_bytes > MAX_HISTORY_BYTES):
                self._history_bytes -= len(self._history.popleft().encode())
        self._edit("clear")
        self._history_index = None
        self._draft = None
        return "submit", submitted

    def _edit(self, action: str) -> None:
        if action == "home":
            self.cursor = 0
        elif action == "end":
            self.cursor = len(self.text)
        elif action == "left":
            self.cursor = max(0, self.cursor - 1)
        elif action == "right":
            self.cursor = min(len(self.text), self.cursor + 1)
        elif action == "clear":
            self.text, self.cursor, self._size, self._oversize = "", 0, 0, False
        elif action == "backspace" and self.cursor:
            self.cursor -= 1
            self._delete()
        elif action == "delete" and self.cursor < len(self.text):
            self._delete()
        elif action == "older":
            self._navigate(-1)
        elif action == "newer":
            self._navigate(1)

    def _delete(self) -> None:
        self._size -= len(self.text[self.cursor].encode())
        self.text = self.text[:self.cursor] + self.text[self.cursor + 1:]
        self._oversize = False

    def _navigate(self, step: int) -> None:
        if self._history_index is None:
            if not self._history or step > 0:
                return
            self._draft = self.text, self.cursor, self._size, self._oversize
            index = len(self._history) - 1
        else:
            index = self._history_index + step
        if index < 0:
            return
        if index == len(self._history):
            self.text, self.cursor, self._size, self._oversize = self._draft
            self._history_index = None
            self._draft = None
        else:
            self.text = self._history[index]
            self.cursor = len(self.text)
            self._size = len(self.text.encode())
            self._oversize = False
            self._history_index = index

    def _start_control(self, char: str) -> None:
        self._mode = "escape" if char == _ESC else _C1_MODES[char]
        self._sequence = ""
        self._control_size = 0
        self._control_overlong = False
        self._string_escape = False

    def _control(self, char: str) -> tuple[str, str | None] | None:
        mode = self._mode
        if mode == "mouse":
            # X10 mouse reports have a fixed three-character tail.
            self._mouse_remaining -= 1
            if not self._mouse_remaining:
                self._mode = None
            return None

        if char < " " and char != _ESC and not (mode in ("osc", "string") and char == "\x07"):
            self._mode = None
            if char == "\x04" and not self.text:
                return "eof", None
            # A damaged frame or a meta key may be followed by CRLF. Neither
            # half may submit the draft retained at recovery.
            self._discard_line_endings = True
            return "warning", _INCOMPLETE_CONTROL

        warning = None
        if not self._control_overlong:
            self._control_size += 1
            if self._control_size > _CONTROL_LIMIT:
                # Discard without buffering until the same frame terminates or
                # a recovery key cancels it. No tail becomes editable on size.
                self._control_overlong = True
                self._sequence = None
                warning = "warning", _LONG_CONTROL

        if mode in ("osc", "string"):
            if char == _ST or (self._string_escape and char == "\\") or (mode == "osc" and char == "\x07"):
                self._mode = None
            self._string_escape = char == _ESC
        elif char == _ESC or char in _C1_MODES:
            self._start_control(char)
        elif mode == "escape":
            self._mode = _ESCAPE_MODES.get(char)
            if " " <= char <= "/":
                self._mode = "escape-intermediate"
        elif mode == "escape-intermediate":
            if not " " <= char <= "/":
                self._mode = None
        else:
            self._control_sequence(char, mode)
        return warning

    def _control_sequence(self, char: str, mode: str) -> None:
        if "@" <= char <= "~":
            self._mode = None
            if self._sequence is None:
                return
            sequence = self._sequence + char
            if mode == "csi" and sequence == "M":
                # The classic mouse report appends button, x and y.
                self._mode, self._mouse_remaining = "mouse", 3
            elif mode == "csi" and sequence == "200~":
                self._paste, self._paste_bytes, self._paste_failed, self._paste_suffix = [], 0, None, ""
            else:
                action = (_CSI_KEYS if mode == "csi" else _CURSOR_KEYS).get(sequence)
                if action is not None:
                    self._discard_line_endings = False
                    self._edit(action)
        elif self._sequence is not None:
            if " " <= char <= "?" and len(self._sequence) < _MAX_SEQUENCE:
                self._sequence += char
            else:
                self._sequence = None

    def _paste_key(self, char: str) -> tuple[str, str] | None:
        if self._paste_suffix or char in (_ESC, "\x9b"):
            self._paste_suffix += char
            if self._paste_suffix in _PASTE_END:
                message = self._paste_failed
                if message is None:
                    if self._paste_bytes:
                        self._discard_line_endings = False
                    self._insert("".join(self._paste), self._paste_bytes)
                self._paste = None
                return ("warning", message) if message is not None else None
            if not any(marker.startswith(self._paste_suffix) for marker in _PASTE_END):
                self._reject_paste(_INVALID_PASTE)
                self._paste_suffix = char if char in (_ESC, "\x9b") else ""
        elif self._paste_failed is None:
            if not char.isprintable():
                self._reject_paste(_INVALID_PASTE)
            else:
                size = len(char.encode())
                if self._size + self._paste_bytes + size > MAX_LINE_BYTES:
                    self._reject_paste(_LONG_PASTE)
                else:
                    self._paste.append(char)
                    self._paste_bytes += size
        return None

    def _reject_paste(self, message: str) -> None:
        if self._paste_failed is None:
            self._paste_failed = message
        self._paste.clear()
