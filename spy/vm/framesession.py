"""
Running the statements typed by the user in a live frame.

`FrameSession` is the part of the REPL machinery which works on *one live frame and
its scope chain*: it knows nothing about modules and declarations. spdb uses it to run
`y = total + 1` in the frame which is selected in the traceback.

Each input is parsed alone and analyzed by a new `ScopeAnalyzer`, which works on copies
of the scopes of the frame and of its `FrameInfo`: the module and the enclosing
functions are never cloned, so they are never touched. If the input succeeds, the
copies replace the old scopes; if it fails they are dropped and the session stays as it
was. See `FrameSession.transaction`.

Known limitations:

  - new names are created with the rules of `pythonic` scoping, whatever the rules of
    the module of the frame are;
  - a new local goes to the nearest lift target (see `Scope.is_lift_target`): the
    function scope, or the body of a loop if the frame is stopped inside one;
  - an error rolls back the scopes and the locals, but not the side effects of the code
    which ran before it failed (e.g. a `print`, or an appended list).
"""

import copy
from contextlib import contextmanager
from typing import TYPE_CHECKING, Iterator, Optional, cast

from spy import ast
from spy.analyze.scope import ScopeAnalyzer
from spy.analyze.sym import Scope
from spy.astcompile import ASTCompiler
from spy.errors import SPyError
from spy.location import Loc
from spy.parser import Parser
from spy.util import record_src_in_linecache
from spy.vm.astframe import ASTFrame
from spy.vm.opspec import W_MetaArg

if TYPE_CHECKING:
    from spy.vm.vm import SPyVM


