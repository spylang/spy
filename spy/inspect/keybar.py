"""
The bar at the bottom of the window, with the most common keys (like `htop`).
"""

from typing import Optional

from rich.style import Style
from rich.text import Text
from textual.geometry import Size
from textual.timer import Timer
from textual.widget import Widget

from spy.inspect.palette import DARK, Palette

# (key, label), from the most to the least important: when the window is narrow the
# ones in the middle, from the last, are dropped. `Help` (the first) and `Quit` (the
# last) are always shown.
KEYS = [
    ("F1/?", "Help"),
    ("Tab", "Node"),
    ("←→", "(un)pretty"),
    ("p", "Rules"),
    ("c", "Colors"),
    ("n", "Node names"),
    ("t", "Theme"),
    ("m", "Max"),
    ("F6", "Pane"),
    ("q", "Quit"),
]

# a space on both sides of the bar
PADDING = 1


def item_width(item: tuple[str, str]) -> int:
    key, label = item
    # the key, then the label with a space on each side
    return len(key) + len(label) + 2


def key_bar_items(width: int) -> list[tuple[str, str]]:
    """
    The keys which fit in `width` columns.
    """
    first, last = KEYS[0], KEYS[-1]
    room = width - 2 * PADDING
    room -= sum(item_width(i) + 1 for i in (first, last))
    items = []
    for item in KEYS[1:-1]:
        room -= item_width(item) + 1
        if room < 0:
            break
        items.append(item)
    return [first, *items, last]


class KeyBar(Widget):
    DEFAULT_CSS = "KeyBar { height: 1; dock: bottom; }"

    def __init__(self) -> None:
        super().__init__(id="keybar")
        self.palette = DARK

    def set_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.styles.background = palette.bg_title
        self.styles.color = palette.fg_title
        self.refresh()

    def render_text(self, width: int) -> Text:
        p = self.palette
        key_style = Style(
            color=p.fg_title_focused, bgcolor=p.bg_title_focused, bold=True
        )
        label_style = Style(color=p.fg, bgcolor=p.active_unfocused)
        text = Text(" " * PADDING, no_wrap=True, overflow="crop")
        for key, label in key_bar_items(width):
            text.append(key, key_style)
            text.append(f" {label} ", label_style)
            text.append(" ")
        return text

    def render(self) -> Text:
        return self.render_text(self.size.width)


KEY_NAMES = {
    "up": "↑",
    "down": "↓",
    "left": "←",
    "right": "→",
    "escape": "Esc",
    "question_mark": "?",
    "comma": ",",
    "full_stop": ".",
    "plus": "+",
    "minus": "-",
    "space": "Space",
    "enter": "Enter",
    "pageup": "PgUp",
    "pagedown": "PgDn",
    "home": "Home",
    "end": "End",
    "tab": "Tab",
}


def key_label(key: str) -> str:
    """
    How we show a key: "shift+tab" -> "Shift+Tab", "ctrl+right" -> "Ctrl+→".
    """
    parts = key.split("+")
    names = []
    for part in parts:
        if part in KEY_NAMES:
            names.append(KEY_NAMES[part])
        elif part in ("ctrl", "shift", "alt", "meta"):
            names.append(part.capitalize())
        elif len(part) > 1 and part[0] == "f" and part[1:].isdigit():
            names.append(part.upper())  # f6 -> F6
        else:
            names.append(part.upper() if len(part) == 1 else part.capitalize())
    return "+".join(names)


class KeyPress(Widget):
    """
    Shows the last key which the user pressed, for videos: it is drawn over the panes,
    in the bottom right corner, and it goes away after a while.
    """

    DEFAULT_CSS = """
    KeyPress {
        layer: above;
        dock: bottom;
        width: auto;
        height: 1;
    }
    """
    TIMEOUT = 1.5
    # how long the chip is hidden between two keys
    FLASH = 0.08

    def __init__(self) -> None:
        super().__init__(id="keypress")
        self.palette = DARK
        self.text = ""
        self.display = False
        self._timer: Optional[Timer] = None

    def set_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.refresh()

    def show(self, key: str) -> None:
        """
        Show a key. The chip is hidden for a moment first: if the user presses the same
        key many times, we must be able to see that it is a new press.
        """
        self.text = key_label(key)
        self.display = False
        if self._timer is not None:
            self._timer.stop()
        self._timer = self.set_timer(self.FLASH, self.appear)

    def appear(self) -> None:
        # Textual cannot dock a widget to a corner: we move it to the right by hand. It is
        # on the row above the key bar, so it hides as little code as possible
        width = len(self.text) + 2
        self.styles.offset = (self.app.size.width - width - 1, -1)
        self.display = True
        self.refresh(layout=True)
        self._timer = self.set_timer(self.TIMEOUT, self.expire)

    def expire(self) -> None:
        self.display = False

    def render_text(self) -> Text:
        p = self.palette
        style = Style(color=p.tag_fg, bgcolor=p.tag_bg, bold=True)
        return Text(f" {self.text} ", style, no_wrap=True)

    def get_content_width(self, container: Size, viewport: Size) -> int:
        return len(self.text) + 2

    def render(self) -> Text:
        return self.render_text()
