import re
from contextlib import contextmanager
from typing import Iterator, Optional

from spy import ast
from spy.backend.spy import SPyBackend
from spy.fqn import FQN
from spy.inspect.nodes import EOL, OutNode, OutputTree, is_noise
from spy.location import Loc
from spy.textbuilder import ANN_CLOSE, ANN_OPEN, ANN_SEP
from spy.vm.function import W_ASTFunc
from spy.vm.vm import SPyVM

# The annotations which we put around the text of an expression to find out where it ends
# up in the output: see `MappingBackend.fmt_expr`. TextBuilder does not count them for
# max_width.
ANN_RE = re.compile(f"{ANN_OPEN}(\\d+){ANN_SEP}|{ANN_CLOSE}")


class MappingBackend(SPyBackend):
    """
    A SPyBackend which remembers, for each output line, the source line it comes
    from.

    Only locations inside `filename` are considered: stmts which come from other files
    (e.g. inlined calls) are attributed to the enclosing stmt of `filename`.

    `overrides` maps a source line to the pretty rules to use for the stmts which come
    from that line, instead of `rules`.
    """

    def __init__(
        self,
        vm: SPyVM,
        filename: str,
        rules: frozenset[str],
        overrides: Optional[dict[int, frozenset[str]]] = None,
    ) -> None:
        super().__init__(vm, pretty_rules=rules)
        # the first output line of the last `wl`: a stmt can be split in many lines
        self._last_wl_start = 0
        # where the first `wl` of `dump_w_func` ends: the header of a function can take
        # many lines
        self._header_end: Optional[int] = None
        self._out_wl = self.out.wl
        self.wl = self._wl  # type: ignore[assignment]
        self.filename = filename
        self.global_rules = rules
        self.overrides = overrides or {}
        self.src_line_of: dict[int, int] = {}
        # the nodes which we printed: id -> (class name, loc)
        self.expr_records: dict[int, tuple[str, Loc]] = {}
        # (id, class name, loc, index of the first line)
        self.stmt_records: list[tuple[int, str, Loc, int]] = []
        self._next_id = 0
        self._expr_stack: list[ast.Expr] = []
        self.tree: Optional[OutputTree] = None

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _wl(self, s: str = "") -> None:
        self._last_wl_start = self._current_index()
        self._out_wl(s)
        if self._header_end is None:
            self._header_end = self._current_index()

    def _current_index(self) -> int:
        # the last element of `out.lines` is the line which is being written
        return len(self.out.lines) - 1

    def _tag(self, start: int, end: int, loc_filename: str, line: int) -> None:
        if loc_filename != self.filename:
            return
        for i in range(start, end):
            # inner stmts are tagged first, so they win over the enclosing ones
            self.src_line_of.setdefault(i, line)

    @contextmanager
    def rules_for(self, loc: Loc) -> Iterator[None]:
        """
        Use the rules of the source line `loc` while formatting something which
        comes from it. A stmt which comes from another file keeps the rules of the
        enclosing one.
        """
        if loc.filename != self.filename:
            yield
            return
        saved = self.pretty_rules
        self.pretty_rules = self.overrides.get(loc.line_start, self.global_rules)
        try:
            yield
        finally:
            self.pretty_rules = saved

    # the stmts whose first printed line is their own one: they print the header, then
    # the body. For all the others the own line is the last one, because the stmt can
    # print an inlined call before it (see `emit_BlockExpr_inline_maybe`)
    HEADER_FIRST = (
        ast.FuncDef,
        ast.ClassDef,
        ast.If,
        ast.While,
        ast.For,
        ast.ForUnroll,
        ast.DesugaredStmt,
    )

    def _record_stmt(self, node_id: int, node: ast.Stmt, start: int) -> None:
        end = self._current_index()
        # a stmt which printed nothing has no place in the output
        if end > start:
            own = start if isinstance(node, self.HEADER_FIRST) else self._last_wl_start
            self.stmt_records.append((node_id, type(node).__name__, node.loc, own))

    def emit_stmt(self, stmt: ast.Stmt) -> None:
        start = self._current_index()
        node_id = self._new_id()
        with self.rules_for(stmt.loc):
            super().emit_stmt(stmt)
        self._record_stmt(node_id, stmt, start)
        self._tag(start, self._current_index(), stmt.loc.filename, stmt.loc.line_start)

    def fmt_expr(self, expr: ast.Expr) -> str:
        """
        Surround the text of each expr with annotations, which `build_lines` turns into
        the position of the expr in the output.
        """
        parent = self._expr_stack[-1] if self._expr_stack else None
        # the id is taken before formatting, so that a node comes before its children
        node_id = self._new_id()
        self._expr_stack.append(expr)
        try:
            text = super().fmt_expr(expr)
        finally:
            self._expr_stack.pop()
        # there is code in the backend which compares the text of these ones, e.g. to
        # hide the `None`s of a slice: it would not work with the annotations
        if isinstance(parent, ast.Slice):
            return text
        if isinstance(expr, ast.StrLiteral) and expr.value == "":
            return text
        self.expr_records[node_id] = (type(expr).__name__, expr.loc)
        return f"{ANN_OPEN}{node_id}{ANN_SEP}{text}{ANN_CLOSE}"

    def dump_w_func(self, fqn: FQN, w_func: W_ASTFunc) -> None:
        start = self._current_index()
        node_id = self._new_id()
        self._header_end = None
        with self.rules_for(w_func.funcdef.loc):
            super().dump_w_func(fqn, w_func)
        self._record_stmt(node_id, w_func.funcdef, start)
        loc = w_func.funcdef.loc
        # only the `def` header: the body is tagged by its own stmts
        assert self._header_end is not None
        self._tag(start, self._header_end, loc.filename, loc.line_start)

    def build_lines(self, modname: str) -> list[str]:
        """
        Dump the module, and return its lines without the annotations. `self.tree` has
        the nodes which were printed.
        """
        text = self.dump_mod(modname)
        lines, spans = self._extract_spans(text)
        self.tree = self._build_tree(lines, spans)
        return lines

    def _extract_spans(
        self, text: str
    ) -> tuple[list[str], dict[int, tuple[int, int, int, int]]]:
        """
        Remove the annotations from `text`. For each id, return the (0-based line, column)
        where the text which was surrounded by the annotations starts and ends.
        """
        lines = []
        open_ids: list[tuple[int, int, int]] = []
        spans: dict[int, tuple[int, int, int, int]] = {}
        for lineno, raw in enumerate(text.split("\n")):
            parts = []
            col = 0
            pos = 0
            for m in ANN_RE.finditer(raw):
                chunk = raw[pos : m.start()]
                parts.append(chunk)
                col += len(chunk)
                pos = m.end()
                if m.group(1) is not None:
                    open_ids.append((int(m.group(1)), lineno, col))
                else:
                    node_id, l0, c0 = open_ids.pop()
                    spans[node_id] = (l0, c0, lineno, col)
            parts.append(raw[pos:])
            lines.append("".join(parts))
        assert not open_ids
        return lines, spans

    def _build_tree(
        self, lines: list[str], spans: dict[int, tuple[int, int, int, int]]
    ) -> OutputTree:
        found: list[tuple[int, OutNode]] = []
        for node_id, (kind, loc) in self.expr_records.items():
            if node_id not in spans:
                continue  # e.g. it was formatted, but then thrown away
            l0, c0, l1, c1 = spans[node_id]
            if (l0, c0) == (l1, c1):
                continue  # it printed nothing (e.g. a missing type annotation)
            # an expr which spans many lines is cut at the end of its first line
            span = (l0, c0, c1 if l0 == l1 else EOL)
            found.append((node_id, OutNode(kind, loc, span, False)))
        for node_id, kind, loc, first in self.stmt_records:
            line = lines[first]
            if not line.strip():
                continue
            span = (first, len(line) - len(line.lstrip()), len(line.rstrip()))
            found.append((node_id, OutNode(kind, loc, span, True)))
        found.sort(key=lambda item: (item[1].span[0], item[1].span[1], item[0]))

        # nodes which are printed in the same place are shown as one: the innermost
        # one, but a statement wins over the expressions which have the same text
        # (e.g. `print(x)` is a StmtExpr and a Call)
        groups: dict[tuple[int, int, int], list[OutNode]] = {}
        for _, node in found:
            row, c0, c1 = node.span
            if c1 == EOL:
                c1 = len(lines[row].rstrip())
            groups.setdefault((row, c0, c1), []).append(node)
        shown: list[OutNode] = []
        hidden: dict[OutNode, OutNode] = {}
        for group in groups.values():
            stmts = [n for n in group if n.is_stmt]
            rep = (stmts or group)[-1]
            rep.alts = [n.loc for n in group if n is not rep]
            # the group is in the order of the ids, so from the outermost to the
            # innermost. The Desugared nodes are an implementation detail
            names = [n.kind for n in group if not is_noise(n.kind)]
            rep.names = names or [rep.kind]
            shown.append(rep)
            hidden.update({n: rep for n in group if n is not rep})
        order = {id(n): i for i, (_, n) in enumerate(found)}
        shown.sort(key=lambda n: order[id(n)])
        # `hidden` nodes still have to be found by loc
        return OutputTree(shown, hidden)
