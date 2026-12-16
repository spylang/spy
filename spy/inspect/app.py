from typing import Optional

import py.path
from rich.console import Console
from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.geometry import Region, Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Static

from spy.highlight import highlight_src
from spy.inspect.palette import DARK, LIGHT, Palette
from spy.inspect.session import Session

HSCROLL_STEP = 8

# used only to turn a rich Text into segments: nothing is printed
_CONSOLE = Console(file=None, force_terminal=True, color_system="standard")


def recolor(strip: Strip, palette: Palette) -> Strip:
    """
    Replace the terminal colors of `strip` with the ones of `palette`. The background
    is left alone: it is applied later, line by line.
    """
    segments = []
    for seg in strip:
        color = None
        if seg.style and seg.style.color and seg.style.color.number is not None:
            color = palette.token_color(seg.style.color.number, bool(seg.style.bold))
        style = Style(color=color) if color else None
        segments.append(Segment(seg.text, style))
    return Strip(segments)


def highlight_line(line: str) -> Strip:
    # reuse the highlighter of `spy colorize` & co. instead of duplicating its rules
    text = Text.from_ansi(highlight_src("spy", line), no_wrap=True)
    return Strip(text.render(_CONSOLE)).simplify()


class PaneTitle(Static):
    """
    The line above a pane, which tells which file and which stage it shows.
    """

    def __init__(self, text: str, *, id: str) -> None:
        super().__init__(text, id=id)
        self.text = text

    def set_palette(self, palette: Palette) -> None:
        self.styles.background = palette.bg_title
        self.styles.color = palette.fg_title


class CodePane(ScrollView, can_focus=True, inherit_bindings=False):
    """
    A read-only view of some lines of text, with an active line which can be moved
    by the user.

    `linked` contains the lines which correspond to the active line of the other pane.
    """

    BINDINGS = [
        Binding("up,k", "move(-1)", "Up", show=False),
        Binding("down,j", "move(1)", "Down", show=False),
        Binding("pageup", "page(-1)", "Page up", show=False),
        Binding("pagedown", "page(1)", "Page down", show=False),
        Binding("home", "goto('start')", "First line", show=False),
        Binding("end", "goto('end')", "Last line", show=False),
        Binding("ctrl+left,comma", "hscroll(-1)", "Scroll left", show=False),
        Binding("ctrl+right,full_stop", "hscroll(1)", "Scroll right", show=False),
    ]

    class ActiveChanged(Message):
        """
        Posted when the user moves the active line.
        """

        def __init__(self, pane: "CodePane") -> None:
            super().__init__()
            self.pane = pane

    def __init__(self, lines: list[str], *, id: str) -> None:
        super().__init__(id=id)
        self.lines = lines
        self._strips: dict[int, Strip] = {}
        self.palette = DARK
        self.active = 0
        # False if the active line has no correspondence in the other pane: in that
        # case it is not highlighted, unless the pane is focused
        self.show_active = True
        self.linked: set[int] = set()
        width = max((len(line) for line in lines), default=0)
        self.virtual_size = Size(width, len(lines))

    # state

    def set_active(self, idx: int) -> bool:
        """
        Move the active line. Return True if it changed.
        """
        idx = max(0, min(idx, len(self.lines) - 1))
        if idx == self.active:
            return False
        self.active = idx
        self.scroll_to_region(Region(self.scroll_offset.x, idx, 1, 1), animate=False)
        self.refresh()
        return True

    def set_linked(self, linked: set[int], *, show_active: bool = True) -> None:
        self.linked = linked
        self.show_active = show_active
        self.refresh()

    def set_palette(self, palette: Palette) -> None:
        self.palette = palette
        self._strips.clear()
        self.refresh()

    # actions

    def _move_to(self, idx: int) -> None:
        if self.set_active(idx):
            self.post_message(self.ActiveChanged(self))

    def action_move(self, delta: int) -> None:
        self._move_to(self.active + delta)

    def action_page(self, direction: int) -> None:
        self._move_to(self.active + direction * max(1, self.size.height - 1))

    def action_goto(self, where: str) -> None:
        self._move_to(0 if where == "start" else len(self.lines) - 1)

    def action_hscroll(self, direction: int) -> None:
        self.scroll_to(
            x=max(0, self.scroll_offset.x + direction * HSCROLL_STEP),
            animate=False,
        )

    # rendering

    def on_focus(self) -> None:
        self.refresh()

    def on_blur(self) -> None:
        self.refresh()

    def line_style(self, idx: Optional[int]) -> Style:
        p = self.palette
        base = p.base_style()
        if idx == self.active:
            if self.has_focus:
                return base + Style(bgcolor=p.active_focused)
            if self.show_active:
                return base + Style(bgcolor=p.active_unfocused)
        elif idx in self.linked:
            return base + Style(bgcolor=p.linked)
        return base

    def highlighted(self, idx: int) -> Strip:
        strip = self._strips.get(idx)
        if strip is None:
            strip = highlight_line(self.lines[idx])
            strip = self._strips[idx] = recolor(strip, self.palette)
        return strip

    def render_line(self, y: int) -> Strip:
        scroll_x, scroll_y = self.scroll_offset
        idx = y + scroll_y
        width = self.size.width
        if idx >= len(self.lines):
            return Strip.blank(width, self.line_style(None))
        style = self.line_style(idx)
        strip = self.highlighted(idx).crop(scroll_x, scroll_x + width)
        return strip.extend_cell_length(width, style).apply_style(style)


