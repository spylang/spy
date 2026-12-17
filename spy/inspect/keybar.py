"""
The bar at the bottom of the window, with the most common keys (like `htop`).
"""

from rich.style import Style
from rich.text import Text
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
