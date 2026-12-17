from typing import Any, Optional, Union

import py.path
from rich.console import Console
from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.geometry import Region, Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Static

from spy import ast
from spy.backend.spy import resolve_pretty_rules
from spy.highlight import highlight_src
from spy.inspect.colors import COLORIZE_BG, COLORIZE_FG, Run, color_runs
from spy.inspect.dialogs import HelpScreen, RuleChecklist
from spy.inspect.keybar import KeyBar, KeyPress
from spy.inspect.nodes import (
    AnyNode,
    NodeTree,
    OutNode,
    OutputTree,
    Span,
    format_names,
)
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
    The line at the top of the window, above the titles of the panes.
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
        Binding("tab", "walk(1)", "Next node", show=False),
        Binding("shift+tab", "walk(-1)", "Previous node", show=False),
        Binding("ctrl+left,comma", "hscroll(-1)", "Scroll left", show=False),
        Binding("ctrl+right,full_stop", "hscroll(1)", "Scroll right", show=False),
    ]

    class ActiveChanged(Message):
        """
        Posted when the user moves the active line.
        """

        def __init__(self, pane: "CodePane", line_changed: bool = True) -> None:
            super().__init__()
            self.pane = pane
            # False if only the active node changed, inside the same line
            self.line_changed = line_changed

    def __init__(
        self,
        lines: list[str],
        *,
        id: str,
        highlight: bool = True,
        ansi: Optional[list[str]] = None,
        nav: Union[NodeTree, OutputTree, None] = None,
        color_spans: Optional[dict[int, list[tuple[str, str]]]] = None,
    ) -> None:
        super().__init__(id=id)
        # the blue / red colors of `spy colorize` (line -> spans), if we have them: they
        # are shown unless the user hides them
        self.color_spans = color_spans
        self.show_colors = color_spans is not None
        self._color_runs: dict[int, list[Run]] = {}
        # if present, the user can move between the nodes (statements and expressions)
        # of the text. The active line is the line where the active node starts
        # NodeTree for the source, OutputTree for the redshifted code: they have the
        # same interface but the types of their nodes are different
        self.nav: Any = nav
        self.node: Optional[AnyNode] = None
        self.node_span: Optional[Span] = None
        # the nodes of this pane which correspond to the active node of the other pane
        self.node_links: list[Span] = []
        # the first of them: the one which becomes active if we move here
        self.link_node: Optional[AnyNode] = None
        # show the name of the active node after the end of its line
        self.show_tags = True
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
        self.node = None
        self.node_span = None
        self.node_links = []
        self.link_node = None
        self._strips.clear()
        self._color_runs.clear()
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
        self.clear_node()
        self.scroll_to_active()
        self.refresh()
        return True

    def clear_node(self) -> None:
        """
        Go back to the line mode.
        """
        self.node = None
        self.node_span = None
        self.refresh()

    def set_node_links(
        self, spans: list[Span], first: Optional[AnyNode] = None
    ) -> None:
        self.node_links = spans
        self.link_node = first if spans else None
        self.refresh()

    def adopt_link(self) -> None:
        """
        Make the node which was highlighted as a link the active one, e.g. when the
        focus moves here: so that the node mode is kept when we switch pane.
        """
        node = self.link_node
        self.set_node_links([])
        if node is not None:
            self._move_to_node(node)

    def _set_node_silently(self, node: Optional[AnyNode]) -> None:
        assert self.nav is not None
        self.node = node
        self.node_span = self.nav.span(node) if node is not None else None

    def set_node(self, node: AnyNode) -> bool:
        """
        Make `node` the active one, and its line the active line. Return True if the
        active line changed.
        """
        if node is self.node:
            return False
        self._set_node_silently(node)
        assert self.node_span is not None
        changed = self.node_span[0] != self.active
        self.active = self.node_span[0]
        self.scroll_to_active()
        self.refresh()
        return changed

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
        # moving by line always goes back to the line mode
        was_node = self.node is not None
        self.clear_node()
        moved = self.set_active(idx)
        if moved or was_node:
            self.post_message(self.ActiveChanged(self, moved))

    def _move_to_node(self, node: Optional[AnyNode]) -> None:
        if node is not None and node is not self.node:
            moved = self.set_node(node)
            self.post_message(self.ActiveChanged(self, moved))

    def action_move(self, delta: int) -> None:
        self._move_to(self.active + delta)

    def action_page(self, direction: int) -> None:
        self._move_to(self.active + direction * max(1, self.size.height - 1))

    def action_goto(self, where: str) -> None:
        self._move_to(0 if where == "start" else len(self.lines) - 1)

    def action_walk(self, direction: int) -> None:
        nav = self.nav
        if nav is None:
            return
        elif self.node is None:
            # from the line mode: enter the node mode on this line
            line = self.active + 1
            on_line = nav.nodes_on_line(line)
            node: Optional[AnyNode]
            if on_line:
                node = on_line[0] if direction > 0 else on_line[-1]
            elif direction > 0:
                node = nav.node_after_line(line)
            else:
                node = nav.node_before_line(line)
            self._move_to_node(node)
        else:
            step = nav.next_node if direction > 0 else nav.prev_node
            self._move_to_node(step(self.node))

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
        if idx == self.active and (self.node_span is not None or self.node_links):
            # in node mode only the node is highlighted, not the whole line
            return base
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

    def runs_of(self, idx: int) -> list[Run]:
        runs = self._color_runs.get(idx)
        if runs is None:
            spans = self.color_spans.get(idx + 1, []) if self.color_spans else []
            runs = self._color_runs[idx] = color_runs(self.lines[idx], spans)
        return runs

    def with_colors(self, strip: Strip, idx: int) -> Strip:
        """
        Color the blue / red code like `spy colorize` does: a solid background with
        black text, which replaces the syntax colors.
        """
        runs = self.runs_of(idx)
        if not runs:
            return strip
        pieces = []
        pos = 0
        for start, end, color in runs:
            pieces.append(strip.crop(pos, start))
            bg = Style(bgcolor=COLORIZE_BG[color], color=COLORIZE_FG)
            pieces.append(
                Strip([Segment(seg.text, bg) for seg in strip.crop(start, end)])
            )
            pos = end
        pieces.append(strip.crop(pos, strip.cell_length))
        return Strip.join(pieces)

    def with_span(self, strip: Strip, span: Span, color: str, plain: Strip) -> Strip:
        """
        Highlight a node. The node is taken from `plain`, which has the syntax colors,
        because the colors of `spy colorize` (black text) are unreadable on it.
        """
        _, start, end = span
        end = min(end, strip.cell_length)
        if start >= end:
            return strip
        before = strip.crop(0, start)
        mid = plain.crop(start, end)
        after = strip.crop(end, strip.cell_length)
        node_style = Style(bgcolor=color)
        # the colors of the syntax have no background: the one of the node wins
        mid = Strip(
            [Segment(seg.text, (seg.style or Style()) + node_style) for seg in mid]
        )
        return Strip.join([before, mid, after])

    def tag_label(self, idx: int) -> str:
        """
        The text of the tag with the name of the active node (or of the node which is
        linked to the active node of the other pane) which is shown on line `idx`.
        """
        if not self.show_tags or self.nav is None:
            return ""
        node = None
        if self.node is not None and self.node_span is not None:
            if self.node_span[0] == idx:
                node = self.node
        elif self.link_node is not None and self.node_links:
            if self.node_links[0][0] == idx:
                node = self.link_node
        if node is None:
            return ""
        return f" {format_names(self.nav.names(node))} "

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
        text = self.highlighted(idx)
        p = self.palette
        plain = text
        if self.show_colors:
            text = self.with_colors(text, idx)
        for link in self.node_links:
            if link[0] == idx:
                text = self.with_span(text, link, p.active_unfocused, plain)
        if self.node_span is not None and self.node_span[0] == idx:
            color = p.active_node if self.has_focus else p.active_unfocused
            text = self.with_span(text, self.node_span, color, plain)
        label = self.tag_label(idx)
        line_len = len(self.lines[idx])
        text = text.crop(scroll_x, scroll_x + avail)
        text = text.extend_cell_length(avail, style).apply_style(style)
        if label and avail > len(label):
            # a tag after the end of the line, or at the right edge if there is no room
            visible_end = max(0, line_len - scroll_x)
            col = visible_end + 2
            if col + len(label) > avail:
                col = avail - len(label)
            tag = Segment(label, Style(color=p.tag_fg, bgcolor=p.tag_bg, bold=True))
            before = text.crop(0, col)
            after = text.crop(col + len(label), avail)
            text = Strip.join([before, Strip([tag]), after])
        return Strip.join([Strip([gutter]), text])


