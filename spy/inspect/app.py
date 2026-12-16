from typing import Optional

import py.path
from rich.console import Console
from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.geometry import Region, Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Static

from spy.backend.spy import resolve_pretty_rules
from spy.highlight import highlight_src
from spy.inspect.dialogs import HelpScreen, RuleChecklist
from spy.inspect.palette import DARK, LIGHT, Palette
from spy.inspect.rules import (
    collapse,
    expand,
    level_name,
    n_levels,
    rules_of_level,
    step_until_change,
)
from spy.inspect.session import Session

HSCROLL_STEP = 8

# the gutter is a column on the left of each pane, which does not scroll horizontally
GUTTER = 2
MARK = "●"

# used only to turn a rich Text into segments: nothing is printed
_CONSOLE = Console(file=None, force_terminal=True, color_system="standard")


def recolor(strip: Strip, palette: Palette, *, errors: bool = False) -> Strip:
    """
    Replace the terminal colors of `strip` with the ones of `palette`. The background
    is left alone: it is applied later, line by line.

    `errors` tells that the colors are the ones of the error messages and not of the
    syntax highlighter.
    """
    map_color = palette.error_color if errors else palette.token_color
    segments = []
    for seg in strip:
        color = None
        if seg.style and seg.style.color and seg.style.color.number is not None:
            color = map_color(seg.style.color.number, bool(seg.style.bold))
        style = Style(color=color) if color else None
        segments.append(Segment(seg.text, style))
    return Strip(segments)


def ansi_to_strip(line: str) -> Strip:
    text = Text.from_ansi(line, no_wrap=True)
    return Strip(text.render(_CONSOLE)).simplify()


def highlight_lines(lines: list[str]) -> list[str]:
    # reuse the highlighter of `spy colorize` & co. instead of duplicating its rules.
    # It needs the whole text, because a token (e.g. a string) can span many lines
    return highlight_src("spy", "\n".join(lines)).split("\n")


class PaneTitle(Static):
    """
    The line above a pane, which tells which file and which stage it shows.
    """

    def __init__(self, text: str, *, id: str) -> None:
        super().__init__(text, id=id)
        self.text = text
        self.palette = DARK
        self.focused = False

    def set_palette(self, palette: Palette) -> None:
        self.palette = palette
        self.restyle()

    def set_focused(self, focused: bool) -> None:
        self.focused = focused
        self.restyle()

    def restyle(self) -> None:
        # the title of the focused pane stands out, because the highlight of the
        # active line is too weak to tell which pane has the focus
        p = self.palette
        if self.focused:
            self.styles.background = p.bg_title_focused
            self.styles.color = p.fg_title_focused
            self.styles.text_style = "bold"
        else:
            self.styles.background = p.bg_title
            self.styles.color = p.fg_title
            self.styles.text_style = "none"


class StatusBar(Static):
    """
    The line at the bottom of the window.
    """

    def __init__(self) -> None:
        super().__init__("", id="status")
        self.text = ""

    def set_text(self, text: str) -> None:
        self.text = text
        self.update(Content(text))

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

    def __init__(
        self,
        lines: list[str],
        *,
        id: str,
        highlight: bool = True,
        ansi: Optional[list[str]] = None,
    ) -> None:
        super().__init__(id=id)
        self.lines = lines
        # False for text which is not SPy code, e.g. an error message
        self.highlight = highlight
        # the lines with the colors of an error message, which is not SPy code
        self.ansi = ansi
        self._strips: dict[int, Strip] = {}
        self.palette = DARK
        self.active = 0
        # False if the active line has no correspondence in the other pane: in that
        # case it is not highlighted, unless the pane is focused
        self.show_active = True
        self.linked: set[int] = set()
        # lines which are marked in the gutter
        self.marks: set[int] = set()
        self.set_lines(lines)

    # state

    def set_lines(self, lines: list[str]) -> None:
        self.lines = lines
        self._strips.clear()
        self._highlighted: Optional[list[str]] = None
        width = max((len(line) for line in lines), default=0)
        self.virtual_size = Size(width + GUTTER, len(lines))
        self.active = max(0, min(self.active, len(lines) - 1))
        self.refresh()

    def set_marks(self, marks: set[int]) -> None:
        self.marks = marks
        self.refresh()

    def scroll_to_active(self) -> None:
        self.scroll_to_region(
            Region(self.scroll_offset.x, self.active, 1, 1), animate=False
        )

    def set_active(self, idx: int) -> bool:
        """
        Move the active line. Return True if it changed.
        """
        idx = max(0, min(idx, len(self.lines) - 1))
        if idx == self.active:
            return False
        self.active = idx
        self.scroll_to_active()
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
            if self.ansi is not None:
                strip = recolor(
                    ansi_to_strip(self.ansi[idx]), self.palette, errors=True
                )
            elif self.highlight:
                if self._highlighted is None:
                    self._highlighted = highlight_lines(self.lines)
                strip = ansi_to_strip(self._highlighted[idx])
                strip = recolor(strip, self.palette)
            else:
                strip = Strip([Segment(self.lines[idx])])
            self._strips[idx] = strip
        return strip

    def render_line(self, y: int) -> Strip:
        scroll_x, scroll_y = self.scroll_offset
        idx = y + scroll_y
        width = self.size.width
        if idx >= len(self.lines):
            return Strip.blank(width, self.line_style(None))
        style = self.line_style(idx)
        mark = MARK if idx in self.marks else " "
        gutter = Segment(f"{mark:<{GUTTER}}", style + Style(color=self.palette.mark))
        avail = max(0, width - GUTTER)
        text = self.highlighted(idx).crop(scroll_x, scroll_x + avail)
        text = text.extend_cell_length(avail, style).apply_style(style)
        return Strip.join([Strip([gutter]), text])


