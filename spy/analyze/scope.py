from typing import Optional

from spy import ast
from spy.analyze.sym import (
    Color,
    DeclOrigin,
    FrameInfo,
    ImportRef,
    Scope,
    ScopeKind,
    Symbol,
    VarKind,
    VarKindOrigin,
    VarStorage,
)
from spy.errors import SPyError
from spy.location import Loc
from spy.textbuilder import ColorFormatter, TextBuilder

# The ultimate goal of ScopeAnalyzer is to bind names to Symbols.

# A name is something as it's written by the user, a Symbol is the compiler
# representation. Because of lexical scoping, the same name binds to different Symbols,
# depending on where it is located in the source code. Trivial example:
#
#     const x = 1
#     print(x)  # binds to the outer x
#     if cond:
#         const x = 2
#         print(x)  # binds to the inner x
#
# Ultimately, ScopeAnalyzer maintains a mapping between NameKey and Resolution:
#
#   - NameKey identifies a name in the source code; it can be a bare ast.Name, or a pair
#     (ast.Node, tag)
#
#   - Resolution is usually a Symbol, but can be a SPyError in case we cannot find the
#     binding for it.
#
# The form (ast.Node, tag) is needed because some nodes can introduce/refer to multiple
# names. For example, take `for i in it`. The node ast.For introduces two names:
#
#   - the target `i`
#   - the temporary `_$iter` which holds the result of `iter(it)`

NameKey = ast.Name | tuple[ast.Node, str]

# What a node resolves to during the bind pass: a real Symbol, or a lazy static
# error (poison) that astcompile turns into an ast.PoisonExpr.
Resolution = Symbol | SPyError


# FrameInfo and Scope are similar but conceptually different:
#
#   - `Scope` are created during the collect pass of ScopeAnalyzer, they are nested and
#     they correspond to a lexical scope (including e.g. blocks).
#
#   - `FrameInfo` is a runtime concept: it's a flat per-function namespace, which
#     contains its local variables
#
# A FrameInfo is more or less a flattened version of the hierarchy of nested scopes
# rooted in a FuncDef.

# Key used to look up Scopes in ScopeAnalyzer.scopes
# Usually a single node (ast.Module, ast.FuncDef, ...); the tuple case is for
# nodes with multiple blocks, like `(ast.If, "then")` and `(ast.If, "else")`.
ScopeKey = ast.Node | tuple[ast.Node, str]


def _key_node(key: NameKey) -> ast.Node:
    """
    Return the node which carries the binding referenced by `key`.
    """
    return key if isinstance(key, ast.Node) else key[0]


