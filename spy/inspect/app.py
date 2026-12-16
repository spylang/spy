from typing import Optional

from rich.segment import Segment
from rich.style import Style
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.geometry import Region, Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip

from spy.inspect.session import Session

# background colors of the lines
ACTIVE_FOCUSED = Style(bgcolor="#3d4a7a")
ACTIVE_UNFOCUSED = Style(bgcolor="#2c3350")
LINKED = Style(bgcolor="#232a40")

HSCROLL_STEP = 8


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

    def line_style(self, idx: int) -> Style:
        if idx == self.active:
            if self.has_focus:
                return ACTIVE_FOCUSED
            return ACTIVE_UNFOCUSED if self.show_active else Style()
        if idx in self.linked:
            return LINKED
        return Style()

    def render_line(self, y: int) -> Strip:
        scroll_x, scroll_y = self.scroll_offset
        idx = y + scroll_y
        width = self.size.width
        if idx >= len(self.lines):
            return Strip.blank(width)
        style = self.line_style(idx)
        strip = Strip([Segment(self.lines[idx])]).crop(scroll_x, scroll_x + width)
        return strip.extend_cell_length(width, style).apply_style(style)


class InspectApp(App[None]):
    CSS = """
    CodePane { width: 1fr; height: 100%; }
    #source { border-right: solid $primary; }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("m", "toggle_maximize", "Maximize"),
    ]

    def __init__(
        self, session: Session, rules: Optional[frozenset[str]] = None
    ) -> None:
        super().__init__()
        self.session = session
        self.rendered = session.render(rules)

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield CodePane(self.session.source_lines, id="source")
            yield CodePane(self.rendered.lines, id="redshift")

    @property
    def source_pane(self) -> CodePane:
        return self.query_one("#source", CodePane)

    @property
    def redshift_pane(self) -> CodePane:
        return self.query_one("#redshift", CodePane)

    def on_mount(self) -> None:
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

    def action_toggle_maximize(self) -> None:
        panes = [self.source_pane, self.redshift_pane]
        focused = self.focused
        if not any(p.display is False for p in panes):
            if isinstance(focused, CodePane):
                for p in panes:
                    p.display = p is focused
        else:
            for p in panes:
                p.display = True
