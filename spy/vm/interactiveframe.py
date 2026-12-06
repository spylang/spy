"""
<ai>Execution engine of the SPy REPL.

A `.spy` module can contain only declarations (functions, types, global variables),
and a function body can contain all the statements. A REPL needs both, so
`InteractiveFrame` is a hybrid which holds two frames:

  - `InteractiveModFrame` executes the declarations that the user types (`def`,
    `class`, `import`, `var`/`const`). It works like `ModFrame`, but new declarations
    can be added at any time and they can replace the old ones.

  - `InteractiveFuncFrame` executes all the other statements. It works like the frame
    of a function called `_interactive`: bare assignments create locals of this
    function. The module frame is its closure, so these statements can use the
    declarations. The opposite is not true: a `def` cannot see the locals of
    `_interactive`. Use `global x` to create a module-level variable.

Known limitations:

  - a function that was compiled before a `var x` was declared still treats `x` as a
    constant, because it was compiled when `x` was not yet defined;
  - `@blue` functions are cached: they do not see a function which is redefined later;
  - when a class is redefined, a new type is created, so the old instances do not
    match it;
  - there is no rollback after an error: a statement which fails can leave a name
    which is declared but has no value.</ai>
"""

from typing import Any, Callable

from spy import ast
from spy.analyze.interactive import InteractiveScopeAnalyzer
from spy.analyze.sym import FrameInfo
from spy.astcompile import ASTCompiler
from spy.errors import SPyError
from spy.fqn import FQN
from spy.location import Loc
from spy.parser import Parser
from spy.util import record_src_in_linecache
from spy.vm.astframe import AbstractFrame
from spy.vm.b import B
from spy.vm.cell import W_Cell
from spy.vm.exc import FrameKind
from spy.vm.modframe import ModFrame
from spy.vm.opspec import W_MetaArg
from spy.vm.vm import SPyVM


class InteractiveModFrame(ModFrame):
    tb_kind: FrameKind = "modframe"

    def run_decl(self, decl: ast.Decl) -> None:
        """
        <ai>Execute one declaration. This method is the root of the applevel frame
        in the tracebacks: see `W_Traceback._from_py_frames`.</ai>
        """
        if isinstance(decl, ast.GlobalClassDef):
            self.fwdecl_ClassDef(decl.classdef)
        self.exec_decl(decl)


class InteractiveFuncFrame(AbstractFrame):
    tb_kind: FrameKind = "astframe"

    def run(self, fn: Callable[..., Any], *args: Any) -> Any:
        """
        <ai>Call `fn` (e.g. `self.exec_stmt`). This method is the root of the applevel
        frame in the tracebacks: see `W_Traceback._from_py_frames`.</ai>
        """
        return fn(*args)