class ScopeAnalyzer:
    """
    Visit the given AST Module and determine the scope of each name.

    See docs/src/reference/scoping.md for the full scoping rules.

    The analyzer operates in two passes:

      1. collect: walk all statements that introduce new names (VarDef, FuncDef,
         Import, etc.) and add a Symbol to the current Scope.  After this pass,
         every Scope contains the names directly defined in it (sym.frame_depth == 0)
         and is read-only.

         During this pass we also create a FrameInfo for each FuncDef and other nodes
         with a runtime frame, and we fill it with its locals.

      2. bind: visit all nodes which need a name lookup (e.g. ast.Name), and bind
         each occurrence to the corresponding Symbol.

     Both passes maintain a stack of lexical scopes (scope_stack), one entry per
     block/function/module.  Each Scope points to the currently active `.frameinfo`.
    """

    mod: ast.Module
    scope_stack: list[Scope]
    scopes: dict[ScopeKey, Scope]  # which Scope corresponds to a given node?

    # == Collect and declaration sequence ==
    #
    # To detect "use before declaration", we must memoize in which order we collected
    # the nodes and when a certain declaration start to be visible: self.collect()
    # assign a monotoic "seq" number to all visited nodes, and create_new_local stores
    # the "current seq" to remember when it was created. Then later, the bind step
    # checks that the usage happens after the declaration.
    seq: dict[ast.Node, int]  # seq number for each node
    cur_seq: int
    valid_from: dict[Symbol, int]  # seq number after Sym is valid

    _resolutions: dict[NameKey, tuple[Scope, Resolution]]

    # modules implicitly imported by `mod` (e.g. `_list` for a list literal)
    implicit_imports: set[str]

    def __init__(
        self,
        modname: str,
        mod: ast.Module,
        *,
        builtins_scope: Optional[Scope] = None,
        mod_scope: Optional[Scope] = None,
    ) -> None:
        """
        <ai>Normally the analyzer creates the builtins and module scopes by itself.
        The REPL analyzes a module which grows one input at a time: it passes the
        scopes which it got from the previous inputs, see `InteractiveFrame`. Both
        arguments must be given together, and `mod_scope.parent` must be
        `builtins_scope`.</ai>
        """
        self.mod = mod
        self.scope_stack = []
        self.scopes = {}

        # build the [builtins, module] initial scope stack
        if mod_scope is None:
            assert builtins_scope is None
            self.builtins_scope = Scope.from_builtins()
            mod_frameinfo = FrameInfo(modname, "blue", "module")
            mod_scope = Scope(
                modname,
                "blue",
                "module",
                frameinfo=mod_frameinfo,
                parent=self.builtins_scope,
            )
        else:
            assert builtins_scope is not None
            assert mod_scope.parent is builtins_scope
            self.builtins_scope = builtins_scope

        self.scopes[mod] = mod_scope
        self.seq = {}
        self.valid_from = {}
        self.cur_seq = 0
        self._resolutions = {}
        self.implicit_imports = set()

    # ===============
    # public API
    # ================

    def analyze(self) -> None:
        self.push_scope(self.builtins_scope)
        self.push_scope(self.mod_scope)

        # ------- collect pass -------
        assert len(self.scope_stack) == 2  # [builtins, module]
        for decl in self.mod.decls:
            self.collect(decl)

        # ------ bind pass -----
        assert len(self.scope_stack) == 2  # [builtins, module]
        for decl in self.mod.decls:
            self.bind(decl)
        assert len(self.scope_stack) == 2

    def pp(self) -> None:
        print(self.dump(use_colors=True, show_seq=False))
        ## print()
        ## self.pp_seq()

    def pp_seq(self) -> None:
        """
        Debug dump of `self.seq`.
        """
        print("=== seq (node -> seq) ===")
        for node, seq in sorted(self.seq.items(), key=lambda kv: kv[1]):
            src = node.loc.get_src()
            if "\n" in src:
                src = src.splitlines()[0] + " ..."
            print(f"{seq:4d}  {node.__class__.__name__:<15}  {src}")

    def dump(
        self, *frame_names: str, use_colors: bool = False, show_seq: bool = False
    ) -> str:
        """
        Return a compact, human-readable dump of the computed frameinfos and the
        lexical scope nesting, including how each name resolves during the bind
        pass.

        If `frame_names` is given, dump only the listed frames (by frameinfo
        name, e.g. "test::foo"); otherwise dump all of them.

        If `show_seq` is True, also show each symbol's `valid_from` seq.
        """
        b = TextBuilder(use_colors=use_colors)
        color = ColorFormatter(use_colors=use_colors)

        # Group the resolved occurrences (bind pass) by the scope they occurred in.
        # For poison (SPyError) resolutions there is no Symbol, so the display name
        # is taken from the node's source text.
        uses_by_scope: dict[Scope, list[tuple[str, Resolution]]] = {}
        for key, (scope, res) in self._resolutions.items():
            src_name = (
                res.src_name
                if isinstance(res, Symbol)
                else _key_node(key).loc.get_src()
            )
            uses_by_scope.setdefault(scope, []).append((src_name, res))

        def scope_is_empty(scope: Scope) -> bool:
            if uses_by_scope.get(scope):
                return False
            return all(scope_is_empty(child) for child in scope.children)

        def dump_frameinfo(frameinfo: FrameInfo) -> None:
            b.wl(f"frameinfo {frameinfo.name} ({frameinfo.kind}):")
            with b.indent():
                for slot_name, sym in frameinfo._symbols.items():
                    key = color.set(self._varkind_color(sym), slot_name)
                    line = f"{key}: {self._fmt_sym(sym)}"
                    if show_seq:
                        line += f"  [valid_from={self.valid_from.get(sym)}]"
                    b.wl(line)

        # `frames` are the enclosing runtime frames, innermost first: frames[0] is
        # the current frame, frames[1] the parent frame, etc.  A name resolved
        # with sym.frame_depth == N lives in frames[N].
        def dump_scope(scope: Scope, frames: list[FrameInfo]) -> None:
            b.wl(f"scope {scope.short_name}:")
            with b.indent():
                # scope modifiers like `global x`
                for sym in scope.symbols.values():
                    if sym.storage == "decl-global":
                        b.wl(color.set("red", f"global {sym.src_name}"))
                # names USED in this scope (resolved during the bind pass)
                seen: set[str] = set()
                for src_name, res in uses_by_scope.get(scope, []):
                    if src_name in seen:
                        continue
                    seen.add(src_name)
                    b.wl(self._fmt_resolution(src_name, res, frames, color))
                # descend only into scopes belonging to the same runtime frame;
                # nested function scopes are dumped in their own frameinfo section.
                for child in scope.children:
                    if child.frameinfo is not scope.frameinfo:
                        continue
                    if child.kind == "block" and scope_is_empty(child):
                        continue
                    dump_scope(child, frames)

        # frame-owning scopes (module + FuncDefs) in collection order; block
        # scopes are dumped recursively by dump_scope, not as top-level frames.
        owners = [
            s for s in self.scopes.values() if s.kind in ("module", "function", "class")
        ]
        if frame_names:
            owners = [s for s in owners if s.frameinfo.name in frame_names]

        # for each runtime frame, dump its frameinfo and its lexical scopes
        for i, owner in enumerate(owners):
            if i > 0:
                b.wl()
            dump_frameinfo(owner.frameinfo)
            b.wl()
            # the frame chain, innermost first: this owner then its enclosing frames
            frames = self._enclosing_frames(owner)
            with b.indent():
                dump_scope(owner, frames)
        return b.build()

    def _varkind_color(self, sym: Symbol) -> str:
        # match scope.py's pp_symbols: const is blue, var is red
        return "blue" if sym.varkind == "const" else "red"

    def _fmt_sym(self, sym: Symbol) -> str:
        s = f'Symbol("{sym.src_name}", "{sym.varkind}", "{sym.varkind_origin}")'
        if sym.storage == "cell":
            s += " [cell]"
        return s + self._fmt_impref(sym)

    def _fmt_resolution(
        self,
        src_name: str,
        res: "Resolution",
        frames: list[FrameInfo],
        color: ColorFormatter,
    ) -> str:
        if isinstance(res, SPyError):
            errname = res.etype.removeprefix("W_")
            return color.set("yellow", f"{src_name} -> {errname}")
        sym = res
        name = color.set(self._varkind_color(sym), src_name)
        if sym.frame_depth > 0:
            # the name is resolved in an outer frame: show which one, and how many
            # frame boundaries away it is
            frame = frames[sym.frame_depth]
            s = f"{name} -> {sym.slot_name} @ {frame.name} (depth={sym.frame_depth})"
        else:
            s = f"{name} -> {sym.slot_name}"
        return s + self._fmt_impref(sym)

    def _enclosing_frames(self, scope: Scope) -> list[FrameInfo]:
        """
        The chain of runtime frames enclosing (and including) `scope`, innermost
        first: the scope's own frame, then its parent frame, etc.  Block scopes
        share their enclosing frame, so only function/module scopes are kept.
        """
        result = []
        s: Optional[Scope] = scope
        while s is not None:
            if s.kind in ("function", "module", "class"):
                result.append(s.frameinfo)
            s = s.parent
        return result

    def _fmt_impref(self, sym: Symbol) -> str:
        if sym.impref is None:
            return ""
        return f" => {sym.impref}"

    @property
    def mod_scope(self) -> Scope:
        return self.scopes[self.mod]

    @property
    def mod_frameinfo(self) -> FrameInfo:
        return self.by_module()

    def by_module(self) -> FrameInfo:
        return self.get_frameinfo(self.mod)

    def get_frameinfo(self, node: ast.Node) -> FrameInfo:
        return self.scopes[node].frameinfo

    def get_resolution(self, key: NameKey) -> Resolution:
        """
        Return what `key` resolved to: a real Symbol or a lazy poison (SPyError).
        """
        scope, res = self._resolutions[key]
        return res

    def get_resolved_sym(self, key: NameKey) -> Symbol:
        """
        Return the Symbol that `key` resolved to.
        """
        res = self.get_resolution(key)
        assert isinstance(res, Symbol)
        return res

    def get_resolved_sym_maybe(self, key: NameKey) -> Optional[Symbol]:
        if key in self._resolutions:
            scope, res = self._resolutions[key]
            if isinstance(res, Symbol):
                return res
        return None

    def get_poison_error_maybe(self, key: NameKey) -> Optional[SPyError]:
        if key in self._resolutions:
            scope, res = self._resolutions[key]
            if isinstance(res, SPyError):
                return res
        return None

    def bind_synthetic_node(self, key: NameKey, scope: Scope, res: Resolution) -> None:
        """
        This is exactly like set_binding, but it's a public API which can be used by
        astcompiler to bind the node it synthethizes (e.g. when desugaring a For)
        """
        self.set_binding(key, scope, res)

    def get_resolved_scope(self, key: NameKey) -> Scope:
        """
        Return the lexical Scope in which `key` was resolved.
        """
        scope, res = self._resolutions[key]
        return scope

    # =====

    def new_Scope(
        self,
        name: str,
        color: Color,
        kind: ScopeKind,
        *,
        frameinfo: Optional[FrameInfo] = None,
    ) -> Scope:
        """
        Create a new Scope nested inside the current one.

        `frameinfo` is the runtime frame the scope belongs to; it defaults to the
        enclosing frame. Function scopes pass their own freshly-created frameinfo.
        """
        parent = self.scope_stack[-1]
        if frameinfo is None:
            frameinfo = self.frameinfo
        return Scope(
            f"{parent.name}::{name}", color, kind, frameinfo=frameinfo, parent=parent
        )

    def push_scope(self, scope: Scope) -> None:
        self.scope_stack.append(scope)

    def pop_scope(self) -> Scope:
        return self.scope_stack.pop()

    @property
    def scope(self) -> Scope:
        """
        Return the currently active lexical scope.
        """
        return self.scope_stack[-1]

    @property
    def frameinfo(self) -> FrameInfo:
        """
        Return the currently active FrameInfo
        """
        return self.scope.frameinfo

    # ====
    # collect pass

    def create_new_local(
        self,
        node: ast.Node,
        name: str,
        decl_origin: DeclOrigin,
        varkind: VarKind,
        varkind_origin: VarKindOrigin,
        loc: Loc,
        type_loc: Loc,
        *,
        impref: Optional[ImportRef] = None,
        scope: Optional[Scope] = None,
        valid_from: Optional[int] = None,
    ) -> Symbol:
        """
        Add a name definition to the given scope and its frame (frame_depth 0).

        By default, `scope` is `self.scope`. It differs only in case of implicit
        declarations which happens inside `if` blocks, which are lifted to their
        encloding scope, see [py.scope-lifting].

        `valid_from` controls when the name starts to be visible for the
        [decl.use-before] check; by default it's the current seq (the textual
        position). `valid_from=0` means "always valid", i.e. visible from the
        beginning of the scope.
        """
        if scope is None:
            scope = self.scope
        frameinfo = scope.frameinfo
        existing_sym = scope.symbols.get(name)
        if existing_sym:
            if existing_sym.storage == "decl-global":
                # rule 1: `global x` then a local decl of `x` in the same scope
                msg = f"variable `{name}` is already declared as global"
                err = SPyError("W_ScopeError", msg)
                err.add("error", "this is the new declaration", loc)
                err.add("note", f"`{name}` was declared global here", existing_sym.loc)
                raise err
            if existing_sym.storage == "decl-cannot-lift":
                # we found a decl-cannot-lift: this is not a real symbol, its only goal
                # is to prevent to place an implicit decl in this scope. We can safely
                # replace it with OUR own symbol, which will also prevent new implicit
                # decl in this scope.
                scope.remove(name)
                existing_sym = None
        if existing_sym:
            msg = f"variable `{name}` already declared"
            err = SPyError("W_ScopeError", msg)
            err.add("error", "this is the new declaration", loc)
            err.add("note", "this is the previous declaration", existing_sym.loc)
            raise err

        storage: VarStorage
        if scope.kind == "module" and varkind == "var":
            storage = "cell"
        else:
            storage = "direct"

        new_sym = Symbol(
            name,
            varkind,
            varkind_origin,
            storage,
            decl_origin=decl_origin,
            slot_name=frameinfo.get_fresh_slot(name),
            loc=loc,
            type_loc=type_loc,
            impref=impref,
            frame_depth=0,
        )
        scope.add(new_sym)
        frameinfo.add(new_sym)
        if valid_from is None:
            valid_from = self.cur_seq + 1  # remember when it was created
        self.valid_from[new_sym] = valid_from
        return new_sym

    def create_new_temp_local(
        self, node: ast.Node, basename: str, varkind: VarKind
    ) -> Symbol:
        """
        Create a new temporary local variable.  Find an unique name based on basename.
        """
        n = 0
        while (name := f"{basename}${n}") in self.scope.symbols:
            n += 1
        loc = node.loc.replace(colorize=False)
        sym = self.create_new_local(node, name, "explicit", varkind, "auto", loc, loc)
        self.set_binding((node, basename), self.scope, sym)
        return sym

    def collect(self, node: ast.Node) -> None:
        # like ast.Node.visit(), but keeps track of seq numbers
        self.seq[node] = self.cur_seq = len(self.seq)
        methname = f"collect_{node.__class__.__name__}"
        meth = getattr(self, methname, None)
        if meth is not None:
            meth(node)
        else:
            for child in node.get_children():
                self.collect(child)

    def collect_Import(self, imp: ast.Import) -> None:
        self.create_new_local(
            imp,
            imp.asname,
            "explicit",
            "const",
            "auto",
            imp.loc,
            imp.loc,
            impref=imp.ref,
        )

    def collect_GlobalFuncDef(self, decl: ast.GlobalFuncDef) -> None:
        self.collect_FuncDef(decl.funcdef)

    def collect_GlobalClassDef(self, decl: ast.GlobalClassDef) -> None:
        self.collect_ClassDef(decl.classdef)

    def collect_GlobalGenericFuncDef(self, decl: ast.GlobalGenericFuncDef) -> None:
        self.collect_GenericFuncDef(decl.funcdef)

    def collect_GlobalGenericClassDef(self, decl: ast.GlobalGenericClassDef) -> None:
        self.collect_GenericClassDef(decl.classdef)

    def collect_GenericFuncDef(self, gfuncdef: ast.GenericFuncDef) -> None:
        self._collect_generic(gfuncdef, gfuncdef.name, gfuncdef.args, gfuncdef.inner)

    def collect_GenericClassDef(self, gclassdef: ast.GenericClassDef) -> None:
        self._collect_generic(
            gclassdef, gclassdef.name, gclassdef.args, gclassdef.inner
        )

    def _collect_generic(
        self,
        node: ast.Node,
        name: str,
        args: list[ast.FuncArg],
        inner: ast.Stmt,
    ) -> None:
        # A GenericFuncDef/GenericClassDef is essentially a blue function:
        # def add[T](x: T, y: T) -> T:
        #     ...
        #
        # is equivalent to:
        # @blue
        # def add(T):
        #     def __impl(x: T, y: T) -> T:
        #         ...
        #     return __impl
        #
        # For scope analysis, we need to:
        #     1. collect/bind the name "add" in the outer scope
        #     2. push a scope/frameinfo for the blue function
        #     3. collect/bind the generic arguments ("T")
        #     4. collect/bind the inner funcdef/classdef

        # (1) collect the name of the generic function/class
        loc = inner.loc
        self.create_new_local(node, name, "explicit", "const", "funcdef", loc, loc)

        # (2) push the blue scope/frameinfo; see also collect_FuncDef
        frame_name = f"{self.frameinfo.name}::{name}"
        frameinfo = FrameInfo(frame_name, "blue", "function")
        inner_scope = self.new_Scope(name, "blue", "function", frameinfo=frameinfo)
        self.push_scope(inner_scope)
        self.scopes[node] = inner_scope

        # (3) collect the generic arguments and @return special var
        for arg in args:
            self.create_new_local(
                arg, arg.name, "explicit", "const", "blue-param", arg.loc, arg.type.loc
            )
        self.create_new_local(node, "@return", "explicit", "var", "auto", loc, loc)

        # (4) collect the inner funcdef/classdef
        self.collect(inner)
        self.pop_scope()

    def collect_GlobalVarDef(self, decl: ast.GlobalVarDef) -> None:
        vardef = decl.vardef
        varname = vardef.name.value
        decl_origin: DeclOrigin = "explicit"
        if vardef.kind is None:
            # bare `x: T` at module level is an implicit const
            varkind: VarKind = "const"
            varkind_origin: VarKindOrigin = "global-const"
        else:
            varkind = vardef.kind
            varkind_origin = "explicit"

        # FIRST we collect the initializer, THEN we create the var. E.g. in:
        #     var x = x + 1
        # the "x" on the right triggers [decl.use-before]
        if vardef.value is not None:
            self.collect(vardef.value)
        self.create_new_local(
            decl,
            varname,
            decl_origin,
            varkind,
            varkind_origin,
            decl.loc,
            vardef.type.loc,
        )

    def collect_ClassDef(self, classdef: ast.ClassDef) -> None:
        # collect the class name in the outer scope. Note that the name if valid_from=0,
        # because it's an implicit forward declaration.
        self.create_new_local(
            classdef,
            classdef.name,
            "explicit",
            "const",
            "classdef",
            classdef.loc,
            classdef.loc,
            valid_from=0,
        )

        # the class body is its own frame (a "class" scope with its own frameinfo);
        # methods defined inside become nested funcdefs `test::P::get`.
        frame_name = f"{self.frameinfo.name}::{classdef.name}"
        frameinfo = FrameInfo(frame_name, "blue", "class")
        inner_scope = self.new_Scope(
            classdef.name, "blue", "class", frameinfo=frameinfo
        )
        self.push_scope(inner_scope)
        self.scopes[classdef] = inner_scope
        classdef.body.scope = inner_scope
        for stmt in classdef.body.body:
            self.collect(stmt)
        self.pop_scope()

    def collect_FuncDef(self, funcdef: ast.FuncDef) -> None:
        # A `def` is an implicit declaration
        protoloc = funcdef.prototype_loc
        self.assign_or_declare_maybe(funcdef, funcdef.name, "funcdef", protoloc)

        scope_color = funcdef.color
        if scope_color == "red":
            argkind: VarKind = "var"
            argkind_origin: VarKindOrigin = "red-param"
        else:
            # [py.blue-params]: blue function arguments are const.
            argkind = "const"
            argkind_origin = "blue-param"

        frame_name = f"{self.frameinfo.name}::{funcdef.name}"
        frameinfo = FrameInfo(frame_name, scope_color, "function")
        inner_scope = self.new_Scope(
            funcdef.name, scope_color, "function", frameinfo=frameinfo
        )
        self.push_scope(inner_scope)
        self.scopes[funcdef] = inner_scope
        funcdef.body.scope = inner_scope

        for arg in funcdef.args:
            self.create_new_local(
                arg,
                arg.name,
                "explicit",
                argkind,
                argkind_origin,
                arg.loc,
                arg.type.loc,
            )

        ret_sym = self.create_new_local(
            funcdef.return_type,
            "@return",
            "explicit",
            "var",
            "auto",
            funcdef.return_type.loc,
            funcdef.return_type.loc,
        )

        for stmt in funcdef.body.body:
            self.collect(stmt)

        self.pop_scope()

    def collect_If(self, ifstmt: ast.If) -> None:
        self.collect(ifstmt.test)
        then_scope = self.new_Scope("if.then", self.scope.color, "block")
        self.push_scope(then_scope)
        ifstmt.then.scope = then_scope
        for stmt in ifstmt.then.body:
            self.collect(stmt)
        self.pop_scope()
        else_scope = self.new_Scope("if.else", self.scope.color, "block")
        self.push_scope(else_scope)
        ifstmt.else_.scope = else_scope
        for stmt in ifstmt.else_.body:
            self.collect(stmt)
        self.pop_scope()
        self.scopes[ifstmt, "then"] = then_scope
        self.scopes[ifstmt, "else"] = else_scope

    def collect_For(self, forstmt: ast.For) -> None:
        # The iterator (`X`) is evaluated in the enclosing scope.
        self.collect(forstmt.iter)

        # `[scope.block]`: the loop body is its own block scope.
        body_scope = self.new_Scope("for.body", self.scope.color, "block")

        # `[scope.loop-target]`: the target `i` is a block-local of the loop body.
        # `[scope.loop-target-declare]`: unless a binding of the same name already
        # exists in an enclosing scope, in which case the loop reuses it (the
        # target is an ordinary assignment) so it outlives the loop.
        self.push_scope(body_scope)
        forstmt.body.scope = body_scope
        target = forstmt.target
        res = self.scope.lookup(target.value)
        if not res.has_global_decl and not (res.found and res.frame_depth == 0):
            self.create_new_local(
                target,
                target.value,
                "explicit",
                "var",
                "loop-target",
                target.loc,
                forstmt.iter.loc,
            )
        for stmt in forstmt.body.body:
            self.collect(stmt)
        self.pop_scope()
        self.scopes[forstmt, "body"] = body_scope

    def collect_ForUnroll(self, forstmt: ast.ForUnroll) -> None:
        self.collect(forstmt.iter)
        body_scope = self.new_Scope("for.body", self.scope.color, "block")
        self.push_scope(body_scope)
        forstmt.body.scope = body_scope
        # Unlike a normal `for`, the target is always a fresh block-local `const`,
        # even if the same name exists in an enclosing scope: each unrolled copy of
        # the body sees it as a blue constant, so it can neither be reassigned nor
        # outlive the loop.
        target = forstmt.target
        self.create_new_local(
            target,
            target.value,
            "explicit",
            "const",
            "loop-target",
            target.loc,
            forstmt.iter.loc,
        )
        for stmt in forstmt.body.body:
            self.collect(stmt)
        self.pop_scope()
        self.scopes[forstmt, "body"] = body_scope

    def collect_While(self, whilestmt: ast.While) -> None:
        # The condition is evaluated in the enclosing scope.
        self.collect(whilestmt.test)
        # `[scope.block]`: the loop body is its own block scope (a lift target, so
        # implicit declarations inside the loop outlive one iteration).
        body_scope = self.new_Scope("while.body", self.scope.color, "block")
        self.push_scope(body_scope)
        whilestmt.body.scope = body_scope
        for stmt in whilestmt.body.body:
            self.collect(stmt)
        self.pop_scope()
        self.scopes[whilestmt, "body"] = body_scope

    def collect_VarDef(self, vardef: ast.VarDef) -> None:
        varname = vardef.name.value
        decl_origin: DeclOrigin = "explicit"
        varkind_optional = vardef.kind
        if varkind_optional is None:
            # bare `x: T` inside a function body - not valid in strict mode,
            # but we still need to handle it gracefully during collect; the
            # runtime/checker will reject it later.
            varkind: VarKind = "const"
            varkind_origin: VarKindOrigin = "auto"
        else:
            varkind = varkind_optional
            varkind_origin = "explicit"

        # collect the initializer BEFORE declaring the name. E.g.:
        #     var x = x + 1
        # triggers [decl.use-before]
        if vardef.value is not None:
            self.collect(vardef.value)

        # [py.scope-lifting-mixing-error]: it is an error to mix an implicit and an
        # explicit declaration for the same name:
        #     if cond:
        #         const x = 1
        #         y = 1
        #     else:
        #         x = 2
        #         const y = 2
        #
        # In this example, "const x = 1" would shadow the implicitly lifted "x = 2", and
        # "const y = 2" would shadow the implicitly lifted "y = 1".
        #
        # To detect the mixing, we do two things:
        #   1. if the explicit decl shadows an `implicit` symbol, then it's an
        #      error. This catches the `y` case above.
        #
        #   2. if we encounter an explicit decl, we also put a `decl-cannot-lift` marker
        #      in the lift_target scope: this will cause an error if later we try to
        #      lift a symbol there. This catches the `x` case above.
        lift_target = self.get_lift_target()
        if lift_target is not self.scope:
            # we might need to do actual lifting
            sym = lift_target.symbols.get(varname)
            if sym is None:
                # (2): place the decl-cannot-lift marker in the lift_target scope
                marker = Symbol(
                    varname,
                    "const",
                    "explicit",
                    "decl-cannot-lift",
                    slot_name=varname,
                    loc=vardef.loc,
                    type_loc=vardef.type.loc,
                    frame_depth=0,
                )
                lift_target.add(marker)
            elif sym.decl_origin == "implicit":
                # (1): we detected the mixing
                self.report_mixed_declarations(varname, vardef.loc, sym.loc)

        self.create_new_local(
            vardef,
            varname,
            decl_origin,
            varkind,
            varkind_origin,
            vardef.loc,
            vardef.type.loc,
        )

    def collect_children(self, node: ast.Node) -> None:
        for child in node.get_children():
            self.collect(child)

    def collect_List(self, lst: ast.List) -> None:
        self.implicit_imports.add("_list")
        self.collect_children(lst)

    def collect_Tuple(self, tup: ast.Tuple) -> None:
        self.implicit_imports.add("_tuple")
        self.collect_children(tup)

    def collect_Dict(self, d: ast.Dict) -> None:
        self.implicit_imports.add("_dict")
        self.collect_children(d)

    def collect_Slice(self, slc: ast.Slice) -> None:
        self.implicit_imports.add("_slice")
        self.collect_children(slc)

    def collect_JoinedStr(self, fstring: ast.JoinedStr) -> None:
        self.implicit_imports.add("_fstring")
        self.collect_children(fstring)

    def collect_Assign(self, assign: ast.Assign) -> None:
        # FIRST collect the value, THEN (maybe) declare the target, like in VarDef.
        self.collect(assign.value)
        if isinstance(assign.target, ast.UnpackTarget):
            self.implicit_imports.add("_tuple")
        if self.mod.scoping_rules == "pythonic":
            # [py.implicit-decl]: in pythonic_scoping, an assignment might be an
            # implicit declaration
            for tgt in assign.target.flatten():
                self.assign_or_declare_maybe(tgt, tgt.value, "auto", tgt.loc)

    def collect_AssignExpr(self, assignexpr: ast.AssignExpr) -> None:
        # [py.walrus]: a walrus `x := E` implicitly declares `x`.
        self.collect(assignexpr.value)
        if self.mod.scoping_rules == "pythonic":
            tgt = assignexpr.target
            self.assign_or_declare_maybe(tgt, tgt.value, "auto", tgt.loc)

    def get_lift_target(self) -> Scope:
        """
        [py.scope-lifting]: find the nearest lift target at or above the current
        scope.  Implicit declarations bind here.
        """
        scope = self.scope
        while not scope.is_lift_target:
            assert scope.parent is not None
            scope = scope.parent
        return scope

    def assign_or_declare_maybe(
        self,
        node: ast.Node,
        varname: str,
        varkind_origin: VarKindOrigin,
        loc: Loc,
    ) -> None:
        # Reassign an existing name, or implicitly declare
        res = self.scope.lookup(varname)
        if res.has_global_decl:
            # [global.write]: if there is `global x`, it's NOT an implicit decl
            return
        if res.found and res.frame_depth == 0:
            # the name is already present in the current frame: reassign it
            assert res.scope is not None and res.sym is not None
            if res.sym.varkind == "const" and res.sym.varkind_origin == "auto":
                # [py.constness]: a second assignment makes an implicit const a var
                self.promote_const_to_var(res.scope, res.sym)
        else:
            # first assignment: this is an implicit declaration. The declaration happens
            # in the lift_target scope, UNLESS we find an `decl-cannot-lift` marker, see
            # also collect_VarDef
            lift_target = self.get_lift_target()
            marker = lift_target.symbols.get(varname)
            if marker is not None and marker.storage == "decl-cannot-lift":
                self.report_mixed_declarations(varname, marker.loc, loc)

            self.create_new_local(
                node,
                varname,
                "implicit",
                "const",
                varkind_origin,
                loc,
                loc,
                scope=lift_target,
            )

    def report_mixed_declarations(self, name: str, exp_loc: Loc, imp_loc: Loc) -> None:
        # [py.scope-lifting-mixing-error]
        msg = f"Cannot mix implicit and explicit declarations for `{name}`"
        err = SPyError("W_ScopeError", msg)
        err.add("error", f"this is an explicit declaration", exp_loc)
        err.add("error", f"this is an implicit declaration", imp_loc)
        raise err

    def promote_const_to_var(self, scope: Scope, sym: Symbol) -> None:
        # `scope` is the scope that owns `sym` (may be an outer block for a lifted
        # binding, not necessarily self.scope).
        assert sym.varkind == "const"
        new_sym = sym.replace(varkind="var")
        scope.symbols[sym.src_name] = new_sym
        scope.frameinfo._symbols[sym.slot_name] = new_sym
        self.valid_from[new_sym] = self.valid_from.pop(sym, 0)

    def collect_AugAssign(self, node: ast.AugAssign) -> None:
        # [py.augassign]: an AugAssign does NOT implicitly declare, but counts as a
        # re-assignment
        if self.mod.scoping_rules == "pythonic":
            res = self.scope.lookup(node.target.value)
            if (
                res.found
                and res.sym is not None
                and res.scope is not None
                and res.sym.varkind == "const"
                and res.sym.varkind_origin == "auto"
            ):
                self.promote_const_to_var(res.scope, res.sym)
        self.collect(node.value)

    def collect_Global(self, glob: ast.Global) -> None:
        # [global.write]: record that we saw a `global x`. See Scope.lookup.
        for name in glob.names:
            existing = self.scope.symbols.get(name)
            if existing is not None:
                # a `global x` cannot coexist with a local `x` in the same scope
                msg = f"variable `{name}` is already declared"
                err = SPyError("W_ScopeError", msg)
                err.add("error", "this is the new declaration", glob.loc)
                err.add("note", "this is the previous declaration", existing.loc)
                raise err
            marker = Symbol(
                name,
                "var",
                "explicit",
                "decl-global",
                slot_name=name,
                loc=glob.loc,
                type_loc=glob.loc,
                frame_depth=0,
            )
            self.scope.add(marker)

    # ====
    # bind pass

    def set_binding(self, key: NameKey, scope: Scope, res: Resolution) -> None:
        if isinstance(res, Symbol) and res.frame_depth > 0 and res.impref is not None:
            self.implicit_imports.add(res.impref.modname)
        self._resolutions[key] = (scope, res)

    def find_loop_target_maybe(self, varname: str) -> Optional[Symbol]:
        """
        Find a loop-target Symbol named `varname` in the current frame, if any.
        """
        for sym in self.frameinfo._symbols.values():
            if sym.src_name == varname and sym.varkind_origin == "loop-target":
                return sym
        return None

    def make_NameError(self, varname: str, use_loc: Loc) -> SPyError:
        err = SPyError("W_NameError", f"name `{varname}` is not defined")
        err.add("error", "not found in this scope", use_loc)
        # [scope.loop-target]: if `varname` is local to a `for` body in this frame,
        # teach the user how to make it outlive the loop.
        if (sym := self.find_loop_target_maybe(varname)) is not None:
            msg = f"help: declare `var {varname}: auto` before the loop"
            err.add("note", msg, sym.loc)
        return err

    def resolve_read(self, key: NameKey, varname: str, use_loc: Loc) -> None:
        # NOTE: a not-found / used-before name resolves to a lazy SPyError (stored
        # in _resolutions); astcompile turns it into an ast.PoisonExpr.

        node = _key_node(key)
        res = self.scope.lookup(varname)
        frame_depth, sym = res.frame_depth, res.sym

        if not res.found:
            # name not found: the node resolves to a lazy NameError (no Symbol)
            self.set_binding(key, self.scope, self.make_NameError(varname, use_loc))
            return

        elif frame_depth == 0:
            # found in the local frameinfo
            assert sym is not None
            if sym.is_local and node in self.seq:
                seq = self.seq[node]
                # <ai>a symbol which is not in valid_from comes from a previous
                # analyzer (REPL): it is valid from the beginning.</ai>
                if seq < self.valid_from.get(sym, 0):
                    # [class.read-outer]: make it possible to do this, like in Python:
                    #     X = 1
                    #     class Foo:
                    #         X = X
                    # See test_py_class_body_shadow_read.
                    assert res.scope is not None and res.scope.parent is not None
                    if res.scope.kind == "class":
                        outer = res.scope.parent.lookup(varname)
                        if outer.found:
                            assert outer.sym is not None
                            # +1 because we skip the class frame
                            sym = outer.sym.replace(frame_depth=outer.frame_depth + 1)
                            self.set_binding(key, self.scope, sym)
                            return

                    # [decl.use-before]: the use happens before the name becomes valid;
                    # the node resolves to a lazy error (no usable Symbol here)
                    err = SPyError("W_NameError", f"name `{varname}` is not defined")
                    err.add("error", "used before its declaration", use_loc)
                    err.add("note", "declared later here", sym.loc)
                    # a common cause is a bare assignment `x = ...` which implicitly
                    # declares a local that shadows a module-level global; hint at it.
                    glob = self.mod_scope.symbols.get(varname)
                    if glob is not None and glob is not sym:
                        err.add("note", f"help: shadowing this `{varname}`", glob.loc)
                        msg = f"help: add `global {varname}` earlier"
                        err.add("note", msg, use_loc)
                    self.set_binding(key, self.scope, err)
                    return

            self.set_binding(key, self.scope, sym)
            return

        else:
            # found in an outer scope
            assert sym is not None
            self.set_binding(key, self.scope, sym.replace(frame_depth=frame_depth))
            return

    def resolve_write(self, key: NameKey, varname: str, use_loc: Loc) -> None:
        """
        Bind an assignment target.

        Like resolve_read, but a target that resolves to a module-level binding is
        rejected unless there is an explicit `global` declaration [global.write]
        """
        res = self.scope.lookup(varname)
        sym = res.sym
        if (
            res.frame_depth > 0
            and res.scope is not None
            and res.scope.kind == "module"
            and not res.has_global_decl
        ):
            assert sym is not None
            msg = f"`{varname}` cannot be re-assigned without a `global` declaration"
            err = SPyError("W_ScopeError", msg)
            err.add("error", f"`{varname}` is a global", use_loc)
            err.add("note", f"help: add `global {varname}` earlier", use_loc)
            err.add("note", f"`{varname}` is declared here", sym.loc)
            self.set_binding(key, self.scope, err)
            return
        self.resolve_read(key, varname, use_loc)

    def resolve_decl(self, key: NameKey, varname: str) -> None:
        """
        Bind a declaration node (VarDef, FuncDef, ClassDef, etc.) to its symbol.

        This is very similar to resolve_read but:

          1. the Symbol MUST be found in the local frameinfo;

          2. we don't do a [decl.use-before] check, because this is the node which
             INTRODUCES the node
        """
        res = self.scope.lookup(varname)
        assert res.found and res.frame_depth == 0 and res.sym is not None
        self.set_binding(key, self.scope, res.sym)

    def bind(self, node: ast.Node) -> None:
        return node.visit("bind", self)

    def bind_FuncDef(self, funcdef: ast.FuncDef) -> None:
        # NOTE: evaluate arg.type in the OUTER scope, arg in the INNER scope.
        #
        # The funcdef NAME is bound to the outer scope.
        self.resolve_decl((funcdef, "funcname"), funcdef.name)

        # outer scope: decorators and argument types
        for decorator in funcdef.decorators:
            self.bind(decorator)
        self.bind(funcdef.return_type)
        for arg in funcdef.args:
            self.bind(arg.type)
        for default in funcdef.defaults:
            self.bind(default)

        # inner scope: arguments and function body
        scope = self.scopes[funcdef]
        self.push_scope(scope)
        for arg in funcdef.args:
            self.resolve_decl((arg, "param"), arg.name)
        for stmt in funcdef.body.body:
            self.bind(stmt)
        self.pop_scope()

    def bind_GlobalFuncDef(self, decl: ast.GlobalFuncDef) -> None:
        self.bind_FuncDef(decl.funcdef)

    def bind_GlobalClassDef(self, decl: ast.GlobalClassDef) -> None:
        self.bind_ClassDef(decl.classdef)

    def bind_ClassDef(self, classdef: ast.ClassDef) -> None:
        # the classdef NAME is bound in the outer scope, the body in the inner scope
        self.resolve_decl((classdef, "classname"), classdef.name)
        scope = self.scopes[classdef]
        self.push_scope(scope)
        for stmt in classdef.body.body:
            self.bind(stmt)
        self.pop_scope()

    def bind_GlobalGenericFuncDef(self, decl: ast.GlobalGenericFuncDef) -> None:
        self.bind_GenericFuncDef(decl.funcdef)

    def bind_GlobalGenericClassDef(self, decl: ast.GlobalGenericClassDef) -> None:
        self.bind_GenericClassDef(decl.classdef)

    def bind_GenericFuncDef(self, gfuncdef: ast.GenericFuncDef) -> None:
        self._bind_generic(gfuncdef, gfuncdef.name, gfuncdef.args, gfuncdef.inner)

    def bind_GenericClassDef(self, gclassdef: ast.GenericClassDef) -> None:
        self._bind_generic(gclassdef, gclassdef.name, gclassdef.args, gclassdef.inner)

    def _bind_generic(
        self,
        node: ast.Node,
        name: str,
        args: list[ast.FuncArg],
        inner: ast.Stmt,
    ) -> None:
        # See the big comment in _collect_generic for a general overview of the steps

        # (1) bind the name of the generic in the outer scope
        self.resolve_decl((node, "name"), name)

        # bind arg types (still in the outer scope)
        for arg in args:
            self.bind(arg.type)

        # (2) push a scope for the blue function
        scope = self.scopes[node]
        self.push_scope(scope)
        for arg in args:
            # (3) bind the generic arguments ("T")
            self.resolve_decl((arg, "param"), arg.name)

        # (4) bind the inner funcdef/classdef
        self.bind(inner)
        self.pop_scope()

    def bind_If(self, ifstmt: ast.If) -> None:
        self.bind(ifstmt.test)
        then_scope = self.scopes[ifstmt, "then"]
        self.push_scope(then_scope)
        for stmt in ifstmt.then.body:
            self.bind(stmt)
        self.pop_scope()
        else_scope = self.scopes[ifstmt, "else"]
        self.push_scope(else_scope)
        for stmt in ifstmt.else_.body:
            self.bind(stmt)
        self.pop_scope()

    def bind_For(self, forstmt: ast.For) -> None:
        self.bind(forstmt.iter)
        # the iterator lives in the outer scope
        self.create_new_temp_local(forstmt, "_$iter", "var")
        body_scope = self.scopes[forstmt, "body"]
        self.push_scope(body_scope)
        tgt = forstmt.target
        self.resolve_write((tgt, "target"), tgt.value, tgt.loc)
        for stmt in forstmt.body.body:
            self.bind(stmt)
        self.pop_scope()

    def bind_ForUnroll(self, forstmt: ast.ForUnroll) -> None:
        # according to ASTCompiler.compile_stmt_ForUnroll:
        #   _$iter = seq
        #   for _$getter in unroll($_iter):
        #       x = _$getter($_iter)
        #       body
        self.bind(forstmt.iter)
        # the unroll_iterator lives in the outer scope
        self.create_new_temp_local(forstmt, "_$iter", "const")
        body_scope = self.scopes[forstmt, "body"]
        self.push_scope(body_scope)
        # the `_$getter` lives in the body
        self.create_new_temp_local(forstmt, "_$getter", "const")
        tgt = forstmt.target
        self.resolve_write((tgt, "target"), tgt.value, tgt.loc)
        for stmt in forstmt.body.body:
            self.bind(stmt)
        self.pop_scope()

    def bind_While(self, whilestmt: ast.While) -> None:
        self.bind(whilestmt.test)
        body_scope = self.scopes[whilestmt, "body"]
        self.push_scope(body_scope)
        for stmt in whilestmt.body.body:
            self.bind(stmt)
        self.pop_scope()

    def bind_VarDef(self, vardef: ast.VarDef) -> None:
        self.resolve_decl((vardef, "target"), vardef.name.value)
        self.bind(vardef.type)
        if vardef.value is not None:
            self.bind(vardef.value)

    def bind_Assign(self, assign: ast.Assign) -> None:
        self.bind(assign.value)
        for tgt in assign.target.flatten():
            self.resolve_write((tgt, "target"), tgt.value, tgt.loc)

    def bind_AugAssign(self, node: ast.AugAssign) -> None:
        # [py.augassign]: the target is both read and written
        self.bind(node.value)
        tgt = node.target
        self.resolve_write((tgt, "target"), tgt.value, tgt.loc)

    def bind_AugSetAttr(self, stmt: ast.AugSetAttr) -> None:
        # we have:
        #   obj.attr OP= v
        #
        # we want to evaluate `obj` only once. We desugar into:
        #   _$t = obj
        #   _$t.attr = _$t.attr OP v
        self.create_new_temp_local(stmt, "_$t", "var")
        for child in stmt.get_children():
            self.bind(child)

    def bind_AugSetItem(self, stmt: ast.AugSetItem) -> None:
        # we have:
        #   obj[arg0, arg1, ...] OP= v
        #
        # we want to evaluate `obj` and each `arg` only once. We desugar into:
        #   _$t = obj
        #   _$a0 = arg0
        #   _$a1 = arg1
        #   _$t[_$a0, _$a1, ...] = _$t[_$a0, _$a1, ...] OP v
        self.create_new_temp_local(stmt, "_$t", "var")
        for arg in stmt.args:
            self.create_new_temp_local(arg, "_$a", "var")
        for child in stmt.get_children():
            self.bind(child)

    def bind_AssignExpr(self, assignexpr: ast.AssignExpr) -> None:
        # walrus `x := E`
        self.bind(assignexpr.value)
        tgt = assignexpr.target
        self.resolve_write((tgt, "target"), tgt.value, tgt.loc)

    def bind_Name(self, name: ast.Name) -> None:
        self.resolve_read(name, name.id, name.loc)
