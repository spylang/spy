"""
Running statements typed at a prompt in a live frame, shared by the SPy REPL
(spy.repl) and the SPy debugger (spy.vm.debugger.spdb).

`FrameInputs` is the debugger flavor: the statements typed while a frame is
selected are appended to the body of its function, which is then scope-analyzed and
compiled again, exactly as `ispy -x` does for `main`. Only the new statements are
executed, in the frame.
"""

import codeop
import copy
import dataclasses
import linecache
import textwrap
from typing import Any, Iterator, Optional, cast

from spy import ast
from spy.analyze.importing import ImportAnalyzer
from spy.analyze.scope import ScopeAnalyzer
from spy.astcompile import astcompile
from spy.errors import SPyError
from spy.location import Loc
from spy.parser import Parser
from spy.vm.astframe import ASTFrame
from spy.vm.opspec import W_MetaArg

# Pseudo-filename shown in tracebacks and error messages for the statements typed
# in spdb.
SPDB_FILENAME = "<spdb>"

# Pseudo-filename used to check the syntax of a new input
SPDB_CHECK_FILENAME = "<spdb:check>"

CHECK_FUNC = "__spdb_check__"


def is_complete(src: str) -> bool:
    """
    Tell whether `src` is a complete input, or whether we should ask for more lines
    (e.g. the body of a `for`). It's the same logic as the standard
    `code.InteractiveConsole`: SPy syntax is Python syntax, so we ask Python.
    """
    try:
        return codeop.compile_command(src, symbol="single") is not None
    except (SyntaxError, ValueError, OverflowError):
        # we let SPy report the real error
        return True


def ensure_nl(src: str) -> str:
    if src and not src.endswith("\n"):
        return src + "\n"
    return src


def shifted_loc(loc: Loc, filename: str, line_offset: int) -> Loc:
    return Loc(
        filename,
        loc.line_start - line_offset,
        loc.line_end - line_offset,
        loc.col_start,
        loc.col_end,
        loc.colorize,
    )


def rewrite_locs(node: ast.Node, filename: str, line_offset: int) -> ast.Node:
    """
    Return a copy of `node` and its descendants in which every loc points to
    `filename`, with line numbers shifted by `line_offset`.
    """
    changes: dict[str, Any] = {"loc": shifted_loc(node.loc, filename, line_offset)}
    for f in dataclasses.fields(node):
        if f.name == "loc":
            continue
        value = getattr(node, f.name)
        if isinstance(value, ast.Node):
            changes[f.name] = rewrite_locs(value, filename, line_offset)
        elif isinstance(value, list):
            changes[f.name] = [
                rewrite_locs(item, filename, line_offset)
                if isinstance(item, ast.Node)
                else item
                for item in value
            ]
    return node.replace(**changes)


def run_stmts_in_frame(
    frame: ASTFrame, funcdef: ast.FuncDef, new_stmts: list[ast.Stmt]
) -> Optional[W_MetaArg]:
    """
    Execute `new_stmts`, which belong to `funcdef`, in the live `frame`. If the last
    one is an expression, return its value.

    `funcdef` is a recompiled version of the function of the frame, in which the
    new statements were added to the body: the frame switches to its `frameinfo` and
    gets a slot for each new local.

    It is atomic as far as the local variables are concerned: if it fails, the
    variables are restored to what they were before. Side effects on the objects are
    not undone (e.g. a list which was appended to).
    """
    old_frameinfo = frame.frameinfo
    old_locals = {name: copy.copy(lv) for name, lv in frame.locals.items()}
    frame.frameinfo = funcdef.frameinfo
    for slot_name in funcdef.frameinfo._symbols:
        if slot_name not in frame.locals:
            frame.reset_local(slot_name)
    try:
        return frame.run_interactive(funcdef.body.replace(body=new_stmts))
    except BaseException:
        frame.frameinfo = old_frameinfo
        frame.locals = old_locals
        raise


def _walk(node: ast.Node) -> Iterator[ast.Node]:
    yield node
    for f in dataclasses.fields(node):
        value = getattr(node, f.name)
        if isinstance(value, ast.Node):
            yield from _walk(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, ast.Node):
                    yield from _walk(item)


def _find_funcdef(mod: ast.Module, name: str, line_start: int) -> ast.FuncDef:
    for node in _walk(mod):
        if (
            isinstance(node, ast.FuncDef)
            and node.name == name
            and node.loc.line_start == line_start
        ):
            return node
    raise SPyError(
        "W_WIP", f"spdb: cannot find the function `{name}` after recompiling"
    )


