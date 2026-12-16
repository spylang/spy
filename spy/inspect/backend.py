from typing import Optional

from spy import ast
from spy.backend.spy import SPyBackend
from spy.fqn import FQN
from spy.vm.function import W_ASTFunc
from spy.vm.vm import SPyVM


class MappingBackend(SPyBackend):
    """
    A SPyBackend which remembers, for each output line, the source line it comes
    from.

    Only locations inside `filename` are considered: stmts which come from other files
    (e.g. inlined calls) are attributed to the enclosing stmt of `filename`.
    """

    def __init__(self, vm: SPyVM, filename: str, rules: frozenset[str]) -> None:
        super().__init__(vm, pretty_rules=rules)
        self.filename = filename
        self.src_line_of: dict[int, int] = {}

    def _current_index(self) -> int:
        # the last element of `out.lines` is the line which is being written
        return len(self.out.lines) - 1

    def _tag(self, start: int, end: int, loc_filename: str, line: int) -> None:
        if loc_filename != self.filename:
            return
        for i in range(start, end):
            # inner stmts are tagged first, so they win over the enclosing ones
            self.src_line_of.setdefault(i, line)

    def emit_stmt(self, stmt: ast.Stmt) -> None:
        start = self._current_index()
        super().emit_stmt(stmt)
        self._tag(start, self._current_index(), stmt.loc.filename, stmt.loc.line_start)

    def dump_w_func(self, fqn: FQN, w_func: W_ASTFunc) -> None:
        start = self._current_index()
        super().dump_w_func(fqn, w_func)
        loc = w_func.funcdef.loc
        # only the `def` line: the body is tagged by its own stmts
        self._tag(start, start + 1, loc.filename, loc.line_start)

    def build_lines(self, modname: str) -> list[str]:
        text = self.dump_mod(modname)
        return text.split("\n")