class InspectApp(App[None]):
    CSS = """
    CodePane { height: 1fr; }
    PaneTitle { height: 1; padding: 0 1; }
    .box { width: 1fr; height: 100%; }
    #source-box { border-right: solid $primary; }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("m", "toggle_maximize", "Maximize"),
        Binding("t", "toggle_theme", "Theme"),
    ]

    def __init__(
        self, session: Session, rules: Optional[frozenset[str]] = None
    ) -> None:
        super().__init__()
        self.session = session
        self.rendered = session.render(rules)
        self.palette = DARK

    def compose(self) -> ComposeResult:
        name = py.path.local(self.session.filename).basename
        with Horizontal():
            with Vertical(id="source-box", classes="box"):
                yield PaneTitle(f"{name} · source", id="source-title")
                yield CodePane(self.session.source_lines, id="source")
            with Vertical(id="redshift-box", classes="box"):
                yield PaneTitle(f"{name} · redshift", id="redshift-title")
                yield CodePane(self.rendered.lines, id="redshift")

    @property
    def source_pane(self) -> CodePane:
        return self.query_one("#source", CodePane)

    @property
    def redshift_pane(self) -> CodePane:
        return self.query_one("#redshift", CodePane)

    def titles(self) -> list[PaneTitle]:
        return list(self.query(PaneTitle))

    def apply_palette(self) -> None:
        self.source_pane.set_palette(self.palette)
        self.redshift_pane.set_palette(self.palette)
        for title in self.titles():
            title.set_palette(self.palette)

    def on_mount(self) -> None:
        self.apply_palette()
        self.sync_panes(self.source_pane)

    def on_code_pane_active_changed(self, event: CodePane.ActiveChanged) -> None:
        self.sync_panes(event.pane)

    def sync_panes(self, origin: CodePane) -> None:
        """
        Make the other pane follow the active line of `origin`.
        """
        src, rs = self.source_pane, self.redshift_pane
        if origin is src:
            targets = self.rendered.lines_of_src(src.active + 1)
            src.set_linked(set())
            rs.set_linked(set(targets), show_active=bool(targets))
            if targets:
                rs.set_active(targets[0])
        else:
            n = self.rendered.src_lines[rs.active]
            targets = self.rendered.lines_of_src(n) if n is not None else []
            rs.set_linked(set(targets))
            src.set_linked(set(), show_active=n is not None)
            if n is not None:
                src.set_active(n - 1)

    def action_toggle_theme(self) -> None:
        self.palette = LIGHT if self.palette is DARK else DARK
        self.apply_palette()

    def action_toggle_maximize(self) -> None:
        focused = self.focused
        maximized = not (self.source_pane.display and self.redshift_pane.display)
        if not maximized and not isinstance(focused, CodePane):
            return
        for name in ("source", "redshift"):
            pane = self.query_one(f"#{name}", CodePane)
            show = maximized or pane is focused
            # the box must be hidden too, else it keeps its share of the width
            for widget in (
                pane,
                self.query_one(f"#{name}-title"),
                self.query_one(f"#{name}-box"),
            ):
                widget.display = show
