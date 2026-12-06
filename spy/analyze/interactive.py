"""
<ai>Incremental scope analysis for the REPL.

A normal `ScopeAnalyzer` analyzes a whole module in one go. At the REPL the module
grows one input at a time, so `InteractiveScopeAnalyzer` is kept alive for the whole
session and it analyzes one declaration or statement at a time.

It owns two scopes which never go away:

  - the module scope, which contains `def`, `class`, `import` and the globals;
  - the scope of the `_interactive` function, which contains the other names.
    See `spy.vm.interactiveframe`.</ai>
"""

from spy import ast
from spy.analyze.scope import NameKey, ScopeAnalyzer, _key_node
from spy.analyze.sym import FrameInfo, Scope, Symbol
from spy.location import Loc

INTERACTIVE = "_interactive"


class InteractiveScopeAnalyzer(ScopeAnalyzer):
    inter_scope: Scope

    def __init__(self, modname: str) -> None:
        mod = ast.Module(
            loc=Loc.fake(),
            stage="parsed",
            filename=f"<{modname}>",
            decls=[],
            docstring=None,
            scoping_rules="pythonic",
        )
        super().__init__(modname, mod)
        # <ai>the first two scopes stay on the stack for the whole session: all
        # the analysis methods below rely on it.</ai>
        self.push_scope(self.builtins_scope)
        self.push_scope(self.mod_scope)
        frameinfo = FrameInfo(f"{modname}::{INTERACTIVE}", "red", "function")
        self.inter_scope = self.new_Scope(
            INTERACTIVE, "red", "function", frameinfo=frameinfo
        )

    @property
    def inter_frameinfo(self) -> FrameInfo:
        return self.inter_scope.frameinfo

    # ==== public API ====

    def analyze_decl(self, decl: ast.Decl) -> None:
        """
        <ai>Analyze a declaration in the module scope. If the name was already
        defined, the new definition replaces the old one.</ai>
        """
        name = self.declared_name(decl)
        self.forget_module_name(name)
        self.collect(decl)
        self.bind(decl)

    def analyze_stmt(self, stmt: ast.Stmt) -> None:
        """
        <ai>Analyze a statement in the scope of the `_interactive` function.</ai>
        """
        self.push_scope(self.inter_scope)
        try:
            self.collect(stmt)
            self.bind(stmt)
        finally:
            self.pop_scope()

    def analyze_expr(self, expr: ast.Expr) -> None:
        """
        <ai>Analyze an expression in the scope of the `_interactive` function.</ai>
        """
        self.push_scope(self.inter_scope)
        try:
            self.collect(expr)
            self.bind(expr)
        finally:
            self.pop_scope()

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

    def declare_global_var(self, name: str, loc: Loc, node: ast.Node) -> Symbol:
        """
        <ai>Create a module-level `var` for `global x` followed by the first `x = ...`.</ai>
        """
        return self.create_new_local(
            node, name, "explicit", "var", "explicit", loc, loc, scope=self.mod_scope
        )

    def forget_module_name(self, name: str) -> None:
        """
        <ai>Remove `name` from the module scope. The slot name becomes free, so the new
        definition uses the same slot as the old one. The functions which were already
        compiled find the new value there, so redefinitions are visible to them.</ai>
        """
        sym = self.mod_scope.symbols.get(name)
        if sym is None:
            return
        self.mod_scope.remove(name)
        del self.mod_frameinfo._symbols[sym.slot_name]

    # ==== internals ====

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

    def resolve_read(self, key: NameKey, varname: str, use_loc: Loc) -> None:
        # <ai>A function can call another function which is defined later. To allow
        # it, a name which is not found inside a `def` becomes an implicit
        # forward declaration in the module scope. Calling the function before the
        # name is really defined gives an `UnboundLocalError`.</ai>
        res = self.scope.lookup(varname)
        in_def = (
            self.frameinfo.kind == "function"
            and self.frameinfo is not self.inter_frameinfo
        )
        if not res.found and in_def:
            self.create_new_local(
                _key_node(key),
                varname,
                "explicit",
                "const",
                "auto",
                use_loc,
                use_loc,
                scope=self.mod_scope,
                valid_from=0,
            )
        super().resolve_read(key, varname, use_loc)
