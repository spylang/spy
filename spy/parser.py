# ================== IMPORTANT: .spyc versioning =================
# Update importing.SPYC_VERSION in case of any significant change
# ================================================================

import ast as py_ast
import re
import textwrap
from ctypes import c_float as float32
from types import NoneType
from typing import Literal, NoReturn, Optional, cast

import fixedint
from fixedint.base import FixedInt

import spy.ast
from spy.analyze.sym import ImportRef, VarKind
from spy.errors import SPyError
from spy.fqn import FQN
from spy.location import Loc
from spy.magic_py_parse import magic_py_parse
from spy.util import magic_dispatch

# <ai>Where the REPL puts the statements which it reads, see `Parser.parse_interactive`.</ai>
InteractiveMode = Literal["auto", "mod", "run"]


def is_py_Name(py_expr: py_ast.expr, expected: str) -> bool:
    return isinstance(py_expr, py_ast.Name) and py_expr.id == expected


# match things like:
#   var·x
#   var····x
#   const·x
#   etc.
_VAR_NAME_RE = re.compile(r"^(var|const)·+(.+)$")


def parse_var_name(id: str) -> tuple[Optional[VarKind], str]:
    """
    Split a possibly-merged var name like 'var·x' or 'const···y' into
    (varkind, real_name). Returns (None, id) for plain names.
    """
    m = _VAR_NAME_RE.match(id)
    if m is None:
        return None, id
    return m.group(1), m.group(2)  # type: ignore[return-value]


def parse_special_decorator(py_expr: py_ast.expr) -> Optional[str]:
    """
    If the decorator is a simple @name or @name.attr, return them as
    strings. Else, return None.
    """
    if isinstance(py_expr, py_ast.Name):
        return py_expr.id

    if isinstance(py_expr, py_ast.Attribute) and isinstance(py_expr.value, py_ast.Name):
        a = py_expr.value.id
        b = py_expr.attr
        return f"{a}.{b}"

    return None


