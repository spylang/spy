from dataclasses import dataclass
from typing import Literal, Mapping, Optional

from rich.style import Style
from rich.text import Span, Text

from spy import ast
from spy.analyze.importing import ImportAnalyzer
from spy.backend.spy import PrettyRule, SPyBackend
from spy.cli.commands.colorize import colorize_mod
from spy.doppler import ErrorMode
from spy.fqn import FQN
from spy.highlight import highlight_src
from spy.util import build_char_color_map, colors_coordinates
from spy.vm.function import W_ASTFunc
from spy.vm.vm import SPyVM

View = Literal["redshift", "astcompile"]

# <ai>The red/blue backgrounds of `colorize` must stay. Syntax colors avoid red and
# blue hues, to not be confused with them.</ai>
BG_COLORS = {"red": "#d78787", "blue": "#87afd7"}

FG_DEFAULT = "#c0caf5"
# <ai>Map the ANSI color number used by spy.highlight to a fixed palette. We use hex
# colors so that the look does not depend on the terminal palette.</ai>
ANSI_PALETTE = {
    2: "#9ece6a",  # strings
    3: "#e0af68",  # numbers
    4: "#e0af68",  # keywords
    5: "#7dcfff",  # types and FQNs
    6: "#6b7394",  # comments
}


def ansi_to_text(s: str) -> Text:
    """
    <ai>Like Text.from_ansi, but replace the terminal colors with ANSI_PALETTE.</ai>
    """
    text = Text.from_ansi(s)
    spans = []
    for span in text.spans:
        style = span.style
        if isinstance(style, str):
            spans.append(span)
            continue
        color = style.color
        number = color.number if color else None
        fg = ANSI_PALETTE.get(number) if number else None
        new = Style(color=fg or FG_DEFAULT, italic=(number == 6) or None)
        spans.append(Span(span.start, span.end, new))
    text.spans = spans
    text.stylize(FG_DEFAULT, 0, 0)
    return text


@dataclass
class Rendered:
    """
    <ai>The output of one pass, formatted with one set of pretty rules.</ai>
    """

    lines: list[Text]
    # <ai>For each output line, the 1-based source line it comes from (or None)</ai>
    src_lines: list[Optional[int]]

    def src_line_at(self, idx: int) -> Optional[int]:
        """
        <ai>Source line of output line `idx`. Lines without a location (e.g. blank
        lines) use the nearest previous line which has one, else the next one.</ai>
        """
        for i in range(idx, -1, -1):
            if self.src_lines[i] is not None:
                return self.src_lines[i]
        for i in range(idx, len(self.src_lines)):
            if self.src_lines[i] is not None:
                return self.src_lines[i]
        return None

    def first_idx_for_src_line(self, lineno: int) -> int:
        """
        <ai>Index of the first output line which comes from `lineno` or later.</ai>
        """
        best = None
        for i, n in enumerate(self.src_lines):
            if n is None:
                continue
            if n >= lineno:
                return i
            best = i
        return best or 0


