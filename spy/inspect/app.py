from typing import Optional

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.reactive import reactive
from textual.widget import Widget
from textual.widgets import Footer, Static

from spy.backend.spy import resolve_pretty_rules
from spy.inspect.model import FG_DEFAULT, InspectModel, Rendered, View
from spy.inspect.pretty_screen import PrettyScreen, current_level

ACTIVE_BG = "#2f3549"


class CodePane(Widget):
    """
    <ai>A pane which shows a list of lines, with one "active" line. It does its own
    scrolling: `top` is the index of the first visible line.</ai>
    """

    DEFAULT_CSS = """
    CodePane {
        width: 1fr;
        height: 1fr;
        text-wrap: nowrap;
        text-overflow: clip;
    }
    """

    lines: reactive[list[Text]] = reactive(list, always_update=True)
    active: reactive[Optional[int]] = reactive(None)
    top: reactive[int] = reactive(0)
    hscroll: reactive[int] = reactive(0)

    def __init__(self, title: str, **kwargs) -> None:  # type: ignore
        super().__init__(**kwargs)
        self.border_title = title
        self.styles.border = ("round", "#7a83a8")
        self.styles.border_title_color = "#e6e9f5"
        self.styles.border_title_style = "bold"
        self.styles.border_subtitle_color = "#e0af68"
        self.styles.background = "#1a1b26"

    def set_title(self, title: str) -> None:
        self.border_title = title

    def gutter_width(self) -> int:
        return len(str(max(len(self.lines), 1))) + 1

    def max_hscroll(self) -> int:
        """
        <ai>How far the active line can scroll to the left. It is 0 if the active
        line fits in the pane: only the active line counts, because it is the one
        the user is looking at.</ai>
        """
        if self.active is None or not (0 <= self.active < len(self.lines)):
            return 0
        avail = self.size.width - self.gutter_width()
        return max(0, self.lines[self.active].cell_len - avail)

    def effective_hscroll(self) -> int:
        return min(self.hscroll, self.max_hscroll())

    def render(self) -> Text:
        height = self.size.height
        width = self.size.width
        gutter = len(str(max(len(self.lines), 1)))
        out = Text(no_wrap=True, overflow="crop")
        hoff = self.effective_hscroll()
        for i in range(self.top, self.top + height):
            if i < 0 or i >= len(self.lines):
                # <ai>Rows outside the text stay blank: `top` can be negative, so
                # that the left pane can keep its active line on the same screen
                # row as the right pane.</ai>
                out.append("\n")
                continue
            line = Text(no_wrap=True, overflow="crop", style=FG_DEFAULT)
            is_active = i == self.active
            line.append(
                f"{i + 1:>{gutter}} ", style="#e0af68" if is_active else "#8089b3"
            )
            text = self.lines[i]
            if hoff:
                text = text[hoff:]
            line.append_text(text)
            if is_active:
                line.pad_right(max(0, width - line.cell_len))
                # <ai>stylize_before: the colorize backgrounds must win over the
                # active line background.</ai>
                line.stylize_before(f"on {ACTIVE_BG}", 0, len(line))
            out.append_text(line)
            out.append("\n")
        return out

    def center_on(self, idx: int) -> None:
        self.top = max(0, idx - self.size.height // 2)

    def scroll_into_view(self, idx: int) -> None:
        # <ai>Keep a margin of a few lines, like an editor does.</ai>
        h = self.size.height
        margin = min(3, h // 4)
        if idx < self.top + margin:
            self.top = max(0, idx - margin)
        elif idx >= self.top + h - margin:
            self.top = max(0, idx - h + margin + 1)


class InspectApp(App):
    CSS = """
    #status { height: 1; background: #292e42; color: #c0caf5; }
    """

    BINDINGS = [
        Binding("f1", "help", "Help"),
        Binding("f2", "toggle_colorize", "Colorize"),
        Binding("f3", "view('redshift')", "Redshift"),
        Binding("f4", "view('astcompile')", "Astcompile"),
        Binding("f5", "pretty", "Pretty"),
        Binding("f10,q", "quit", "Quit"),
        Binding("up", "move(-1)", show=False),
        Binding("down", "move(1)", show=False),
        Binding("pageup", "move(-20)", show=False),
        Binding("pagedown", "move(20)", show=False),
        Binding("left", "hscroll(-1)", show=False),
        Binding("right", "hscroll(1)", show=False),
        Binding("home", "move(-100000)", show=False),
        Binding("end", "move(100000)", show=False),
    ]

    def __init__(self, model: InspectModel, pretty: list[str]) -> None:
        super().__init__()
        self.model = model
        # <ai>The set of active pretty rules. Changing it only reformats the output
        # (see InspectModel.render), it never recompiles.</ai>
        self.rules = resolve_pretty_rules(pretty)
        self.colorize = True
        self.view: View = "redshift"
        self.rendered: Rendered = model.render(self.view, self.pretty_items())
        self.cursor = 0

    def pretty_items(self) -> list[str]:
        return ["none", *sorted(self.rules)]

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield CodePane("source", id="left")
            yield CodePane("", id="right")
        yield Static("", id="status")
        yield Footer()

    @property
    def left(self) -> CodePane:
        return self.query_one("#left", CodePane)

    @property
    def right(self) -> CodePane:
        return self.query_one("#right", CodePane)

    def on_mount(self) -> None:
        self.refresh_all()

    def on_resize(self) -> None:
        self.sync_left()

    def refresh_all(self) -> None:
        self.rendered = self.model.render(self.view, self.pretty_items())
        self.cursor = min(self.cursor, max(0, len(self.rendered.lines) - 1))
        self.left.border_title = f"{self.model.filename} (colorize: "
        self.left.border_title += "on)" if self.colorize else "off)"
        self.left.lines = self.model.source(self.colorize)
        self.right.border_title = self.view
        self.right.lines = self.rendered.lines
        self.right.active = self.cursor
        self.right.scroll_into_view(self.cursor)
        self.sync_left()

    def sync_left(self) -> None:
        lineno = self.rendered.src_line_at(self.cursor)
        if lineno is None:
            self.left.active = None
        else:
            self.left.active = lineno - 1
            # <ai>Put the active line on the same screen row as in the right pane.</ai>
            row = self.cursor - self.right.top
            self.left.top = lineno - 1 - row
        self.update_hscroll()
        status = (
            f"{self.model.modname}  line {self.cursor + 1}/{len(self.rendered.lines)}"
        )
        status += f"  src:{lineno}" if lineno else ""
        status += f"  pretty:{current_level(self.rules)}"
        self.query_one("#status", Static).update(status)

    def update_hscroll(self) -> None:
        # <ai>Forget the offset if the active line fits: a later long line must start
        # from column 0. The subtitle shows if there is more text on the sides.</ai>
        for pane in (self.left, self.right):
            pane.hscroll = pane.effective_hscroll()
            m = pane.max_hscroll()
            if m == 0:
                pane.border_subtitle = ""
            else:
                pane.border_subtitle = ("< " if pane.hscroll > 0 else "") + (
                    ">" if pane.hscroll < m else ""
                )

    def action_hscroll(self, delta: int) -> None:
        # <ai>DWIM: scroll only the panes whose active line does not fit. If both
        # are too long, they scroll together.</ai>
        for pane in (self.left, self.right):
            m = pane.max_hscroll()
            if m > 0:
                pane.hscroll = max(0, min(m, pane.effective_hscroll() + delta))
        self.update_hscroll()

    def action_move(self, delta: int) -> None:
        n = len(self.rendered.lines)
        self.cursor = max(0, min(n - 1, self.cursor + delta))
        self.right.active = self.cursor
        self.right.scroll_into_view(self.cursor)
        self.sync_left()

    def action_toggle_colorize(self) -> None:
        self.colorize = not self.colorize
        self.refresh_all()

    def action_view(self, view: str) -> None:
        if view == self.view:
            return
        # <ai>Stay on the same source line when switching pass.</ai>
        lineno = self.rendered.src_line_at(self.cursor)
        self.view = view  # type: ignore
        new = self.model.render(self.view, self.pretty_items())
        self.cursor = new.first_idx_for_src_line(lineno) if lineno else 0
        self.refresh_all()
        self.right.center_on(self.cursor)
        self.sync_left()

    def set_rules(self, rules: frozenset[str]) -> None:
        # <ai>Stay on the same source line, as the number of output lines can change.</ai>
        lineno = self.rendered.src_line_at(self.cursor)
        offset = self.cursor - self.right.top
        self.rules = rules
        new = self.model.render(self.view, self.pretty_items())
        self.cursor = new.first_idx_for_src_line(lineno) if lineno else 0
        self.refresh_all()
        self.right.top = max(0, self.cursor - offset)
        self.right.scroll_into_view(self.cursor)
        self.sync_left()

    def action_pretty(self) -> None:
        self.push_screen(PrettyScreen(self.rules, self.set_rules))

    def action_help(self) -> None:
        self.notify(
            "F2 colorize  F3 redshift  F4 astcompile  F5 pretty rules  F10/q quit\n"
            "Up/Down/PgUp/PgDn/Home/End move the active line\n"
            "Left/Right scroll horizontally the panes whose line is too long",
            title="Help",
            timeout=8,
        )
