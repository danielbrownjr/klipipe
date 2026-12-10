"""PHASEGLASS cells, outlines and palettes, adapted from the selected concept."""

import os

from ...interactive_terminal import cell_width
from ...terminal import render_console_text
from ..normalize import TEXT_LIMIT


THEMES = ("neon", "instrument", "mono")
# Background, outline, main type, quiet type, live, target, warning and accent.
_ROLES = ("base", "edge", "type", "dim", "live", "target", "warn", "accent")
_NEON_256 = (234, 60, 255, 245, 80, 221, 203, 141)
_INSTRUMENT_256 = (235, 102, 230, 145, 187, 179, 167, 151)
_NEON_BASIC = (0, 4, 7, 7, 6, 3, 1, 5)
_INSTRUMENT_BASIC = (0, 2, 7, 7, 2, 3, 1, 6)
_ASCII = str.maketrans({
    "—": "-", "–": "-", "◇": "*", "·": ".", "↗": "T", "°": "", "↑": "^",
    "↓": "v", "×": "x", "…": "~", "─": "-", "│": "|",
})
# A terminal can announce an arbitrary geometry. Limit view work without
# changing its actual size. The viewport includes all qualified sizes.
MAX_COLS = 512
MAX_ROWS = 128


def cells(text: str) -> int:
    return len(text) if text.isascii() else sum(map(cell_width, text))


def clip(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if text.isascii():
        return text[:width]
    result = []
    for char in text:
        size = cell_width(char)
        if size > width:
            break
        if size or result:  # An unattached combining mark can modify a border.
            result.append(char)
        width -= size
    return "".join(result)


class Screen:
    """Write bounded text to a curses window without refreshing the terminal."""

    def __init__(self, window, curses_module, *, color_setup=None, ascii_mode=False):
        self.window = window
        self.curses = curses_module
        encoding = getattr(window, "encoding", "").lower()
        self.ascii = ascii_mode or encoding in {"ascii", "us-ascii", "ansi_x3.4-1968"}
        self.resize()
        plain, bold, dim = curses_module.A_NORMAL, curses_module.A_BOLD, curses_module.A_DIM
        self._palettes = {
            "mono": dict(zip(_ROLES, (plain, dim, bold, dim, bold, plain,
                                      bold | curses_module.A_UNDERLINE, bold))),
        }
        self._init_colors(color_setup)
        self._theme = None
        self.theme("neon")

    def _init_colors(self, setup):
        curses = self.curses
        if setup is None or "NO_COLOR" in os.environ:
            return
        try:
            if not curses.has_colors():
                return
            # start_color and a terminfo initialize_pair can write. During
            # both operations only the private nonblocking tty is exposed.
            with setup():
                curses.start_color()
                if curses.COLORS < 8 or curses.COLOR_PAIRS <= len(_ROLES):
                    return
                colors = ((_NEON_256, _INSTRUMENT_256) if curses.COLORS >= 256
                          else (_NEON_BASIC, _INSTRUMENT_BASIC))
                if curses.COLOR_PAIRS <= 2 * len(_ROLES):
                    # Very small color tables still show Neon; other themes
                    # use their semantic monochrome style.
                    colors = colors[:1]
                for bank, (name, color_table) in enumerate(zip(THEMES, colors)):
                    palette = {}
                    for index, (role, color) in enumerate(zip(_ROLES, color_table), 1):
                        pair = bank * len(_ROLES) + index
                        curses.init_pair(pair, color, color_table[0])
                        attribute = curses.A_BOLD if role in {"type", "live", "warn", "accent"} else 0
                        palette[role] = curses.color_pair(pair) | attribute
                    self._palettes[name] = palette
        except (curses.error, OSError):
            pass  # Color is optional. Keep already installed safe styles.

    def theme(self, name: str) -> None:
        active = name if name in self._palettes else "mono"
        if active != self._theme:
            self._theme = active
            self.styles = self._palettes[active]
            self.window.bkgd(" ", self.styles["base"])

    def resize(self) -> None:
        rows, columns = self.window.getmaxyx()
        self.h, self.w = min(rows, MAX_ROWS), min(columns, MAX_COLS)

    @property
    def hr(self) -> str:
        return "-" if self.ascii else "─"

    @property
    def vr(self) -> str:
        return "|" if self.ascii else "│"

    def _display(self, value: str) -> str:
        # Peer text is masked upstream. Defend the actual write boundary
        # without quoting the literal backslashes of normalized escapes again.
        text = render_console_text(value[:TEXT_LIMIT].replace("\n", r"\n"))
        if self.ascii:
            return text.translate(_ASCII).encode("ascii", "replace").decode("ascii")
        return text

    def put(self, y: int, x: int, value: str, role="type", width=None) -> None:
        if not (0 <= y < self.h and 0 <= x < self.w):
            return
        limit = self.w - x - (y == self.h - 1)
        if width is not None:
            limit = min(limit, width)
        text = clip(self._display(value), limit)
        if text:
            try:
                self.window.addstr(y, x, text, self.styles[role])
            except (self.curses.error, UnicodeError):
                # Curses encoding or real geometry can differ from the frame.
                pass

    def rule(self, y: int, x: int, width: int, role="edge") -> None:
        self.put(y, x, self.hr * min(width, self.w), role)

    def panel(self, y: int, x: int, h: int, w: int, title: str, role="live") -> None:
        h, w = min(h, self.h - y), min(w, self.w - x)
        if h < 3 or w < 7:
            return
        corners = "++++" if self.ascii else "╭╮╰╯"
        self.put(y, x, corners[0] + self.hr * (w - 2) + corners[1], "edge")
        for row in range(1, h - 1):
            self.put(y + row, x, self.vr, "edge")
            self.put(y + row, x + w - 1, self.vr, "edge")
        self.put(y + h - 1, x, corners[2] + self.hr * (w - 2) + corners[3], "edge")
        self.put(y, x + 2, f" {title} ", role, width=w - 4)

    def right(self, y: int, stop: int, text: str, role="dim", floor=0) -> None:
        available = stop - floor
        if available > 0:
            shown = clip(self._display(text), available)
            self.put(y, stop - cells(shown), shown, role, width=available)