class InspectApp(App[None]):
    CSS = """
    CodePane { height: 1fr; }
    PaneTitle { height: 1; padding: 0 1; }
    StatusBar { height: 1; padding: 0 1; dock: bottom; }
    .box { width: 1fr; height: 100%; }
    #source-box { border-right: solid $primary; }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("m", "toggle_maximize", "Maximize"),
        Binding("t", "toggle_theme", "Theme"),
        Binding("question_mark", "help", "Help"),
        Binding("right,e", "line_level(-1)", "Expand line", show=False),
        Binding("left,c", "line_level(1)", "Collapse line", show=False),
        Binding("shift+right,E", "global_level(-1)", "Expand all", show=False),
        Binding("shift+left,C", "global_level(1)", "Collapse all", show=False),
        *[Binding(str(n), f"set_level({n})", show=False) for n in range(n_levels())],
        Binding("p", "edit_rules('line')", "Line rules", show=False),
        Binding("P", "edit_rules('global')", "Global rules", show=False),
        Binding("r", "reset_line", "Reset line", show=False),
        Binding("R", "reset_all", "Reset all", show=False),
    ]

    def __init__(
        self, session: Session, rules: Optional[frozenset[str]] = None
    ) -> None:
        super().__init__()
        self.session = session
        self.global_rules = rules if rules is not None else resolve_pretty_rules()
        # source line -> rules which replace the global ones for that line
        self.overrides: dict[int, frozenset[str]] = {}
        self.rendered = session.render(self.global_rules)
        self.palette = DARK
        failure = session.failure
        self.failed = failure is not None
        # the name of what the right pane shows
        self.stage = failure.kind if failure is not None else "redshift"

    def compose(self) -> ComposeResult:
        name = py.path.local(self.session.filename).basename
        with Horizontal():
            with Vertical(id="source-box", classes="box"):
                yield PaneTitle(f"{name} · source", id="source-title")
                yield CodePane(self.session.source_lines, id="source")
            with Vertical(id="redshift-box", classes="box"):
                yield PaneTitle(f"{name} · {self.stage}", id="redshift-title")
                yield CodePane(
                    self.rendered.lines,
                    id="redshift",
                    highlight=not self.failed,
                    ansi=self.rendered.ansi,
                )
        yield StatusBar()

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
        self.update_titles()
        self.query_one(StatusBar).set_palette(self.palette)

    def update_titles(self) -> None:
        for name in ("source", "redshift"):
            pane = self.query_one(f"#{name}", CodePane)
            self.query_one(f"#{name}-title", PaneTitle).set_focused(
                self.focused is pane
            )

    def on_descendant_focus(self) -> None:
        self.update_titles()

    def on_mount(self) -> None:
        self.apply_palette()
        failure = self.session.failure
        if failure is not None and failure.src_line is not None:
            self.source_pane.set_active(failure.src_line - 1)
        self.sync_panes(self.source_pane)

    def on_code_pane_active_changed(self, event: CodePane.ActiveChanged) -> None:
        self.sync_panes(event.pane)

    def sync_panes(self, origin: CodePane, rs_offset: int = 0) -> None:
        """
        Make the other pane follow the active line of `origin`.

        If the redshift pane follows, it goes to the line number `rs_offset` among the
        ones which come from the active source line, when possible.
        """
        src, rs = self.source_pane, self.redshift_pane
        if origin is src:
            targets = self.rendered.lines_of_src(src.active + 1)
            src.set_linked(set())
            rs.set_linked(set(targets), show_active=bool(targets))
            if targets:
                rs.set_active(targets[min(rs_offset, len(targets) - 1)])
        else:
            n = self.rendered.src_lines[rs.active]
            targets = self.rendered.lines_of_src(n) if n is not None else []
            rs.set_linked(set(targets))
            src.set_linked(set(), show_active=n is not None)
            if n is not None:
                src.set_active(n - 1)
        self.update_status()

    # pretty rules

    def current_src_line(self) -> Optional[int]:
        """
        The 1-based number of the active source line, which is the line affected by the
        commands on "the active line". It is None if the active line of the redshift
        pane does not come from the source.
        """
        rs = self.redshift_pane
        if self.focused is rs:
            return self.rendered.src_lines[rs.active]
        return self.source_pane.active + 1

    def rules_of_line(self, n: int) -> frozenset[str]:
        return self.overrides.get(n, self.global_rules)

    def update_status(self) -> None:
        if self.failed:
            self.query_one(StatusBar).set_text(f"{self.stage} │ ? help")
            return
        n = self.current_src_line()
        line = "-"
        if n is not None and self.rendered.lines_of_src(n):
            line = level_name(self.rules_of_line(n))
            if n in self.overrides:
                line += " (override)"
        where = f"line {n}" if n is not None else "line"
        text = f"global: {level_name(self.global_rules)} │ {where}: {line} │ ? help"
        self.query_one(StatusBar).set_text(text)

    def apply_rules(self) -> None:
        """
        Draw again the redshift pane after a change of the rules, without compiling.
        The active source line does not change.
        """
        src, rs = self.source_pane, self.redshift_pane
        n = self.current_src_line()
        old = self.rendered.lines_of_src(n) if n is not None else []
        offset = rs.active - old[0] if rs.active in old else 0
        self.rendered = self.session.render(self.global_rules, self.overrides)
        rs.set_lines(self.rendered.lines)
        src.set_marks({n - 1 for n in self.overrides})
        rs.set_marks(
            {i for i, n in enumerate(self.rendered.src_lines) if n in self.overrides}
        )
        self.sync_panes(src if n is not None else rs, offset)
        rs.scroll_to_active()

    def set_line_rules(self, n: int, rules: frozenset[str]) -> None:
        if rules == self.global_rules:
            self.overrides.pop(n, None)
        else:
            self.overrides[n] = rules
        self.apply_rules()

    def line_to_change(self) -> Optional[int]:
        n = self.current_src_line()
        if n is None or not self.rendered.lines_of_src(n):
            self.notify("This line has no redshifted code", severity="warning")
            return None
        return n

    def action_line_level(self, direction: int) -> None:
        n = self.line_to_change()
        if n is None:
            return
        step = expand if direction < 0 else collapse

        def view(rules: frozenset[str]) -> object:
            out = self.session.render(self.global_rules, {**self.overrides, n: rules})
            return [l for l, k in zip(out.lines, out.src_lines) if k == n]

        new = step_until_change(step, self.rules_of_line(n), view)
        if new is None:
            self.notify("No further change for this line")
        else:
            self.set_line_rules(n, new)

    def action_global_level(self, direction: int) -> None:
        step = expand if direction < 0 else collapse

        def view(rules: frozenset[str]) -> object:
            return self.session.render(rules, self.overrides).lines

        new = step_until_change(step, self.global_rules, view)
        if new is not None:
            self.global_rules = new
            self.apply_rules()

    def action_set_level(self, n: int) -> None:
        self.global_rules = rules_of_level(n)
        self.apply_rules()

    def action_reset_line(self) -> None:
        n = self.current_src_line()
        if n is not None and self.overrides.pop(n, None) is not None:
            self.apply_rules()

    def action_reset_all(self) -> None:
        if self.overrides:
            self.overrides.clear()
            self.apply_rules()

    def action_edit_rules(self, scope: str) -> None:
        if scope == "line":
            n = self.line_to_change()
            if n is None:
                return
            title = f"Pretty rules of line {n}"
            rules = self.rules_of_line(n)
        else:
            n = None
            title = "Pretty rules of the whole module"
            rules = self.global_rules

        def done(result: Optional[frozenset[str]]) -> None:
            if result is None:
                return
            if n is not None:
                self.set_line_rules(n, result)
            else:
                self.global_rules = result
                self.apply_rules()

        self.push_screen(RuleChecklist(title, rules), done)

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    RULE_ACTIONS = {
        "line_level",
        "global_level",
        "set_level",
        "edit_rules",
        "reset_line",
        "reset_all",
    }

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool:
        # there is nothing to render if the compilation failed
        if self.failed and action in self.RULE_ACTIONS:
            return False
        return True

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