class FrameSession:
    """
    Run the statements typed by the user in the live frame `frame`.

    `scopes` are the scopes of the frame which the session may extend, from the
    function scope to the active block scope. `outer` is their parent: the module scope
    or the scope of an enclosing function. The scopes of the session are replaced by
    clones at each input: `scopes` always holds the current ones.
    """

    vm: "SPyVM"
    frame: ASTFrame
    modname: str
    name: str
    scopes: list[Scope]
    outer: Scope
    mod: ast.Module
    # [builtins, module, ..., outer]: they are never modified
    ancestors: list[Scope]

    def __init__(
        self,
        vm: "SPyVM",
        frame: ASTFrame,
        scopes: list[Scope],
        outer: Scope,
        modname: str,
        *,
        name: str = "spdb",
    ) -> None:
        """
        `name` is used to build the pseudo-filename of the inputs, which are put in
        `linecache` so that errors can show their lines.
        """
        assert scopes, "a session needs at least the scope of the function"
        self.vm = vm
        self.frame = frame
        self.modname = modname
        self.name = name
        self.scopes = list(scopes)
        self.outer = outer
        # this node is the key of the module scope in `ScopeAnalyzer.scopes`, and it
        # tells the analyzer to use the scoping rules of a function body.
        self.mod = ast.Module(
            loc=Loc.fake(),
            stage="parsed",
            filename=f"<{name}>",
            decls=[],
            docstring=None,
            scoping_rules="pythonic",
        )
        self.ancestors = []
        scope: Optional[Scope] = outer
        while scope is not None:
            self.ancestors.append(scope)
            scope = scope.parent
        self.ancestors.reverse()
        assert len(self.ancestors) >= 2 and self.ancestors[1].kind == "module"

    @classmethod
    def from_scope(
        cls,
        vm: "SPyVM",
        frame: ASTFrame,
        scope: Scope,
        modname: str,
        *,
        name: str = "spdb",
    ) -> "FrameSession":
        """
        Build a session from the scope which is active in `frame`, e.g.
        `TBEntry.scope`. A block scope shares the `FrameInfo` of its function: the
        scopes of the session are the ones of this chain which have the same
        `FrameInfo` as `scope`.
        """
        chain: list[Scope] = []
        cur: Optional[Scope] = scope
        while cur is not None and cur.frameinfo is scope.frameinfo:
            chain.append(cur)
            cur = cur.parent
        if cur is None:
            raise SPyError("W_WIP", "spdb: cannot find the outer scope of the frame")
        chain.reverse()
        return cls(vm, frame, chain, cur, modname, name=name)

    # ==== public API ====

    def run(self, src: str, *, discard: bool = False) -> Optional[W_MetaArg]:
        """
        Parse and execute the source typed by the user. It can contain more than one
        statement and it is one transaction: if a statement fails, the scopes and the
        locals are restored to what they were before the call. If the last statement
        is an expression, return its value. Raise `SPyError` if something goes wrong.

        With `discard=True` the state is restored also if the input succeeds: this is
        how an expression is evaluated without leaving a trace.
        """
        filename = record_src_in_linecache(src, name=self.name)
        # "run": every statement is a `Stmt`, including `def` and `class`
        stmts = cast(list[ast.Stmt], Parser(src, filename).parse_interactive("run"))
        if not stmts:
            return None
        with self.transaction(discard=discard) as sa:
            compiler = ASTCompiler(self.mod, scope_analyzer=sa)
            compiler.push_frameinfo(self.frame.frameinfo)
            compiled: list[ast.Stmt] = []
            for stmt in stmts:
                sa.collect(stmt)  # declare the new names
                sa.bind(stmt)  # resolve the names used
                compiled += compiler.compile_stmt(stmt)
            self.sync(sa)
            block = ast.Block(loc=stmts[0].loc, body=compiled, scope=self.scopes[-1])
            return self.frame.run_interactive(block)

    # ==== transactions ====

    @contextmanager
    def rollback_on_error(self, *, always: bool = False) -> Iterator[None]:
        """
        If the block raises, put back the scopes, the `FrameInfo` and the locals of the
        frame, as they were when the block started.

        We do not undo the side effects of the code which ran (e.g. `print`, or a new
        value for an object which already existed).

        With `always=True` the state is restored also if the block succeeds.
        """
        frame = self.frame
        saved_scopes = list(self.scopes)
        # the identity of the dict must be kept: it is the closure of the functions
        # defined in the frame
        locals_ = frame.locals
        saved_locals = {name: copy.copy(lv) for name, lv in locals_.items()}

        def restore() -> None:
            self.set_scopes(saved_scopes)
            frame.locals = locals_
            locals_.clear()
            locals_.update(saved_locals)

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
        Give a new analyzer which works on copies of the scopes of the function and of
        its blocks (and on a copy of their `FrameInfo`), which the frame uses while the
        block runs, because it must know the new names. `outer` and its ancestors are
        shared. If the block raises, everything is rolled back, see
        `rollback_on_error`. With `discard=True` it is rolled back also if the block
        succeeds.
        """
        with self.rollback_on_error(always=discard):
            frameinfo = self.scopes[0].frameinfo.copy()
            parent = self.outer
            clones: list[Scope] = []
            for scope in self.scopes:  # function scope first
                parent = scope.clone(parent, {}, frameinfo=frameinfo)
                clones.append(parent)
            self.set_scopes(clones)
            builtins_scope, mod_scope = self.ancestors[0], self.ancestors[1]
            sa = ScopeAnalyzer(
                self.modname,
                self.mod,
                builtins_scope=builtins_scope,
                mod_scope=mod_scope,
            )
            for scope in self.ancestors:  # builtins first
                sa.push_scope(scope)
            for scope in clones:
                sa.push_scope(scope)
            yield sa

    def set_scopes(self, scopes: list[Scope]) -> None:
        self.scopes = scopes
        self.frame.frameinfo = scopes[0].frameinfo

    def sync(self, sa: ScopeAnalyzer) -> None:
        """
        The analyzer works ahead of the frame: bring the frame up to date. Import the
        modules which are needed by the new code, and add the slots of the new names.
        """
        for modname in list(sa.implicit_imports):
            self.vm.import_(modname)
        frame = self.frame
        for slot in frame.frameinfo._symbols:
            if slot not in frame.locals:
                frame.reset_local(slot)