class FrameInputs:
    """
    The statements typed in spdb while `frame` was selected.

    Compiling needs the source of the module of the frame: we get it from
    `linecache`, like `longlist`.
    """

    frame: ASTFrame
    modname: str
    inputs: list[str]
    n_done: int  # stmts of the function body already executed (the original ones)
    use_spyc: bool

    def __init__(self, frame: ASTFrame, modname: str, *, use_spyc: bool = True) -> None:
        self.frame = frame
        self.modname = modname
        self.use_spyc = use_spyc
        self.inputs = []
        self.orig_funcdef = frame.funcdef
        # the original stmts are not executed again: even if the frame stopped in the
        # middle of the function, we don't execute the stmts which follow
        self.n_done = len(frame.funcdef.body.body)

    def _inputs_body(self, indent: str, inputs: list[str]) -> str:
        return "".join(textwrap.indent(ensure_nl(src), indent) for src in inputs)

    def _source_lines(self) -> list[str]:
        filename = self.orig_funcdef.loc.filename
        lines = linecache.getlines(filename)
        if not lines:
            raise SPyError(
                "W_WIP", f"spdb: cannot find the source code of `{filename}`"
            )
        return lines

    def _body_indent(self, lines: list[str]) -> str:
        funcdef = self.orig_funcdef
        first = funcdef.body.body[0] if funcdef.body.body else None
        if first is None or first.loc.line_start == funcdef.loc.line_start:
            raise SPyError(
                "W_WIP",
                f"spdb: cannot run statements in `{funcdef.name}`: its body "
                "must start on its own line",
            )
        return lines[first.loc.line_start - 1][: first.loc.col_start]

    def _spliced_src(self, inputs: list[str]) -> tuple[str, str, int, str]:
        """
        The source of the whole module, with `inputs` added at the end of the
        function of the frame. Returns (filename, src, offset, indent): `offset` is
        the number of lines which precede the inputs.
        """
        funcdef = self.orig_funcdef
        filename = funcdef.loc.filename
        lines = self._source_lines()
        indent = self._body_indent(lines)
        # insert right after the last line of the function (lines are 1-based and
        # line_end is inclusive, so the insertion index is line_end itself)
        end = funcdef.loc.line_end
        prefix = ensure_nl("".join(lines[:end]))
        injected = self._inputs_body(indent, inputs)
        return filename, prefix + injected + "".join(lines[end:]), end, indent

    def check_syntax(self, src: str) -> None:
        """
        Parse `src` alone, so that a syntax error is reported against the input and
        not against the (unrelated) lines of the module around it.
        """
        wrapped = f"def {CHECK_FUNC}() -> None:\n" + self._inputs_body("    ", [src])
        linecache.cache[SPDB_CHECK_FILENAME] = (
            len(wrapped),
            None,
            wrapped.splitlines(keepends=True),
            SPDB_CHECK_FILENAME,
        )
        Parser(wrapped, SPDB_CHECK_FILENAME).parse()

    def compile(self, inputs: list[str]) -> tuple[ast.FuncDef, list[ast.Stmt]]:
        """
        Compile the module with `inputs` added to the function of the frame. Return
        the new funcdef and its new stmts (the inputs), whose locs point to
        `<spdb>`, with line numbers relative to the inputs.
        """
        filename, src, offset, indent = self._spliced_src(inputs)
        parsed = Parser(src, filename).parse()
        sa = ScopeAnalyzer(self.modname, parsed)
        sa.analyze()
        mod = astcompile(parsed, scope_analyzer=sa)
        funcdef = _find_funcdef(
            mod, self.orig_funcdef.name, self.orig_funcdef.loc.line_start
        )
        new_stmts = [
            cast(ast.Stmt, rewrite_locs(stmt, SPDB_FILENAME, offset))
            for stmt in funcdef.body.body[self.n_done :]
        ]
        # the source of the inputs, so that error messages can show their lines
        body = self._inputs_body(indent, inputs)
        linecache.cache[SPDB_FILENAME] = (
            len(body),
            None,
            body.splitlines(keepends=True),
            SPDB_FILENAME,
        )
        importer = ImportAnalyzer(self.frame.vm, self.modname, use_spyc=self.use_spyc)
        importer.load_imports(mod)
        return funcdef, new_stmts

    def run(self, src: str, *, commit: bool = True) -> Optional[W_MetaArg]:
        """
        Execute one input in the frame. If the last statement is an expression,
        return its value. Raise SPyError in case of errors.

        With `commit=False` the input is not remembered: it is for evaluating an
        expression.
        """
        self.check_syntax(src)
        funcdef, new_stmts = self.compile(self.inputs + [src])
        wam = run_stmts_in_frame(self.frame, funcdef, new_stmts)
        if commit:
            self.frame.funcdef = funcdef
            self.inputs.append(src)
            self.n_done = len(funcdef.body.body)
        return wam
