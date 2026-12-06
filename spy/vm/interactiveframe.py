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
  - an error rolls back the scopes and the locals, but not the side effects of the code
    which ran before it failed (e.g. a `print`, or a change to a variable). Only the
    statement which failed is rolled back, unless `run` is called with `atomic=True`.</ai>
"""

import itertools
from contextlib import contextmanager, nullcontext
from typing import Any, Callable, Iterator

from spy import ast
from spy.analyze.scope import ScopeAnalyzer
from spy.analyze.sym import FrameInfo, Scope
from spy.astcompile import ASTCompiler
from spy.errors import SPyError
from spy.fqn import FQN
from spy.location import Loc
from spy.parser import InteractiveMode, Parser
from spy.util import record_src_in_linecache
from spy.vm.astframe import AbstractFrame
from spy.vm.b import B
from spy.vm.cell import W_Cell
from spy.vm.exc import FrameKind
from spy.vm.modframe import ModFrame
from spy.vm.modules.builtins import spy_dir_names
from spy.vm.opspec import W_MetaArg
from spy.vm.vm import SPyVM

INTERACTIVE = "_interactive"


class InteractiveModFrame(ModFrame):
    tb_kind: FrameKind = "modframe"

    def run_decls(self, decls: list[ast.Decl]) -> None:
        """
        <ai>Execute some declarations, like `ModFrame.run` does for a whole module: the
        types are declared first, so that a declaration can use a type which is
        defined later. This method is the root of the applevel frame in the
        tracebacks: see `W_Traceback._from_py_frames`.</ai>
        """
        for decl in decls:
            if isinstance(decl, ast.GlobalClassDef):
                self.fwdecl_ClassDef(decl.classdef)
        for decl in decls:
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
    """
    <ai>The scopes of the module and of `_interactive` are the persistent state of the
    session. We never modify them: each input is analyzed by a new `ScopeAnalyzer`
    which works on copies of the scopes and of their `FrameInfo`. If the input
    succeeds, the copies replace the old scopes. If it fails, they are dropped and
    the session stays as it was. See `transaction`.</ai>
    """

    vm: SPyVM
    modname: str
    mod: ast.Module
    builtins_scope: Scope
    mod_scope: Scope
    inter_scope: Scope
    modframe: InteractiveModFrame
    funcframe: InteractiveFuncFrame
    display: Callable[[str], None]
    mode: InteractiveMode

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
        self.mode = "auto"
        # <ai>this node is the key of the module scope in `ScopeAnalyzer.scopes`, and
        # tells the analyzer to use the scoping rules of a function body.</ai>
        self.mod = ast.Module(
            loc=Loc.fake(),
            stage="parsed",
            filename=f"<{modname}>",
            decls=[],
            docstring=None,
            scoping_rules="pythonic",
        )
        self.builtins_scope = Scope.from_builtins()
        self.mod_scope = Scope(
            modname,
            "blue",
            "module",
            frameinfo=FrameInfo(modname, "blue", "module"),
            parent=self.builtins_scope,
        )
        inter_name = f"{modname}::{INTERACTIVE}"
        self.inter_scope = Scope(
            inter_name,
            "red",
            "function",
            frameinfo=FrameInfo(inter_name, "red", "function"),
            parent=self.mod_scope,
        )
        compiled_mod = self.mod.replace(
            stage="astcompiled",
            _frameinfo=self.mod_scope.frameinfo,
            _implicit_imports=set(),
        )
        self.modframe = InteractiveModFrame(vm, FQN(modname), compiled_mod)
        self.funcframe = InteractiveFuncFrame(
            vm,
            "red",
            FQN(modname).join(INTERACTIVE),
            Loc.fake(),
            self.inter_scope.frameinfo,
            closure=(self.modframe.locals,),
        )
        self.funcframe.declare_reserved_bool_locals()

    # ==== public API ====

    def run(self, src: str, *, atomic: bool = False) -> None:
        """
        <ai>Parse and execute the source typed by the user. It can contain more than one
        statement. Raise `SPyError` if something goes wrong. The `mode` attribute
        decides where the statements go, see `Parser.parse_interactive`.

        By default each statement is a separate transaction: if the third one fails,
        the first two stay executed. With `atomic=True` the whole source is one
        transaction: if any statement fails, the scopes, the locals and the module are
        restored to what they were before the call. This is useful for a notebook
        cell. See `rollback_on_error` for what is not restored.</ai>
        """
        filename = record_src_in_linecache(src, name=self.modname)
        items = Parser(src, filename).parse_interactive(self.mode)
        with self.rollback_on_error() if atomic else nullcontext():
            # <ai>consecutive declarations are analyzed together, like a module: a
            # function can call another one which is defined after it, in the same
            # input.</ai>
            for is_decl, group in itertools.groupby(
                items, key=lambda item: isinstance(item, ast.Decl)
            ):
                if is_decl:
                    self.exec_decls(list(group))  # type: ignore[arg-type]
                else:
                    for stmt in group:
                        self.exec_stmt(stmt)  # type: ignore[arg-type]

    # ==== transactions ====

    @contextmanager
    def rollback_on_error(self, *, always: bool = False) -> Iterator[None]:
        """
        <ai>If the block raises, put back the scopes, the locals of the frames and the
        dict of the module, as they were when the block started. The block can
        contain other transactions.

        We do not undo what the block did to the VM: the new globals stay there, and
        `get_unique_FQN` keeps their names from clashing. We do not undo the side
        effects of the code which ran either (e.g. `print`, or a new value for a
        variable which already existed).

        With `always=True` the state is restored also if the block succeeds. See
        `attr_names`.</ai>
        """
        saved_scopes = (self.mod_scope, self.inter_scope)
        saved_locals = [
            (frame, frame.locals, dict(frame.locals))
            for frame in (self.modframe, self.funcframe)
        ]
        saved_dict_w = dict(self.modframe.w_mod._dict_w)

        def restore() -> None:
            self.set_scopes(*saved_scopes)
            for frame, locals_, copy in saved_locals:
                # <ai>keep the identity of the dict: it is the closure of the
                # functions. A failed `unroll` can leave `frame.locals` set to a
                # temporary dict.</ai>
                frame.locals = locals_
                locals_.clear()
                locals_.update(copy)
            self.modframe.w_mod._dict_w.clear()
            self.modframe.w_mod._dict_w.update(saved_dict_w)

        try:
            yield
        except BaseException:
            restore()
            raise
        else:
            if always:
                restore()

    @contextmanager
    def transaction(self, *, discard: bool = False) -> Iterator[ScopeAnalyzer]:
        """
        <ai>Give a new analyzer which works on copies of the scopes. The frames use the
        new `FrameInfo` objects while the block runs, because they must know the new
        names. If the block raises, everything is rolled back, see
        `rollback_on_error`. With `discard=True` it is rolled back also if the block
        succeeds.</ai>
        """
        with self.rollback_on_error(always=discard):
            mod_scope = self.mod_scope.clone(
                self.builtins_scope, {}, frameinfo=self.mod_scope.frameinfo.copy()
            )
            inter_scope = self.inter_scope.clone(
                mod_scope, {}, frameinfo=self.inter_scope.frameinfo.copy()
            )
            self.set_scopes(mod_scope, inter_scope)
            sa = ScopeAnalyzer(
                self.modname,
                self.mod,
                builtins_scope=self.builtins_scope,
                mod_scope=mod_scope,
            )
            sa.push_scope(self.builtins_scope)
            sa.push_scope(mod_scope)
            yield sa

    def set_scopes(self, mod_scope: Scope, inter_scope: Scope) -> None:
        self.mod_scope = mod_scope
        self.inter_scope = inter_scope
        self.modframe.frameinfo = mod_scope.frameinfo
        self.funcframe.frameinfo = inter_scope.frameinfo

    # ==== implementation ====

    def new_compiler(self, sa: ScopeAnalyzer, frameinfo: FrameInfo) -> ASTCompiler:
        compiler = ASTCompiler(self.mod, scope_analyzer=sa)
        compiler.push_frameinfo(frameinfo)
        return compiler

    def analyze_in_interactive(self, sa: ScopeAnalyzer, node: ast.Node) -> None:
        sa.push_scope(self.inter_scope)
        try:
            sa.collect(node)
            sa.bind(node)
        finally:
            sa.pop_scope()

    def sync(self, sa: ScopeAnalyzer) -> None:
        """
        <ai>The analyzer works ahead of the frames: bring the frames up to date. Import
        the modules which are needed by the new code, and add the slots of the new
        names.</ai>
        """
        for modname in list(sa.implicit_imports):
            self.vm.import_(modname)
        for frame in (self.modframe, self.funcframe):
            for slot in frame.frameinfo._symbols:
                if slot not in frame.locals:
                    frame.reset_local(slot)

    @staticmethod
    def declared_name(decl: ast.Decl) -> str:
        if isinstance(decl, ast.Import):
            return decl.asname
        elif isinstance(decl, (ast.GlobalFuncDef, ast.GlobalGenericFuncDef)):
            return decl.funcdef.name
        elif isinstance(decl, (ast.GlobalClassDef, ast.GlobalGenericClassDef)):
            return decl.classdef.name
        elif isinstance(decl, ast.GlobalVarDef):
            return decl.vardef.name.value
        assert False, f"unknown decl: {decl}"

    @staticmethod
    def forget_name(scope: Scope, name: str) -> None:
        """
        <ai>Remove `name` from `scope`, so that a new definition can take its place. Call
        it only inside a transaction: it changes the scope. The new definition gets
        the same slot, so the functions which were compiled before see the new
        value.</ai>
        """
        sym = scope.symbols.get(name)
        if sym is not None and sym.storage != "decl-global":
            scope.remove(name)
            del scope.frameinfo._symbols[sym.slot_name]

    def exec_decls(self, decls: list[ast.Decl]) -> None:
        names = [self.declared_name(decl) for decl in decls]
        with self.transaction() as sa:
            for name in names:
                self.forget_name(self.mod_scope, name)
            # <ai>collect all the declarations before binding any of them, like
            # `ScopeAnalyzer.analyze` does.</ai>
            for decl in decls:
                sa.collect(decl)
            for decl in decls:
                sa.bind(decl)
                if isinstance(decl, ast.Import):
                    self.vm.import_(decl.ref.modname)
            compiler = self.new_compiler(sa, self.mod_scope.frameinfo)
            compiled = [compiler.compile_decl(decl) for decl in decls]
            self.sync(sa)
            for name in names:
                # <ai>the name may be defined already: we want a fresh slot for it.</ai>
                self.modframe.reset_local(self.mod_scope.symbols[name].slot_name)
            self.modframe.run_decls(compiled)

    def is_first_global_assign(self, stmt: ast.Stmt) -> bool:
        """
        <ai>Return True for `x = ...` if the user wrote `global x` earlier but `x` does
        not exist yet in the module.</ai>
        """
        if not isinstance(stmt, ast.Assign):
            return False
        if not isinstance(stmt.target, ast.SingleTarget):
            return False
        res = self.inter_scope.lookup(stmt.target.name.value)
        return res.has_global_decl and not res.found

    def exec_stmt(self, stmt: ast.Stmt) -> None:
        if self.is_first_global_assign(stmt):
            assert isinstance(stmt, ast.Assign)
            self.exec_first_global_assign(stmt)
            return

        with self.transaction() as sa:
            if isinstance(stmt, (ast.FuncDef, ast.ClassDef)):
                # <ai>only in a `run` cell: `def` and `class` are statements.</ai>
                self.forget_name(self.inter_scope, stmt.name)
            self.analyze_in_interactive(sa, stmt)
            frameinfo = self.inter_scope.frameinfo
            stmts = self.new_compiler(sa, frameinfo).compile_stmt(stmt)
            self.sync(sa)
            for s in stmts:
                if isinstance(s, (ast.FuncDef, ast.ClassDef)):
                    # <ai>the name may be defined already: we want a fresh slot.</ai>
                    self.funcframe.reset_local(s.sym.slot_name)
                if isinstance(s, ast.ClassDef):
                    self.funcframe.fwdecl_ClassDef(s)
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
        assert isinstance(stmt.target, ast.SingleTarget)
        name = stmt.target.name.value
        loc = stmt.target.name.loc
        with self.transaction() as sa:
            self.analyze_in_interactive(sa, stmt.value)
            frameinfo = self.inter_scope.frameinfo
            expr = self.new_compiler(sa, frameinfo).compile_expr(stmt.value)
            self.sync(sa)
            wam = self.funcframe.run(self.funcframe.eval_expr, expr)

            sa.create_new_local(
                stmt,
                name,
                "explicit",
                "var",
                "explicit",
                loc,
                loc,
                scope=self.mod_scope,
            )
            self.sync(sa)
            fqn = self.vm.get_unique_FQN(FQN(self.modname).join(name))
            w_cell = W_Cell(fqn, wam.w_val)
            self.modframe.declare_local(name, "red", wam.w_static_T, loc)
            self.vm.add_global(fqn, w_cell)
            self.modframe.store_local(name, w_cell)

    def attr_names(self, dotted: str) -> list[str]:
        """
        <ai>Return the names of the attributes of `dotted`, for tab completion. `dotted`
        is a name followed by attributes, like `math` or `p.pos`. It is evaluated in
        `_interactive`, and the names are the ones which `dir()` gives for its type and
        for its value, see `spy_dir_names`. Return an empty list if the evaluation
        fails.

        We evaluate only names and attributes. A call, which could have side effects,
        is never evaluated. Nothing is kept: the session is left as it was.</ai>
        """
        try:
            stmt = Parser(dotted, "<complete>").parse_single_stmt()
        except SPyError:
            return []
        if not (isinstance(stmt, ast.StmtExpr) and self.is_dotted_name(stmt.value)):
            return []
        try:
            with self.transaction(discard=True) as sa:
                self.analyze_in_interactive(sa, stmt.value)
                frameinfo = self.inter_scope.frameinfo
                expr = self.new_compiler(sa, frameinfo).compile_expr(stmt.value)
                self.sync(sa)
                wam = self.funcframe.eval_expr(expr)
                names = spy_dir_names(self.vm, wam.w_static_T, wam.w_val)
        except SPyError:
            return []
        return sorted(names)

    @staticmethod
    def is_dotted_name(expr: ast.Expr) -> bool:
        while isinstance(expr, ast.GetAttr):
            expr = expr.value
        return isinstance(expr, ast.Name)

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
