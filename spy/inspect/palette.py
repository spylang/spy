from dataclasses import dataclass
from typing import Optional

from rich.style import Style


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
    bg_title: str
    fg_title: str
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
    active_focused="#1f4068",
    active_unfocused="#1a2433",
    linked="#131a24",
    bg_title="#161b22",
    fg_title="#8b949e",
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
    active_focused="#b6d4fe",
    active_unfocused="#dbe9fb",
    linked="#eef4fb",
    bg_title="#f6f8fa",
    fg_title="#57606a",
    mark="#9a6700",
    error="#cf222e",
    note="#1a7f37",
    frame="#8250df",
)
