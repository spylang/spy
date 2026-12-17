from dataclasses import dataclass
from typing import Optional

from rich.style import Style


def _luminance(color: str) -> float:
    """
    Relative luminance of a "#rrggbb" color, as defined by WCAG.
    """
    channels = []
    for i in (1, 3, 5):
        v = int(color[i : i + 2], 16) / 255
        channels.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
    r, g, b = channels
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """
    Contrast ratio between two "#rrggbb" colors: 1 is the same color, 21 is black
    on white.
    """
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@dataclass(frozen=True)
class Palette:
    """
    Colors of the panes. All the colors are "#rrggbb" strings.

    `keyword`, `type`, ... are the colors of the token classes which are produced by
    `spy.highlight`, see `Palette.token_color`.
    """

    name: str
    bg: str
    fg: str
    keyword: str
    type: str
    number: str
    string: str
    comment: str
    active_focused: str
    active_unfocused: str
    linked: str
    # the active node (a statement or an expression) inside the active line
    active_node: str
    # the inline label with the name of the active node: its color is not the one of
    # a highlight, so that it is clear that it is not part of the code
    tag_bg: str
    tag_fg: str
    bg_title: str
    fg_title: str
    # the title of the focused pane
    bg_title_focused: str
    fg_title_focused: str
    mark: str
    # the colors of the error messages
    error: str
    note: str
    frame: str

    def token_color(self, ansi_number: int, bold: bool) -> Optional[str]:
        """
        Map a color emitted by `spy.highlight` (a standard ANSI color) to the color
        of this palette. Return None for colors which we don't know.
        """
        return {
            (4, True): self.keyword,
            (5, True): self.type,
            (3, True): self.number,
            (2, True): self.string,
            (6, False): self.comment,
        }.get((ansi_number, bold))

    def error_color(self, ansi_number: int, bold: bool) -> Optional[str]:
        """
        Like `token_color`, for the colors of the error messages of the compiler.
        """
        return {
            (1, True): self.error,
            (2, True): self.note,
            (5, False): self.frame,
        }.get((ansi_number, bold))

    def base_style(self) -> Style:
        return Style(color=self.fg, bgcolor=self.bg)


DARK = Palette(
    name="github dark",
    bg="#0d1117",
    fg="#c9d1d9",
    keyword="#ff7b72",
    type="#ffa657",
    number="#79c0ff",
    string="#a5d6ff",
    comment="#8b949e",
    active_focused="#34517f",
    active_unfocused="#1f4068",
    linked="#1c2d4a",
    active_node="#4a6ea9",
    tag_bg="#8957e5",
    tag_fg="#ffffff",
    bg_title="#161b22",
    fg_title="#8b949e",
    bg_title_focused="#1f6feb",
    fg_title_focused="#ffffff",
    mark="#d29922",
    error="#ff7b72",
    note="#7ee787",
    frame="#d2a8ff",
)

LIGHT = Palette(
    name="github light",
    bg="#ffffff",
    fg="#24292f",
    keyword="#cf222e",
    type="#953800",
    number="#0550ae",
    string="#0a3069",
    comment="#6e7781",
    active_focused="#9cbfe8",
    active_unfocused="#b6d4fe",
    linked="#dbe9fb",
    active_node="#6a9bd6",
    tag_bg="#8250df",
    tag_fg="#ffffff",
    bg_title="#f6f8fa",
    fg_title="#57606a",
    bg_title_focused="#0969da",
    fg_title_focused="#ffffff",
    mark="#9a6700",
    error="#cf222e",
    note="#1a7f37",
    frame="#8250df",
)