class TracingBackend(SPyBackend):
    """
    <ai>A SPyBackend which records, for each emitted line, the loc of the AST node
    which was being emitted. This is how the right pane is linked to the source.</ai>
    """

    def __init__(
        self,
        vm: SPyVM,
        filename: str,
        pretty_rules: frozenset[str],
        line_rules: Mapping[int, frozenset[str]],
    ) -> None:
        super().__init__(vm, pretty_rules=pretty_rules)
        self.line_rules = line_rules
        self.filename = filename
        self.loc_stack: list[Optional[int]] = []
        self.src_lines: dict[int, Optional[int]] = {}  # output line idx -> src line
        # <ai>self.wl is bound in the base class __init__, so we wrap it here</ai>
        orig_wl = self.out.wl

        def wl(*args, **kwargs):  # type: ignore
            start = len(self.out.lines) - 1
            orig_wl(*args, **kwargs)
            cur = self.loc_stack[-1] if self.loc_stack else None
            for i in range(start, len(self.out.lines) - 1):
                self.src_lines[i] = cur

        self.wl = wl

    def is_pretty(self, rule: PrettyRule) -> bool:
        # <ai>The rules can be overridden for a single source line: use the line of
        # the node which is being emitted.</ai>
        line = self.loc_stack[-1] if self.loc_stack else None
        rules = (
            self.line_rules.get(line, self.pretty_rules) if line else self.pretty_rules
        )
        return rule in rules

    def push_loc(self, node: ast.Node) -> None:
        # <ai>Nodes coming from other files (e.g. inlined calls) keep the loc of
        # their parent: the left pane only shows one file.</ai>
        if node.loc.filename == self.filename:
            self.loc_stack.append(node.loc.line_start)
        else:
            self.loc_stack.append(self.loc_stack[-1] if self.loc_stack else None)

    def emit_stmt(self, stmt: ast.Stmt) -> None:
        self.push_loc(stmt)
        try:
            super().emit_stmt(stmt)
        finally:
            self.loc_stack.pop()

    def emit_decl(self, decl: ast.Decl) -> None:
        self.push_loc(decl)
        try:
            super().emit_decl(decl)
        finally:
            self.loc_stack.pop()

    def dump_w_func(self, fqn: FQN, w_func: W_ASTFunc) -> None:
        self.push_loc(w_func.funcdef)
        try:
            super().dump_w_func(fqn, w_func)
        finally:
            self.loc_stack.pop()


class InspectModel:
    """
    <ai>Run the pipeline once (astcompile + redshift, with the AST color map on)
    and keep the results. Rendering a pass with different pretty rules only
    re-runs the SPyBackend, never the compilation.</ai>
    """

    def __init__(
        self,
        vm: SPyVM,
        filename: str,
        modname: str,
        *,
        use_spyc: bool,
        error_mode: ErrorMode,
    ) -> None:
        self.vm = vm
        self.filename = filename
        self.modname = modname
        self.src_lines = open(filename).read().split("\n")
        if self.src_lines and self.src_lines[-1] == "":
            self.src_lines.pop()
        self.orig_mod = colorize_mod(
            vm, modname, use_spyc=use_spyc, error_mode=error_mode
        )
        assert vm.ast_color_map is not None
        self.coords = colors_coordinates(self.orig_mod, vm.ast_color_map)
        self._cache: dict[tuple, Rendered] = {}
        self._source_cache: dict[bool, list[Text]] = {}

    def source(self, colorize: bool) -> list[Text]:
        if colorize not in self._source_cache:
            self._source_cache[colorize] = self._render_source(colorize)
        return self._source_cache[colorize]

    def _render_source(self, colorize: bool) -> list[Text]:
        highlighted = highlight_src("spy", "\n".join(self.src_lines)).split("\n")
        result = []
        for i, hl in enumerate(highlighted, start=1):
            text = ansi_to_text(hl)
            if colorize:
                spans = [
                    (int(s.split(":")[0]), int(s.split(":")[1]) + 1, color)
                    for s, color in self.coords.get(i, [])
                ]
                cmap = build_char_color_map(text.plain, spans)
                start = 0
                while start < len(cmap):
                    c = cmap[start]
                    end = start + 1
                    while end < len(cmap) and cmap[end] == c:
                        end += 1
                    if c is not None:
                        text.stylize(f"black on {BG_COLORS[c]}", start, end)
                    start = end
            result.append(text)
        return result

    def render(
        self,
        view: View,
        rules: frozenset[str],
        line_rules: Mapping[int, frozenset[str]] = {},
    ) -> Rendered:
        key = (view, rules, frozenset(line_rules.items()))
        if key not in self._cache:
            self._cache[key] = self._render(view, rules, line_rules)
        return self._cache[key]

    def _render(
        self,
        view: View,
        rules: frozenset[str],
        line_rules: Mapping[int, frozenset[str]],
    ) -> Rendered:
        b = TracingBackend(self.vm, self.orig_mod.filename, rules, line_rules)
        b.modname = self.modname
        if view == "redshift":
            b.dump_mod(self.modname)
        else:
            b.emit_decls(self.orig_mod.decls)
        code = b.out.build().rstrip()
        out_lines = highlight_src("spy", code).split("\n")
        lines = [ansi_to_text(l) for l in out_lines]
        src_lines = [b.src_lines.get(i) for i in range(len(lines))]
        return Rendered(lines, src_lines)