class InspectApp(App[None]):
    CSS = """
    CodePane { height: 1fr; }
    PaneTitle { height: 1; padding: 0 1; }
    StatusBar { height: 1; padding: 0 1; dock: top; }
    .box { width: 1fr; height: 100%; }
    #source-box { border-right: solid $primary; }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("m", "toggle_maximize", "Maximize"),
        Binding("n", "toggle_tags", "Node names"),
        Binding("c", "toggle_colors", "Colors"),
        Binding("t", "toggle_theme", "Theme"),
        Binding("question_mark,f1", "help", "Help"),
        Binding("f6", "switch_pane", "Switch pane", show=False),
        # emacs style: Ctrl+X, then O
        Binding("ctrl+x", "chord", "Chord", show=False),
        Binding("o", "chord_o", "Switch pane", show=False),
        # d / u: down / up the pretty levels (expand = more lowered)
        Binding("right,d", "line_level(-1)", "Expand line", show=False),
        Binding("left,u", "line_level(1)", "Collapse line", show=False),
        Binding("shift+right,D", "global_level(-1)", "Expand all", show=False),
        Binding("shift+left,U", "global_level(1)", "Collapse all", show=False),
        *[Binding(str(n), f"set_level({n})", show=False) for n in range(n_levels())],
        Binding("p", "edit_rules('line')", "Line rules", show=False),
        Binding("P", "edit_rules('global')", "Global rules", show=False),
        Binding("r", "reset_line", "Reset line", show=False),
        Binding("R", "reset_all", "Reset all", show=False),
    ]

    def __init__(
        self,
        session: Session,
        rules: Optional[frozenset[str]] = None,
        node_mode: bool = True,
        show_keys: bool = False,
    ) -> None:
        super().__init__()
        self.session = session
        # show the keys which the user presses, for videos
        self.show_keys = show_keys
        # in node mode, the source pane moves between the nodes of the AST. We need to
        # parse the source for that: if it fails we use the lines
        self.node_tree: Optional[NodeTree] = None
        if node_mode and session.source_ast is not None:
            self.node_tree = NodeTree(session.source_ast)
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
                yield CodePane(
                    self.session.source_lines,
                    id="source",
                    nav=self.node_tree,
                    color_spans=self.session.colors,
                )
            with Vertical(id="redshift-box", classes="box"):
                yield PaneTitle(f"{name} · {self.stage}", id="redshift-title")
                yield CodePane(
                    self.rendered.lines,
                    id="redshift",
                    highlight=not self.failed,
                    ansi=self.rendered.ansi,
                    nav=self.rendered.tree if self.node_tree is not None else None,
                )
        yield StatusBar()
        yield KeyBar()
        if self.show_keys:
            yield KeyPress()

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
        self.query_one(KeyBar).set_palette(self.palette)
        for shown in self.query(KeyPress):
            shown.set_palette(self.palette)

    def update_titles(self) -> None:
        for name in ("source", "redshift"):
            pane = self.query_one(f"#{name}", CodePane)
            self.query_one(f"#{name}-title", PaneTitle).set_focused(
                self.focused is pane
            )

    def on_event(self, event: events.Event) -> Any:
        # every key, also the ones which are for a window which is open
        if self.show_keys and isinstance(event, events.Key):
            for shown in self.query(KeyPress):
                shown.show(event.key)
        return super().on_event(event)

    def on_descendant_focus(self) -> None:
        self.update_titles()
        # the status bar shows the mode of the focused pane
        self.update_status()

    def on_mount(self) -> None:
        self.apply_palette()
        failure = self.session.failure
        if failure is not None and failure.src_line is not None:
            self.source_pane.set_active(failure.src_line - 1)
        self.sync_panes(self.source_pane)

    def on_code_pane_active_changed(self, event: CodePane.ActiveChanged) -> None:
        if event.line_changed or event.pane.node is None:
            self.sync_panes(event.pane)
        else:
            # only the node changed, inside the same line
            self.sync_nodes(event.pane)
            self.update_status()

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
        self.sync_nodes(origin)
        self.update_status()

    def sync_nodes(self, origin: CodePane) -> None:
        """
        If `origin` is in node mode, highlight the nodes of the other pane which
        correspond to its active node (the ones which have the same Loc). If there are
        none, we keep the links between the lines.
        """
        src, rs = self.source_pane, self.redshift_pane
        other = rs if origin is src else src
        origin.set_node_links([])
        other.set_node_links([])
        node = origin.node
        if node is None or src.nav is None or rs.nav is None:
            return
        found: list[AnyNode] = []
        if origin is src:
            assert isinstance(rs.nav, OutputTree) and isinstance(node, ast.Node)
            found = list(rs.nav.find_by_loc(node.loc))
        else:
            assert isinstance(src.nav, NodeTree) and isinstance(node, OutNode)
            for loc in [node.loc, *node.alts]:
                match = src.nav.find_by_loc(loc)
                if match is not None:
                    found = [match]
                    break
        if not found:
            return
        spans = [other.nav.span(n) for n in found]
        other.set_node_links(spans, found[0])
        other.set_linked(set())
        other.set_active(spans[0][0])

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
            self.query_one(StatusBar).set_text(self.stage)
            return
        n = self.current_src_line()
        line = "-"
        if n is not None and self.rendered.lines_of_src(n):
            line = level_name(self.rules_of_line(n))
            if n in self.overrides:
                line += " (override)"
        where = f"line {n}" if n is not None else "line"
        text = f"global: {level_name(self.global_rules)} │ {where}: {line}"
        pane = self.focused if isinstance(self.focused, CodePane) else None
        if pane is not None and pane.nav is not None:
            node = pane.node
            mode = "line"
            if node is not None:
                mode = f"node {format_names(pane.nav.names(node))}"
            text += f" │ mode: {mode}"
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
        if rs.nav is not None:
            rs.nav = self.rendered.tree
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
        if new is not None:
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

    def action_switch_pane(self) -> None:
        self.screen.focus_next()
        pane = self.focused
        if isinstance(pane, CodePane):
            pane.adopt_link()
        self.update_status()

    def action_toggle_colors(self) -> None:
        pane = self.source_pane
        if pane.color_spans is not None:
            pane.show_colors = not pane.show_colors
            pane.refresh()

    def action_toggle_tags(self) -> None:
        for pane in (self.source_pane, self.redshift_pane):
            pane.show_tags = not pane.show_tags
            pane.refresh()

    chord = False

    def action_chord(self) -> None:
        self.chord = True
        self.set_timer(2, self.end_chord)

    def end_chord(self) -> None:
        self.chord = False

    def action_chord_o(self) -> None:
        if self.chord:
            self.chord = False
            self.action_switch_pane()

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