class Parser:
    """
    SPy parser: take source code as input, produce a SPy AST as output.

    This is a bit different than a "proper" parser because for now it relies
    on the Python's own parser: so the final result is produced by converting
    Python's AST into SPy's AST.

    The naming convention is the following:

      - Python's own `ast` module is imported as `py_ast`
      - Variables holding `py_ast` nodes are named `py_*`
      - `spy.ast` is the module which implements the SPy AST.
    """

    src: str
    filename: str

    def __init__(self, src: str, filename: str) -> None:
        self.src = src
        self.filename = filename
        self.scoping_rules_stack: list[spy.ast.ScopingRules] = ["pythonic"]

    @classmethod
    def from_filename(cls, filename: str) -> "Parser":
        with open(filename) as f:
            src = f.read()
        return Parser(src, filename)

    def parse(self) -> spy.ast.Module:
        py_mod, src2 = magic_py_parse(self.src, self.filename)
        assert isinstance(py_mod, py_ast.Module)
        py_mod.compute_all_locs(self.filename, src2)
        parsed_mod = self.from_py_Module(py_mod)
        assert parsed_mod.stage == "parsed"
        parsed_mod.assert_valid_at("parsed")
        return parsed_mod

    def parse_single_stmt(self) -> spy.ast.Stmt:
        """
        Parse the source code assuming it contains a single stmt. Used by SPdb.
        """
        py_mod, src2 = magic_py_parse(self.src, self.filename)
        assert isinstance(py_mod, py_ast.Module)
        py_mod.compute_all_locs(self.filename, src2)
        if len(py_mod.body) > 1:
            self.error(
                "expected exactly one statement",
                "this is not allowed",
                py_mod.body[1].loc,
            )
        return self.from_py_stmt(py_mod.body[0])

    def parse_interactive(
        self, mode: "InteractiveMode" = "auto"
    ) -> list[spy.ast.Decl | spy.ast.Stmt]:
        """
        <ai>Parse a chunk of source typed at the REPL.

        Return a list of items: module-level `Decl` nodes, which the REPL runs like a
        module body, and `Stmt` nodes, which it runs inside its `_interactive`
        function. `mode` decides which statement becomes which kind of item:

          - "auto": `def`, `class`, `import` and explicit `var`/`const` definitions
            are `Decl`, everything else is a `Stmt`;

          - "mod": a `mod` cell. It contains declarations, which go to the module,
            like in a module. Assignments are global definitions, and the other
            statements are errors. An expression is still a `Stmt`, else we could
            not look at a value;

          - "run": a `run` cell. It contains statements, which go to `_interactive`,
            like in a function body: every statement is a `Stmt`, including `def`
            and `class`.</ai>
        """
        py_mod, src2 = magic_py_parse(self.src, self.filename)
        assert isinstance(py_mod, py_ast.Module)
        py_mod.compute_all_locs(self.filename, src2)
        items: list[spy.ast.Decl | spy.ast.Stmt] = []
        for py_stmt in py_mod.body:
            if mode == "run":
                items.append(self._interactive_function_stmt(py_stmt))
                continue
            decls = self._interactive_decls_maybe(py_stmt)
            if decls is not None:
                items += decls
            elif mode == "mod":
                items.append(self._interactive_module_item(py_stmt))
            else:
                items.append(self._interactive_auto_item(py_stmt))
        return items

    def _interactive_decls_maybe(
        self, py_stmt: py_ast.stmt
    ) -> Optional[list[spy.ast.Decl]]:
        # <ai>`def`, `class` and `import` are always module-level declarations, unless
        # the mode is "run".</ai>
        if isinstance(py_stmt, py_ast.FunctionDef):
            funcdef = self.from_py_stmt_FunctionDef(py_stmt)
            if isinstance(funcdef, spy.ast.GenericFuncDef):
                return [spy.ast.GlobalGenericFuncDef(funcdef.loc, funcdef)]
            return [spy.ast.GlobalFuncDef(funcdef.loc, funcdef)]
        elif isinstance(py_stmt, py_ast.ClassDef):
            classdef = self.from_py_stmt_ClassDef(py_stmt)
            if isinstance(classdef, spy.ast.GenericClassDef):
                return [spy.ast.GlobalGenericClassDef(classdef.loc, classdef)]
            return [spy.ast.GlobalClassDef(classdef.loc, classdef)]
        elif isinstance(py_stmt, py_ast.Import):
            return list(self.from_py_Import(py_stmt))
        elif isinstance(py_stmt, py_ast.ImportFrom):
            return list(self.from_py_ImportFrom(py_stmt))
        return None

    def _interactive_auto_item(
        self, py_stmt: py_ast.stmt
    ) -> spy.ast.Decl | spy.ast.Stmt:
        stmt: spy.ast.Stmt
        if isinstance(py_stmt, py_ast.AnnAssign):
            stmt = self.from_py_AnnAssign(py_stmt)
        else:
            stmt = self.from_py_stmt(py_stmt)
        # <ai>an explicit `var`/`const` is a module-level definition; a bare `x = ...`
        # or `x: T = ...` is a local of `_interactive`.</ai>
        if isinstance(stmt, spy.ast.VarDef) and stmt.kind is not None:
            return self._interactive_global_vardef(stmt)
        return stmt

    def _interactive_module_item(
        self, py_stmt: py_ast.stmt
    ) -> spy.ast.Decl | spy.ast.Stmt:
        if isinstance(py_stmt, py_ast.AnnAssign):
            return self._interactive_global_vardef(self.from_py_AnnAssign(py_stmt))
        elif isinstance(py_stmt, py_ast.Assign):
            if not (
                len(py_stmt.targets) == 1
                and isinstance(py_stmt.targets[0], py_ast.Name)
            ):
                self.error(
                    "only simple assignments are allowed at global scope",
                    "this is not allowed here",
                    py_stmt.loc,
                )
            vardef = self.from_py_global_Assign(py_stmt)
            return spy.ast.GlobalVarDef(py_stmt.loc, vardef)
        elif isinstance(py_stmt, py_ast.Expr):
            return self.from_py_stmt(py_stmt)
        msg = "only function and variable definitions are allowed at global scope"
        self.error(msg, "this is not allowed here", py_stmt.loc)

    def _interactive_function_stmt(self, py_stmt: py_ast.stmt) -> spy.ast.Stmt:
        if isinstance(py_stmt, (py_ast.Import, py_ast.ImportFrom)):
            self.error(
                "imports are not supported in a `run` cell",
                "use a `mod` cell to import",
                py_stmt.loc,
            )
        stmt: spy.ast.Stmt
        if isinstance(py_stmt, py_ast.AnnAssign):
            stmt = self.from_py_AnnAssign(py_stmt)
        else:
            stmt = self.from_py_stmt(py_stmt)
        if isinstance(stmt, (spy.ast.GenericFuncDef, spy.ast.GenericClassDef)):
            self.error(
                "generics are not supported in a `run` cell",
                "use a `mod` cell to define generics",
                py_stmt.loc,
            )
        return stmt

    def _interactive_global_vardef(self, vardef: spy.ast.VarDef) -> spy.ast.Decl:
        if vardef.value is None:
            self.error(
                "global variables must be initialized",
                "this has no value",
                vardef.loc,
            )
        return spy.ast.GlobalVarDef(vardef.loc, vardef)

    def error(self, primary: str, secondary: str, loc: Loc) -> NoReturn:
        raise SPyError.simple("W_ParseError", primary, secondary, loc)

    def unsupported(self, node: py_ast.AST, reason: Optional[str] = None) -> NoReturn:
        """
        Emit a nice error in case we encounter an unsupported AST node.
        """
        if reason is None:
            reason = node.__class__.__name__
        self.error(f"not implemented yet: {reason}", "this is not supported", node.loc)

    def get_docstring_maybe(
        self, body: list[py_ast.stmt]
    ) -> tuple[Optional[str], list[py_ast.stmt]]:
        """
        Extract the docstring from a list of statements.
        """
        if not body:
            return None, body

        # Check if the first statement is an expression with a string constant
        first_stmt = body[0]
        if (
            isinstance(first_stmt, py_ast.Expr)
            and isinstance(first_stmt.value, py_ast.Constant)
            and isinstance(first_stmt.value.value, str)
        ):
            return first_stmt.value.value, body[1:]

        return None, body

    def get_spy_pragmas(self, body: list[py_ast.stmt]) -> set[str]:
        """
        Scan the leading pragma area (after the docstring, alongside any
        `from __future__ import ...`) for recognised `from __spy__ import ...`
        declarations.

        The import statements are left in the body unchanged so they are
        processed as normal imports later - the same behaviour as Python's
        `from __future__ import ...`.
        """
        KNOWN_PRAGMAS = ("strict_scoping", "pythonic_scoping")
        pragma_zone = True
        result: set[str] = set()

        for stmt in body:
            if isinstance(stmt, py_ast.ImportFrom) and stmt.module == "__spy__":
                pragma_names = [
                    alias.name for alias in stmt.names if alias.name in KNOWN_PRAGMAS
                ]
                if pragma_names:
                    if not pragma_zone:
                        self.error(
                            "`from __spy__ import ...` must appear "
                            "at the beginning of the module or function",
                            "move this to the top",
                            stmt.loc,
                        )
                    result.update(pragma_names)
                # non-pragma __spy__ imports are ordinary imports, no restriction
            elif isinstance(stmt, py_ast.ImportFrom) and stmt.module == "__future__":
                pass  # __future__ imports stay in the pragma zone
            else:
                pragma_zone = False

        return result

    def from_py_Module(self, py_mod: py_ast.Module) -> spy.ast.Module:
        # create a Loc which encompasses the whole module. Lines are 1-based, columns
        # are 0-based.
        lines = self.src.splitlines()
        endcol = len(lines[-1])
        loc = Loc(self.filename, 1, len(lines) + 1, 0, endcol)

        # Extract module docstring, then __spy__ pragmas
        docstring, py_body = self.get_docstring_maybe(py_mod.body)
        pragmas = self.get_spy_pragmas(py_body)
        scoping_rules = self.get_scoping_rules(pragmas)

        mod = spy.ast.Module(
            loc=loc,
            stage="parsed",
            filename=self.filename,
            decls=[],
            docstring=docstring,
            scoping_rules=scoping_rules,
        )

        self.scoping_rules_stack.append(scoping_rules)
        for py_stmt in py_body:
            if isinstance(py_stmt, py_ast.FunctionDef):
                funcdef = self.from_py_stmt_FunctionDef(py_stmt)
                globfunc: spy.ast.GlobalGenericFuncDef | spy.ast.GlobalFuncDef
                if isinstance(funcdef, spy.ast.GenericFuncDef):
                    globfunc = spy.ast.GlobalGenericFuncDef(funcdef.loc, funcdef)
                else:
                    globfunc = spy.ast.GlobalFuncDef(funcdef.loc, funcdef)
                mod.decls.append(globfunc)
            elif isinstance(py_stmt, py_ast.ClassDef):
                classdef = self.from_py_stmt_ClassDef(py_stmt)
                globclass: spy.ast.GlobalGenericClassDef | spy.ast.GlobalClassDef
                if isinstance(classdef, spy.ast.GenericClassDef):
                    globclass = spy.ast.GlobalGenericClassDef(classdef.loc, classdef)
                else:
                    globclass = spy.ast.GlobalClassDef(classdef.loc, classdef)
                mod.decls.append(globclass)
            elif isinstance(py_stmt, py_ast.AnnAssign):
                vardef = self.from_py_AnnAssign(py_stmt)
                assert vardef.value is not None
                globvar = spy.ast.GlobalVarDef(py_stmt.loc, vardef)
                mod.decls.append(globvar)
            elif isinstance(py_stmt, py_ast.Assign):
                vardef = self.from_py_global_Assign(py_stmt)
                globvar = spy.ast.GlobalVarDef(py_stmt.loc, vardef)
                mod.decls.append(globvar)
            elif isinstance(py_stmt, py_ast.ImportFrom):
                importdecls = self.from_py_ImportFrom(py_stmt)
                mod.decls += importdecls
            elif isinstance(py_stmt, py_ast.Import):
                importdecls = self.from_py_Import(py_stmt)
                mod.decls += importdecls
            elif (
                isinstance(py_stmt, py_ast.Expr)
                and isinstance(py_stmt.value, py_ast.Constant)
                and isinstance(py_stmt.value.value, str)
            ):
                # this is an isolated module-level str
                pass
            else:
                msg = (
                    "only function and variable definitions are allowed at global scope"
                )
                self.error(msg, "this is not allowed here", py_stmt.loc)
        self.scoping_rules_stack.pop()
        return mod

    def get_scoping_rules(self, pragmas: set[str]) -> spy.ast.ScopingRules:
        if "strict_scoping" in pragmas:
            return "strict"
        elif "pythonic_scoping" in pragmas:
            return "pythonic"
        else:
            return self.scoping_rules_stack[-1]

    def from_py_stmt_FunctionDef(
        self, py_funcdef: py_ast.FunctionDef
    ) -> spy.ast.FuncDef | spy.ast.GenericFuncDef:
        color: spy.ast.Color = "red"
        func_kind: spy.ast.FuncKind = "plain"
        decorators: list[spy.ast.Expr] = []

        for deco in py_funcdef.decorator_list:
            d = parse_special_decorator(deco)
            # @blue.* are special cased
            if d == "blue":
                color = "blue"
            elif d == "blue.generic":
                color = "blue"
                func_kind = "generic"
            elif d == "blue.metafunc":
                color = "blue"
                func_kind = "metafunc"
            else:
                # other decorators are stored as general decorators
                decorators.append(self.from_py_expr(deco))

        # generic arguments: def func[T]()
        if py_funcdef.type_params:
            if decorators:
                self.error(
                    "cannot use type parameters with decorators",
                    "remove the decorators or the type parameters",
                    py_funcdef.loc,
                )
            generic_args = self._parse_type_params(py_funcdef)
            inner_funcdef = self._parse_py_funcdef(
                py_funcdef, color="red", func_kind="plain", decorators=[]
            )
            inner_funcdef.name = "__impl"
            return spy.ast.GenericFuncDef(
                loc=py_funcdef.loc,
                name=py_funcdef.name,
                args=generic_args,
                inner=inner_funcdef,
            )

        return self._parse_py_funcdef(py_funcdef, color, func_kind, decorators)

    def _parse_type_params(
        self, py_def: py_ast.FunctionDef | py_ast.ClassDef
    ) -> list[spy.ast.FuncArg]:
        generic_args = []
        for tp in py_def.type_params:
            if not isinstance(tp, py_ast.TypeVar):
                self.error(
                    "only plain TypeVar type parameters are supported",
                    "ParamSpec and TypeVarTuple are not supported yet",
                    tp.loc,
                )
            if tp.bound is not None:
                self.error(
                    "bounded TypeVars are not supported yet",
                    "remove the bound",
                    tp.loc,
                )
            generic_args.append(
                spy.ast.FuncArg(
                    loc=tp.loc,
                    name=tp.name,
                    type=spy.ast.Auto(tp.loc),
                    kind="simple",
                )
            )
        return generic_args

    def _parse_py_funcdef(
        self,
        py_funcdef: py_ast.FunctionDef,
        color: spy.ast.Color,
        func_kind: spy.ast.FuncKind,
        decorators: list[spy.ast.Expr],
    ) -> spy.ast.FuncDef:
        args, defaults = self.from_py_arguments(color, py_funcdef.args)
        #
        py_returns = py_funcdef.returns
        if py_returns:
            return_type = self.from_py_type_expr(py_returns)
        else:
            # we need to synthesize a reasonable Loc for the (missing) return type. See
            # also test_FuncDef_prototype_loc.
            if len(args) == 0:
                # no arguments: this is though because the python parser
                # doesn't tell us e.g. where the '()' or ':' are. The only
                # reasonable thing we can do is to keep the whole line where
                # the function starts
                retloc = py_funcdef.loc.replace(
                    line_end=py_funcdef.loc.line_start, col_end=-1
                )
            else:
                # we declare the function prototype ends at the end of the
                # line where the last argument is
                l = args[-1].loc
                retloc = l.replace(col_end=-1)
            return_type = spy.ast.Auto(retloc)

        docstring, py_body = self.get_docstring_maybe(py_funcdef.body)
        pragmas = self.get_spy_pragmas(py_body)
        scoping_rules = self.get_scoping_rules(pragmas)

        self.scoping_rules_stack.append(scoping_rules)
        body = self.from_py_body_block(py_funcdef.loc, py_body)
        self.scoping_rules_stack.pop()

        return spy.ast.FuncDef(
            loc=py_funcdef.loc,
            stage="parsed",
            color=color,
            kind=func_kind,
            name=py_funcdef.name,
            args=args,
            return_type=return_type,
            defaults=defaults,
            body=body,
            docstring=docstring,
            scoping_rules=scoping_rules,
            decorators=decorators,
        )

    def from_py_arguments(
        self, color: spy.ast.Color, py_args: py_ast.arguments
    ) -> tuple[list[spy.ast.FuncArg], list[spy.ast.Expr]]:
        args = [self.from_py_arg(color, py_arg, "simple") for py_arg in py_args.args]
        if py_args.vararg:
            args.append(
                self.from_py_arg(color, py_args.vararg, "var_positional"),
            )
        if py_args.kwarg:
            self.error(
                "**kwargs is not supported yet",
                "this is not supported",
                py_args.kwarg.loc,
            )
        defaults = [self.from_py_expr(d) for d in py_args.defaults]
        if py_args.posonlyargs:
            self.error(
                "positional-only arguments are not supported yet",
                "this is not supported",
                py_args.posonlyargs[0].loc,
            )
        if py_args.kwonlyargs:
            self.error(
                "keyword-only arguments are not supported yet",
                "this is not supported",
                py_args.kwonlyargs[0].loc,
            )
        assert not py_args.kw_defaults
        return args, defaults

    def from_py_arg(
        self, color: spy.ast.Color, py_arg: py_ast.arg, kind: spy.ast.FuncParamKind
    ) -> spy.ast.FuncArg:
        if py_arg.annotation:
            spy_type = self.from_py_type_expr(py_arg.annotation)
        else:
            spy_type = spy.ast.Auto(py_arg.loc)
        return spy.ast.FuncArg(
            loc=py_arg.loc,
            name=py_arg.arg,
            type=spy_type,
            kind=kind,
        )

    def from_py_stmt_ClassDef(
        self, py_classdef: py_ast.ClassDef
    ) -> spy.ast.ClassDef | spy.ast.GenericClassDef:
        if py_classdef.bases:
            self.error(
                "base classes not supported yet",
                "this is not supported",
                py_classdef.bases[0].loc,
            )

        if py_classdef.keywords:
            self.error(
                "keywords in classes not supported yet",
                "this is not supported",
                py_classdef.keywords[0].loc,
            )

        # generic arguments: class Cls[T]()
        if py_classdef.type_params:
            generic_args = self._parse_type_params(py_classdef)
            inner_classdef = self._parse_py_classdef(py_classdef)
            inner_classdef.name = "Self"
            return spy.ast.GenericClassDef(
                loc=py_classdef.loc,
                name=py_classdef.name,
                args=generic_args,
                inner=inner_classdef,
            )

        return self._parse_py_classdef(py_classdef)

    def _parse_py_classdef(self, py_classdef: py_ast.ClassDef) -> spy.ast.ClassDef:
        # decorators are not supported yet, but @struct and @typelif are
        # special-cased
        struct_loc: Optional[Loc] = None
        for py_deco in py_classdef.decorator_list:
            if is_py_Name(py_deco, "struct"):
                struct_loc = py_deco.loc
            else:
                self.error(
                    "class decorators not supported yet",
                    "this is not supported",
                    py_deco.loc,
                )

        kind: spy.ast.ClassKind
        if struct_loc:
            kind = "struct"
        else:
            kind = "class"

        docstring, py_class_body = self.get_docstring_maybe(py_classdef.body)

        # collect statements inside a "class:" block.
        # validation is delegated to ClassFrame
        stmts: list[spy.ast.Stmt] = []
        for py_stmt in py_class_body:
            if isinstance(py_stmt, py_ast.AnnAssign):
                stmts.append(self.from_py_AnnAssign(py_stmt))
            else:
                stmts.append(self.from_py_stmt(py_stmt))

        # loc points to the 'class X' line, body_loc to the whole class body
        body_loc = py_classdef.loc
        loc = body_loc.replace(line_end=body_loc.line_start, col_end=-1)
        body = spy.ast.Block(loc=body_loc, body=stmts)
        return spy.ast.ClassDef(
            loc=loc,
            body_loc=body_loc,
            name=py_classdef.name,
            kind=kind,
            body=body,
            docstring=docstring,
        )

    def from_py_ImportFrom(self, py_imp: py_ast.ImportFrom) -> list[spy.ast.Import]:
        res = []
        for py_alias in py_imp.names:
            assert py_imp.module is not None
            impref = ImportRef(py_imp.module, py_alias.name)
            asname = py_alias.asname or py_alias.name
            res.append(
                spy.ast.Import(
                    loc=py_imp.loc, loc_asname=py_alias.loc, ref=impref, asname=asname
                )
            )
        return res

    def from_py_Import(self, py_imp: py_ast.Import) -> list[spy.ast.Import]:
        res = []
        for py_alias in py_imp.names:
            impref = ImportRef(py_alias.name, None)
            asname = py_alias.asname or py_alias.name
            res.append(
                spy.ast.Import(
                    loc=py_imp.loc, loc_asname=py_alias.loc, ref=impref, asname=asname
                )
            )
        return res

    # ====== spy.ast.Stmt ======

    def from_py_body(self, py_body: list[py_ast.stmt]) -> list[spy.ast.Stmt]:
        body: list[spy.ast.Stmt] = []
        for py_stmt in py_body:
            if isinstance(py_stmt, py_ast.AnnAssign):
                vardef = self.from_py_AnnAssign(py_stmt)
                body.append(vardef)
            elif isinstance(py_stmt, py_ast.ImportFrom):
                importstmts = self.from_py_ImportFrom(py_stmt)
                body += importstmts  # type: ignore
            else:
                stmt = self.from_py_stmt(py_stmt)
                body.append(stmt)
        return body

    def from_py_body_block(self, loc: Loc, py_body: list[py_ast.stmt]) -> spy.ast.Block:
        """
        Like from_py_body, but wrap the resulting statements in an ast.Block.
        """
        return spy.ast.Block(loc=loc, body=self.from_py_body(py_body))

    def from_py_stmt(self, py_node: py_ast.stmt) -> spy.ast.Stmt:
        return magic_dispatch(self, "from_py_stmt", py_node)

    from_py_stmt_NotImplemented = unsupported

    def from_py_stmt_Pass(self, py_node: py_ast.Pass) -> spy.ast.Pass:
        return spy.ast.Pass(py_node.loc)

    def from_py_stmt_Expr(self, py_node: py_ast.Expr) -> spy.ast.StmtExpr:
        # note: this is NOT an expr in the proper sense: it's an expr used as
        # a statement (e.g., a function call). This is perfectly valid of
        # course.
        value = self.from_py_expr(py_node.value)
        return spy.ast.StmtExpr(py_node.loc, value)

    def from_py_stmt_Return(self, py_node: py_ast.Return) -> spy.ast.Return:
        # we make 'return' completely equivalent to 'return None' already
        # during parsing: this simplifies quite a bit the rest
        value: spy.ast.Expr
        if py_node.value is None:
            value = spy.ast.Literal(py_node.loc, None)
        else:
            value = self.from_py_expr(py_node.value)
        return spy.ast.Return(py_node.loc, value)

    def from_py_global_Assign(self, py_node: py_ast.Assign) -> spy.ast.VarDef:
        stmt = self.from_py_stmt_Assign(py_node)
        # `var x = ...` and `const x = ...` are already lowered to VarDef
        # by from_py_stmt_Assign; only bare `x = ...` returns Assign.
        if isinstance(stmt, spy.ast.VarDef):
            return stmt
        assert isinstance(stmt, spy.ast.Assign)
        assert len(py_node.targets) == 1
        assert isinstance(py_node.targets[0], py_ast.Name)
        assert isinstance(stmt.target, spy.ast.SingleTarget)
        varkind, _ = parse_var_name(py_node.targets[0].id)
        vardef = spy.ast.VarDef(
            loc=py_node.loc,
            kind=varkind,
            name=stmt.target.name,
            type=spy.ast.Auto(loc=py_node.loc),
            value=stmt.value,
        )
        return vardef

    def from_py_AnnAssign(self, py_node: py_ast.AnnAssign) -> spy.ast.VarDef:
        if not py_node.simple:
            self.error(
                f"not supported: assignments targets with parentheses",
                "this is not supported",
                py_node.target.loc,
            )
        # I don't think it's possible to generate an AnnAssign node with a
        # non-name target
        assert isinstance(py_node.target, py_ast.Name), "WTF?"

        varkind, real_name = parse_var_name(py_node.target.id)
        value = None
        if py_node.value is not None:
            value = self.from_py_expr(py_node.value)

        vardef = spy.ast.VarDef(
            loc=py_node.loc,
            kind=varkind,
            name=spy.ast.StrLiteral(py_node.target.loc, real_name),
            type=self.from_py_type_expr(py_node.annotation),
            value=value,
        )

        return vardef

    def from_py_stmt_Assign(self, py_node: py_ast.Assign) -> spy.ast.Stmt:
        # Assign can be pretty complex: it can have multiple targets, and a
        # target can be a Tuple or List in case of unpacking. For now, we
        # support only simple cases
        if len(py_node.targets) != 1:
            self.unsupported(py_node, "assign to multiple targets")
        py_target = py_node.targets[0]
        if isinstance(py_target, py_ast.Name):
            varkind, real_name = parse_var_name(py_target.id)
            if varkind is not None:
                # "var x = 0" is a VarDef, not an Assign
                return spy.ast.VarDef(
                    loc=py_node.loc,
                    kind=varkind,
                    name=spy.ast.StrLiteral(py_target.loc, real_name),
                    type=spy.ast.Auto(loc=py_node.loc),
                    value=self.from_py_expr(py_node.value),
                )
            else:
                # "x = 0" is an Assign
                return spy.ast.Assign(
                    loc=py_node.loc,
                    target=spy.ast.SingleTarget(
                        py_target.loc, spy.ast.StrLiteral(py_target.loc, real_name)
                    ),
                    value=self.from_py_expr(py_node.value),
                )
        elif isinstance(py_target, py_ast.Attribute):
            return spy.ast.SetAttr(
                loc=py_node.loc,
                target=self.from_py_expr(py_target.value),
                attr=spy.ast.StrLiteral(py_target.loc, py_target.attr),
                value=self.from_py_expr(py_node.value),
            )
        elif isinstance(py_target, py_ast.Subscript):
            target = self.from_py_expr(py_target.value)
            index = self.from_py_expr(py_target.slice)
            value = self.from_py_expr(py_node.value)
            if isinstance(index, spy.ast.Tuple):
                args = index.items
            else:
                args = [index]
            return spy.ast.SetItem(
                loc=py_node.loc,
                target=target,
                args=args,
                value=value,
            )
        elif isinstance(py_target, py_ast.Tuple):
            targets = []
            for item in py_target.elts:
                assert isinstance(item, py_ast.Name)
                targets.append(
                    spy.ast.SingleTarget(
                        item.loc, spy.ast.StrLiteral(item.loc, item.id)
                    )
                )
            newtarget = spy.ast.UnpackTarget(loc=py_target.loc, targets=targets)
            return spy.ast.Assign(
                loc=py_node.loc,
                target=newtarget,
                value=self.from_py_expr(py_node.value),
            )
        else:
            self.unsupported(py_target, "assign to complex expressions")

    def from_py_stmt_AugAssign(self, py_node: py_ast.AugAssign) -> spy.ast.Stmt:
        py_target = py_node.target
        opname = type(py_node.op).__name__
        op = self._binops[opname]

        if isinstance(py_target, py_ast.Name):
            # Simple case: x += 1
            return spy.ast.AugAssign(
                loc=py_node.loc,
                op=op,
                target=spy.ast.StrLiteral(py_target.loc, py_target.id),
                value=self.from_py_expr(py_node.value),
            )
        elif isinstance(py_target, py_ast.Attribute):
            # Attribute access: a.b += 1
            return spy.ast.AugSetAttr(
                loc=py_node.loc,
                op=op,
                target=self.from_py_expr(py_target.value),
                attr=spy.ast.StrLiteral(py_target.loc, py_target.attr),
                value=self.from_py_expr(py_node.value),
            )
        elif isinstance(py_target, py_ast.Subscript):
            # Subscript access: arr[i] += 1
            target = self.from_py_expr(py_target.value)
            index = self.from_py_expr(py_target.slice)

            if isinstance(index, spy.ast.Tuple):
                args = index.items
            else:
                args = [index]

            return spy.ast.AugSetItem(
                loc=py_node.loc,
                op=op,
                target=target,
                args=args,
                value=self.from_py_expr(py_node.value),
            )
        else:
            self.unsupported(py_target, "assign to complex expressions")

    def from_py_stmt_If(self, py_node: py_ast.If) -> spy.ast.If:
        return spy.ast.If(
            loc=py_node.loc,
            test=self.from_py_expr(py_node.test),
            then=self.from_py_body_block(py_node.loc, py_node.body),
            else_=self.from_py_body_block(py_node.loc, py_node.orelse),
        )

    def from_py_stmt_While(self, py_node: py_ast.While) -> spy.ast.While:
        if py_node.orelse:
            self.unsupported(py_node, "`else` clause in `while` loops")
        return spy.ast.While(
            loc=py_node.loc,
            test=self.from_py_expr(py_node.test),
            body=self.from_py_body_block(py_node.loc, py_node.body),
        )

    def from_py_stmt_For(self, py_node: py_ast.For) -> spy.ast.For | spy.ast.ForUnroll:
        if py_node.orelse:
            # ideally, we would like to point to the 'else:' line, but we
            # cannot easily get it from the ast. Too bad, let's point at the
            # 'for'.
            msg = "not implemented yet: `else` clause in `for` loops"
            forloc = py_node.loc.replace(
                line_end=py_node.loc.line_start, col_end=py_node.loc.col_start + 3
            )
            self.error(msg, "this is not supported", forloc)

        # Only support simple names as targets for now
        if not isinstance(py_node.target, py_ast.Name):
            self.unsupported(py_node.target, "complex for loop targets")

        # `for x in unroll(seq)` is special cased
        if for_unroll := self.from_py_ForUnroll_maybe(py_node):
            return for_unroll

        return spy.ast.For(
            loc=py_node.loc,
            target=spy.ast.StrLiteral(py_node.target.loc, py_node.target.id),
            iter=self.from_py_expr(py_node.iter),
            body=self.from_py_body_block(py_node.loc, py_node.body),
        )

    def from_py_ForUnroll_maybe(self, py_node: py_ast.For) -> spy.ast.ForUnroll | None:
        """
        Parse the special `for x in unroll(seq)` pattern, if present.
        """
        py_call = py_node.iter
        if not (
            isinstance(py_call, py_ast.Call)
            and isinstance(py_call.func, py_ast.Name)
            and py_call.func.id == "unroll"
        ):
            return None

        assert isinstance(py_node.target, py_ast.Name)
        target = spy.ast.StrLiteral(py_node.target.loc, py_node.target.id)

        body = self.from_py_body_block(py_node.loc, py_node.body)

        def check_no_break_continue(node: spy.ast.Node) -> None:
            # break and continue are allowed inside these nested blocks, don't recurse
            # into them
            boundaries = (
                spy.ast.While,
                spy.ast.For,
                spy.ast.ForUnroll,
                spy.ast.FuncDef,
                spy.ast.ClassDef,
            )

            for child in node.get_children():
                if isinstance(child, boundaries):
                    continue
                if isinstance(child, (spy.ast.Break, spy.ast.Continue)):
                    kw = "break" if isinstance(child, spy.ast.Break) else "continue"
                    self.error(
                        f"not implemented yet: `{kw}` inside `unroll` loops",
                        "this is not supported",
                        child.loc,
                    )
                check_no_break_continue(child)

        check_no_break_continue(body)

        return spy.ast.ForUnroll(
            loc=py_node.loc,
            target=target,
            iter=self.from_py_expr(py_call),
            body=body,
        )

    def from_py_stmt_Raise(self, py_node: py_ast.Raise) -> spy.ast.Raise:
        if py_node.cause:
            self.unsupported(py_node, "raise ... from ...")

        if py_node.exc is None:
            self.unsupported(py_node, "bare raise")

        exc = self.from_py_expr(py_node.exc)
        return spy.ast.Raise(loc=py_node.loc, exc=exc)

    def from_py_stmt_Assert(self, py_node: py_ast.Assert) -> spy.ast.Assert:
        test = self.from_py_expr(py_node.test)
        msg = self.from_py_expr(py_node.msg) if py_node.msg else None
        return spy.ast.Assert(py_node.loc, test, msg)

    def from_py_stmt_Break(self, py_node: py_ast.Break) -> spy.ast.Break:
        return spy.ast.Break(py_node.loc)

    def from_py_stmt_Continue(self, py_node: py_ast.Continue) -> spy.ast.Continue:
        return spy.ast.Continue(py_node.loc)

    def from_py_stmt_Global(self, py_node: py_ast.Global) -> spy.ast.Global:
        return spy.ast.Global(py_node.loc, list(py_node.names))

    def from_py_stmt_Nonlocal(self, py_node: py_ast.Nonlocal) -> spy.ast.Nonlocal:
        return spy.ast.Nonlocal(py_node.loc, list(py_node.names))

    # ====== spy.ast.Expr ======

    def from_py_expr(self, py_node: py_ast.expr) -> spy.ast.Expr:
        return magic_dispatch(self, "from_py_expr", py_node)

    from_py_expr_NotImplemented = unsupported

    def from_py_type_expr(self, py_node: py_ast.expr) -> spy.ast.Expr:
        """
        Parse a type-annotation expression. Unlike from_py_expr, this treats
        the bare name `auto` as ast.Auto rather than ast.Name.
        """
        if isinstance(py_node, py_ast.Name) and py_node.id == "auto":
            return spy.ast.Auto(py_node.loc)
        return self.from_py_expr(py_node)

    def from_py_expr_Name(self, py_node: py_ast.Name) -> spy.ast.Expr:
        return spy.ast.Name(py_node.loc, py_node.id)

    def from_py_expr_Constant(self, py_node: py_ast.Constant) -> spy.ast.Expr:
        # according to _ast.pyi, the type of const.value can be one of the
        # following:
        #     None, str, bytes, bool, int, float, complex, Ellipsis
        assert py_node.kind is None  # I don't know what is 'kind' here
        T = type(py_node.value)
        if T is str:
            return spy.ast.StrLiteral(py_node.loc, py_node.value)
        elif T in (int, float, complex, bool, NoneType):
            return spy.ast.Literal(py_node.loc, py_node.value)
        elif T is bytes:
            return spy.ast.BytesLiteral(py_node.loc, py_node.value)
        elif T is type(Ellipsis):
            self.error(
                f"unsupported literal: {py_node.value!r}",
                f"this is not supported yet",
                py_node.loc,
            )
        else:
            assert False, f"Unexpected literal: {py_node.value}"

    def from_py_expr_JoinedStr(self, py_node: py_ast.JoinedStr) -> spy.ast.JoinedStr:
        items: list[spy.ast.StrLiteral | spy.ast.FormattedExpr] = []
        for py_value in py_node.values:
            item = self.from_py_expr(py_value)
            assert isinstance(item, spy.ast.StrLiteral | spy.ast.FormattedExpr)
            if isinstance(item, spy.ast.StrLiteral) and item.value == "":
                # old CPython versions (e.g. 3.12.3) emit a trailing "" when the
                # f-string ends with an interpolation.  Newer CPythons don't.  Let's
                # remove them to make parser tests less fragile.
                continue
            items.append(item)
        return spy.ast.JoinedStr(py_node.loc, items)

    def from_py_expr_FormattedValue(
        self, py_node: py_ast.FormattedValue
    ) -> spy.ast.FormattedExpr:
        value = self.from_py_expr(py_node.value)
        conversion: Optional[str] = None
        format_spec: Optional[spy.ast.JoinedStr] = None
        if py_node.conversion != -1:
            # py_node.conversion is an int: -1 means "no conversion", else it is
            # ord("s"), ord("r") or ord("a").
            conversion = chr(py_node.conversion)
            assert conversion in ("s", "r", "a")
        if py_node.format_spec is not None:
            assert isinstance(py_node.format_spec, py_ast.JoinedStr)
            format_spec = self.from_py_expr_JoinedStr(py_node.format_spec)
        return spy.ast.FormattedExpr(py_node.loc, value, conversion, format_spec)

    def from_py_expr_Subscript(self, py_node: py_ast.Subscript) -> spy.ast.GetItem:
        value = self.from_py_expr(py_node.value)
        v = self.from_py_expr(py_node.slice)
        if isinstance(v, spy.ast.Tuple):
            args = v.items
        else:
            args = [v]
        return spy.ast.GetItem(py_node.loc, value, args)

    def from_py_expr_Attribute(self, py_node: py_ast.Attribute) -> spy.ast.GetAttr:
        value = self.from_py_expr(py_node.value)
        attr = spy.ast.StrLiteral(py_node.loc, py_node.attr)
        return spy.ast.GetAttr(py_node.loc, value, attr)

    def from_py_expr_List(self, py_node: py_ast.List) -> spy.ast.List:
        items = [self.from_py_expr(py_item) for py_item in py_node.elts]
        return spy.ast.List(py_node.loc, items)

    def from_py_expr_Tuple(self, py_node: py_ast.Tuple) -> spy.ast.Tuple:
        items = [self.from_py_expr(py_item) for py_item in py_node.elts]
        return spy.ast.Tuple(py_node.loc, items)

    def from_py_expr_Dict(self, py_node: py_ast.Dict) -> spy.ast.Dict:
        keyValuePairItems = []
        for key, value in zip(py_node.keys, py_node.values):
            if key is None:
                self.unsupported(value, "dict unpacking is unsupported.")
            keyValuePairItems.append(
                spy.ast.KeyValuePair(
                    key.loc, self.from_py_expr(key), self.from_py_expr(value)
                )
            )
        return spy.ast.Dict(py_node.loc, keyValuePairItems)

    def from_py_expr_NamedExpr(self, py_node: py_ast.NamedExpr) -> spy.ast.AssignExpr:
        target = spy.ast.StrLiteral(py_node.target.loc, py_node.target.id)
        value = self.from_py_expr(py_node.value)
        return spy.ast.AssignExpr(py_node.loc, target, value)

    _binops = {
        "Add": "+",
        "Sub": "-",
        "Mult": "*",
        "Div": "/",
        "FloorDiv": "//",
        "Mod": "%",
        "Pow": "**",
        "LShift": "<<",
        "RShift": ">>",
        "BitXor": "^",
        "BitOr": "|",
        "BitAnd": "&",
        "MatMult": "@",
    }

    _cmpops = {
        "Eq": "==",
        "NotEq": "!=",
        "Lt": "<",
        "LtE": "<=",
        "Gt": ">",
        "GtE": ">=",
        "Is": "is",
        "IsNot": "is not",
        "In": "in",
        "NotIn": "not in",
    }

    _unaryops = {
        "USub": "-",
        "UAdd": "+",
        "Invert": "~",
        "Not": "not",
    }

    def from_py_expr_BinOp(self, py_node: py_ast.BinOp) -> spy.ast.BinOp:
        opname = type(py_node.op).__name__
        op = self._binops[opname]
        left = self.from_py_expr(py_node.left)
        right = self.from_py_expr(py_node.right)
        return spy.ast.BinOp(py_node.loc, op, left, right)

    def from_py_expr_Compare(self, py_node: py_ast.Compare) -> spy.ast.CmpOp:
        if len(py_node.comparators) > 1:
            self.unsupported(py_node.comparators[1], "chained comparisons")
        opname = type(py_node.ops[0]).__name__
        op = self._cmpops[opname]
        left = self.from_py_expr(py_node.left)
        right = self.from_py_expr(py_node.comparators[0])
        return spy.ast.CmpOp(py_node.loc, op, left, right)

    def from_py_expr_BoolOp(self, py_node: py_ast.BoolOp) -> spy.ast.Expr:
        opname = type(py_node.op).__name__
        values = py_node.values

        expr = self.from_py_expr(values[0])
        for next_value in values[1:]:
            right = self.from_py_expr(next_value)
            loc = Loc.combine(expr.loc, right.loc)
            if opname == "And":
                expr = spy.ast.And(loc, expr, right)
            elif opname == "Or":
                expr = spy.ast.Or(loc, expr, right)
            else:
                assert False, f"unexpected BoolOp: {opname}"

        return expr

    def from_py_expr_UnaryOp(self, py_node: py_ast.UnaryOp) -> spy.ast.Expr:
        value = self.from_py_expr(py_node.operand)
        opname = type(py_node.op).__name__
        op = self._unaryops[opname]
        # special-case -NUM
        if (
            opname == "USub"
            and isinstance(value, spy.ast.Literal)
            and isinstance(value.value, (int, float))
        ):
            c_loc = value.loc
            op_loc = py_node.loc
            new_loc = Loc.combine(op_loc, c_loc)
            return spy.ast.Literal(new_loc, -value.value)
        return spy.ast.UnaryOp(py_node.loc, op, value)

    ITYPES: dict[str, type[FixedInt]] = {
        "i8": fixedint.Int8,
        "u8": fixedint.UInt8,
        "i32": fixedint.Int32,
        "u32": fixedint.UInt32,
        "i64": fixedint.Int64,
        "u64": fixedint.UInt64,
    }

    def _parse_int_literal_prefix(
        self, prefix: str, py_arg: py_ast.expr
    ) -> Optional[spy.ast.Literal]:
        """
        Parse the argument of an explicitly-prefixed int literal, e.g. the `42`
        in `i32(42)`. Return None if the argument is not an integer literal (so
        that e.g. `i32(x)` falls through to the normal conversion path).
        """
        # the argument can be a bare int, or a negated one (`-1` parses as
        # USub(Constant(1)))
        sign = 1
        if isinstance(py_arg, py_ast.UnaryOp) and isinstance(py_arg.op, py_ast.USub):
            sign = -1
            py_arg = py_arg.operand
        if not (isinstance(py_arg, py_ast.Constant) and type(py_arg.value) is int):
            return None

        cls = self.ITYPES[prefix]
        lo, hi = cls.minval, cls.maxval
        val = sign * py_arg.value
        if val < lo or val > hi:
            self.error(
                f"{prefix} literal {val} is out of range [{lo}, {hi}]",
                "integer literal out of range",
                py_arg.loc,
            )
        return spy.ast.Literal(py_arg.loc, cls(val))

    FTYPES = ("f64", "f32")

    def _parse_float_literal_prefix(
        self, prefix: str, py_arg: py_ast.expr
    ) -> Optional[spy.ast.Literal]:
        """
        Parse the argument of an explicitly-prefixed float literal, e.g. the
        `2.5` in `f64(2.5)`. Return None if the argument is not a numeric
        literal (so that e.g. `f64(x)` falls through to the normal conversion
        path).
        """
        # the argument can be a bare number, or a negated one (`-1.5` parses as
        # USub(Constant(1.5)))
        sign = 1
        if isinstance(py_arg, py_ast.UnaryOp) and isinstance(py_arg.op, py_ast.USub):
            sign = -1
            py_arg = py_arg.operand
        if not (
            isinstance(py_arg, py_ast.Constant) and type(py_arg.value) in (int, float)
        ):
            return None

        val = float(sign * py_arg.value)
        if prefix == "f32":
            return spy.ast.Literal(py_arg.loc, float32(val))
        return spy.ast.Literal(py_arg.loc, val)

    def from_py_expr_Call(
        self, py_node: py_ast.Call
    ) -> spy.ast.Call | spy.ast.CallMethod | spy.ast.BlockExpr | spy.ast.Literal:
        if isinstance(py_node.func, py_ast.Name) and py_node.func.id == "__block__":
            return self._parse_block_expr(py_node)
        if py_node.keywords:
            self.unsupported(py_node.keywords[0], "keyword arguments")

        # explicitly-prefixed integer literal, e.g. i32(42) or i64(-1)
        if (
            isinstance(py_node.func, py_ast.Name)
            and py_node.func.id in self.ITYPES
            and len(py_node.args) == 1
        ):
            lit = self._parse_int_literal_prefix(py_node.func.id, py_node.args[0])
            if lit is not None:
                return lit

        # explicitly-prefixed float literal, e.g. f64(2.5) or f32(-3.5)
        if (
            isinstance(py_node.func, py_ast.Name)
            and py_node.func.id in self.FTYPES
            and len(py_node.args) == 1
        ):
            lit = self._parse_float_literal_prefix(py_node.func.id, py_node.args[0])
            if lit is not None:
                return lit

        func = self.from_py_expr(py_node.func)
        args = [self.from_py_expr(py_arg) for py_arg in py_node.args]
        if isinstance(func, spy.ast.GetAttr):
            return spy.ast.CallMethod(
                loc=py_node.loc, target=func.value, method=func.attr, args=args
            )
        else:
            return spy.ast.Call(loc=py_node.loc, func=func, args=args)

    def _parse_block_expr(self, py_node: py_ast.Call) -> spy.ast.BlockExpr:
        if (
            len(py_node.args) != 1
            or not isinstance(py_node.args[0], py_ast.Constant)
            or not isinstance(py_node.args[0].value, str)
        ):
            self.error(
                "__block__ requires a single string literal argument",
                "expected a triple-quoted string",
                py_node.loc,
            )
        src = textwrap.dedent(py_node.args[0].value).strip()
        inner_mod, src2 = magic_py_parse(src, filename=self.filename)
        inner_mod.compute_all_locs(self.filename, src2)
        if not inner_mod.body:
            self.error(
                "__block__ body is empty",
                "expected at least one expression",
                py_node.loc,
            )
        py_body = inner_mod.body
        last = py_body[-1]
        if not isinstance(last, py_ast.Expr):
            self.error(
                "__block__ last statement must be an expression (the result)",
                "this should be an expression",
                last.loc,
            )
        body = self.from_py_body(py_body[:-1])
        value = self.from_py_expr(last.value)
        return spy.ast.BlockExpr(loc=py_node.loc, body=body, value=value)

    def from_py_expr_Slice(self, py_node: py_ast.Slice) -> spy.ast.Slice:
        def from_py_expr_or_none(py_node: py_ast.expr, attr: str) -> spy.ast.Expr:
            if getattr(py_node, attr) is not None:
                return self.from_py_expr(getattr(py_node, attr))
            return spy.ast.Literal(py_node.loc, None)

        r = spy.ast.Slice(
            py_node.loc,
            from_py_expr_or_none(py_node, "lower"),
            from_py_expr_or_none(py_node, "upper"),
            from_py_expr_or_none(py_node, "step"),
        )

        return r