class InteractiveFrame:
    vm: SPyVM
    modname: str
    sa: InteractiveScopeAnalyzer
    modframe: InteractiveModFrame
    funcframe: InteractiveFuncFrame
    display: Callable[[str], None]

    def __init__(
        self,
        vm: SPyVM,
        modname: str = "repl",
        *,
        display: Callable[[str], None] = print,
    ) -> None:
        """
        <ai>`display` is called with the repr of the value of each expression
        statement, unless the value is `None`.</ai>
        """
        self.vm = vm
        self.modname = modname
        self.display = display
        self.sa = InteractiveScopeAnalyzer(modname)
        mod = self.sa.mod.replace(
            stage="astcompiled",
            _frameinfo=self.sa.mod_frameinfo,
            _implicit_imports=set(),
        )
        self.modframe = InteractiveModFrame(vm, FQN(modname), mod)
        self.funcframe = InteractiveFuncFrame(
            vm,
            "red",
            FQN(modname).join("_interactive"),
            Loc.fake(),
            self.sa.inter_frameinfo,
            closure=(self.modframe.locals,),
        )
        self.funcframe.declare_reserved_bool_locals()

    # ==== public API ====

    def run(self, src: str) -> None:
        """
        <ai>Parse and execute the source typed by the user. It can contain more than one
        statement. Raise `SPyError` if something goes wrong.</ai>
        """
        filename = record_src_in_linecache(src, name=self.modname)
        items = Parser(src, filename).parse_interactive()
        for item in items:
            if isinstance(item, ast.Decl):
                self.exec_decl(item)
            else:
                self.exec_stmt(item)

    # ==== implementation ====

    def new_compiler(self, frameinfo: FrameInfo) -> ASTCompiler:
        compiler = ASTCompiler(self.sa.mod, scope_analyzer=self.sa)
        compiler.push_frameinfo(frameinfo)
        return compiler

    def sync(self) -> None:
        """
        <ai>The analyzer works ahead of the frames: bring the frames up to date. Import
        the modules which are needed by the new code, and add the slots of the new
        names.</ai>
        """
        for modname in list(self.sa.implicit_imports):
            self.vm.import_(modname)
        for frame in (self.modframe, self.funcframe):
            for slot in frame.frameinfo._symbols:
                if slot not in frame.locals:
                    frame.reset_local(slot)

    def exec_decl(self, decl: ast.Decl) -> None:
        sa = self.sa
        sa.analyze_decl(decl)
        if isinstance(decl, ast.Import):
            self.vm.import_(decl.ref.modname)
        decl = self.new_compiler(sa.mod_frameinfo).compile_decl(decl)
        self.sync()
        # <ai>the name may be defined already: we want a fresh slot for it.</ai>
        slot = sa.mod_scope.symbols[sa.declared_name(decl)].slot_name
        self.modframe.reset_local(slot)
        self.modframe.run_decl(decl)

    def exec_stmt(self, stmt: ast.Stmt) -> None:
        sa = self.sa
        if sa.is_first_global_assign(stmt):
            assert isinstance(stmt, ast.Assign)
            self.exec_first_global_assign(stmt)
            return

        sa.analyze_stmt(stmt)
        stmts = self.new_compiler(sa.inter_frameinfo).compile_stmt(stmt)
        self.sync()
        for s in stmts:
            if isinstance(s, ast.StmtExpr):
                wam = self.funcframe.run(self.funcframe.eval_expr, s.value)
                self.display_maybe(wam)
            else:
                self.funcframe.run(self.funcframe.exec_stmt, s)

    def exec_first_global_assign(self, stmt: ast.Assign) -> None:
        """
        <ai>Execute `x = value` when `x` was declared by `global x` and does not exist
        yet. We evaluate the value in `_interactive`, so it can use the locals. Then we
        create the module-level variable.</ai>
        """
        sa = self.sa
        assert isinstance(stmt.target, ast.SingleTarget)
        name = stmt.target.name.value
        loc = stmt.target.name.loc
        sa.analyze_expr(stmt.value)
        expr = self.new_compiler(sa.inter_frameinfo).compile_expr(stmt.value)
        self.sync()
        wam = self.funcframe.run(self.funcframe.eval_expr, expr)

        sa.declare_global_var(name, loc, stmt)
        self.sync()
        fqn = self.vm.get_unique_FQN(FQN(self.modname).join(name))
        w_cell = W_Cell(fqn, wam.w_val)
        self.modframe.declare_local(name, "red", wam.w_static_T, loc)
        self.vm.add_global(fqn, w_cell)
        self.modframe.store_local(name, w_cell)

    def display_maybe(self, wam: W_MetaArg) -> None:
        if wam.w_val is B.w_None:
            return
        wam_repr = self.vm.repr_wam(wam, loc=Loc.fake())
        self.display(self.vm.unwrap_str(wam_repr.w_val))


def format_error(err: SPyError, *, use_colors: bool) -> str:
    """
    <ai>Format an error which was raised by `InteractiveFrame.run`. An error which
    does not come from a SPy frame (e.g. a `ParseError`) has an empty traceback, and we
    do not want to print the "Traceback" header for it.</ai>
    """
    w_tb = err.add_traceback()
    if not w_tb.entries:
        err.w_exc.w_tb = None
    return err.w_exc.format(use_colors=use_colors).rstrip("\n")
