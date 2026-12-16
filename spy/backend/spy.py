import re
from typing import TYPE_CHECKING, Iterable, Literal, Optional, TypeGuard, get_args

# fixedint/__init__.pyi overrides FixedInt and mypy thinks it's a function;
# convince it back that it's a type (see also spy/vm/primitive.py)
if TYPE_CHECKING:
    from fixedint import _FixedInt as FixedInt
else:
    from fixedint import FixedInt

from spy import ast
from spy.analyze.sym import FrameInfo
from spy.fqn import FQN
from spy.parser import Parser
from spy.textbuilder import TextBuilder
from spy.util import magic_dispatch
from spy.vm.b import TYPES, B
from spy.vm.exc import W_Exception
from spy.vm.function import W_ASTFunc
from spy.vm.modules.__spy__.interp_list import W_InterpList
from spy.vm.modules.types import W_Loc as W_Loc
from spy.vm.modules.unsafe.ptr import W_Ptr
from spy.vm.object import W_Object, W_Type
from spy.vm.vm import SPyVM

PrettyRule = Literal[
    "fqn", "name", "assign", "poison", "op", "raise", ast.DesugaringRule
]
ALL_PRETTY_RULES: tuple[str, ...] = get_args(PrettyRule)
PRETTY_HELP = """\
--pretty=RULE,RULE,...
  RULE        enable pretty printing of RULE
  no-RULE     disable pretty printing of RULE
  all         enable all RULEs
  none        disable all RULEs

Shortcuts:
  -P<N>       enable all RULEs up to level <N>
  -Pall       enable all RULEs
  --full-fqn  same as --pretty=no-fqn

Rules and levels:
  -P1
  name         plain names vs resolved nodes: e.g. `x` vs `LocalDirect(x)`
  assign       plain assignments vs resolved nodes: e.g. `x = v` vs `AssignLocal(x := v)`
  poison       the offending source text instead of `PoisonExpr(...)`

  -P2
  fqn          short names vs full FQNs: e.g. `i32` vs `builtins::i32`
  op           operators vs function calls: e.g. `a + b` vs `operator::i32_add`(a, b)
  raise        `raise E(...)` vs calls to `operator::raise`

  -P3
  inlined-call `f(x)` vs its inlined body

  -P4
  metafunc     `f(x)` vs the call chosen by the metafunc `f`, e.g. `print(x)` vs `println[i32](x)`

  -P5
  for          `for` loops vs the `while` loops they are lowered to
  aug          `x += v` vs `x = x + v`, and the same for `a.x += v` and `a[i] += v`
  fstring      `f"{x}"` vs `__spy__::fstring(...)`
  list         `[a, b]` vs `__spy__::list_literal(...)`
  dict         `{a: b}` vs `__spy__::dict_literal(...)`
  tuple        `(a, b)` vs the call to `tuple[...]::__make__`

Examples:
  --pretty=no-fqn,no-name   enable everything except fqn and name
  --pretty=none,fqn         enable only fqn
  -P0                       disable everything (very unreadable)
  -P1                       enable name, assign, poison
  -P1 --pretty=fqn          enable P1 and fqn.
"""

PRETTY_LEVELS: list[list[str]] = [
    [],  # -P0
    ["name", "assign", "poison"],  # -P1
    ["fqn", "op", "raise"],  # -P2
    ["inlined-call"],  # -P3
    ["metafunc"],  # -P4
    ["for", "aug", "fstring", "list", "dict", "tuple"],  # -P5
]

# sanity check that all rules are listed in PRETTY_LEVELS
assert sorted(r for level in PRETTY_LEVELS for r in level) == sorted(ALL_PRETTY_RULES)


def pretty_level_to_items(level: str) -> list[str]:
    """
    <ai>Convert the argument of `-P` into a list of items for resolve_pretty_rules.
    `level` is either "all" or a non-negative integer. A level which is higher than
    the highest rule level is the same as "all".

    Raise ValueError if `level` is not valid.</ai>
    """
    if level == "all":
        return ["all"]
    if not level.isdigit():
        raise ValueError(f"invalid pretty level `{level}` (use a number or `all`)")
    n = int(level)
    return ["none"] + [rule for rules in PRETTY_LEVELS[: n + 1] for rule in rules]


def resolve_pretty_rules(items: Iterable[str] = ()) -> frozenset[str]:
    """
    Compute the set of pretty rules. See PRETTY_HELP.

    Raise ValueError for unknown rules.
    """
    result = set(ALL_PRETTY_RULES)
    for item in items:
        rule = item.removeprefix("no-")
        if item == "all":
            result = set(ALL_PRETTY_RULES)
        elif item == "none":
            result = set()
        elif rule not in ALL_PRETTY_RULES:
            valid = ", ".join(sorted(ALL_PRETTY_RULES))
            raise ValueError(f"unknown rule `{item}` (valid rules: {valid})")
        elif item.startswith("no-"):
            result.discard(rule)
        else:
            result.add(rule)
    return frozenset(result)


# Regex pattern for valid identifiers (alphanumeric + underscore)
VALID_IDENTIFIER = re.compile(r"^[a-zA-Z0-9_]+$")


class SPyBackend:
    """
    SPy backend: convert an AST back to SPy code.

    Mostly used for testing.
    """

    def __init__(
        self,
        vm: SPyVM,
        *,
        pretty: Iterable[str] = (),
        pretty_rules: Optional[frozenset[str]] = None,
    ) -> None:
        # pretty` is a list of user-supplied items to resolve. `pretty_rules` is an
        # already resolved set, the two are mutually exclusive
        self.vm = vm
        if pretty_rules is None:
            self.pretty_rules = resolve_pretty_rules(pretty)
        else:
            assert not tuple(pretty), "pass either `pretty` or `pretty_rules`"
            self.pretty_rules = pretty_rules
        self.out = TextBuilder(use_colors=False)
        self.w = self.out.w
        self.wl = self.out.wl
        # these are initialized by dump_w_func
        self.w_func: W_ASTFunc = None  # type: ignore
        self.vars_declared: set[str] = set()
        self.modname = ""  # set by dump_mod
        self.scope_stack: list[FrameInfo] = []

    def is_pretty(self, rule: PrettyRule) -> bool:
        return rule in self.pretty_rules

    def dump_mod(self, modname: str) -> str:
        """
        Dump the given module into human readable form.

        The main goal is to let humans to understand what happens during
        redshifting.

        1. "Aliased" functions: these are functions which are stored as
           e.g. `mod.foo` but actually point to a function with a different
           FQN.

        2. All the PBCs which are contained in the module namespace. This
           includes module-level functions and types, but also any other PBC
           which was generated inside a blue closure.
        """
        self.modname = modname

        # part 1: aliases
        w_mod = self.vm.modules_w[modname]
        aliases = []
        for attr, w_obj in w_mod.items_w():
            expected_fqn = FQN(modname).join(attr)
            if (
                isinstance(w_obj, W_ASTFunc)
                and w_obj.color == "red"
                and w_obj.fqn != expected_fqn
                and not w_obj.is_force_inline
            ):
                aliases.append((attr, w_obj))
        for attr, w_obj in aliases:
            fqn_str = w_obj.fqn.human_name(self.vm)
            self.out.wl(f"{attr} = `{fqn_str}`")
        if aliases:
            self.out.wl()

        # part 2: all the other FQNs
        funcs = [
            (fqn, w_obj)
            for fqn, w_obj in self.vm.fqns_by_modname(modname)
            if isinstance(w_obj, W_ASTFunc)
            and w_obj.color == "red"
            and w_obj.fqn == fqn
            and not w_obj.is_force_inline
        ]
        for i, (fqn, w_obj) in enumerate(funcs):
            self.dump_w_func(fqn, w_obj)
            if i < len(funcs) - 1:
                self.out.wl()

        return self.out.build()

    def is_module_global(self, fqn: FQN) -> bool:
        return (
            len(fqn.parts) == 2
            and fqn.modname == self.modname
            and fqn.parts[-1].suffix == ""
        )

    def dump_w_func(self, fqn: FQN, w_func: W_ASTFunc) -> None:
        if self.is_pretty("fqn") and self.is_module_global(fqn):
            # display 'def foo()' instead of 'def `test::foo`()', if possible
            name = fqn.symbol_name
        else:
            name = self.fmt_fqn(fqn)
        self.w_func = w_func
        self.vars_declared = set()
        w_functype = w_func.w_functype
        params = self.fmt_params(w_func)
        if w_functype.w_restype is TYPES.w_NoneType and self.is_pretty("fqn"):
            ret = "None"  # special case: emit '-> None' instead of '-> NoneType'
        else:
            ret = self.fmt_w_obj(w_functype.w_restype)
        self.scope_stack.append(w_func.funcdef.frameinfo)
        self.wl(f"def {name}({params}) -> {ret}:")
        with self.out.indent():
            for stmt in w_func.funcdef.body.body:
                self.emit_stmt(stmt)
        self.scope_stack.pop()

    def fmt_params(self, w_func: W_ASTFunc) -> str:
        funcdef = w_func.funcdef
        l = []
        for i, param in enumerate(w_func.w_functype.params):
            n = funcdef.args[i].name
            t = self.fmt_w_obj(param.w_T)
            if param.kind == "simple":
                l.append(f"{n}: {t}")
            elif param.kind == "var_positional":
                assert i == len(funcdef.args) - 1
                l.append(f"*{n}: {t}")
            else:
                assert False
        return ", ".join(l)

    def fmt_w_obj(self, w_obj: W_Object) -> str:
        if isinstance(w_obj, W_Type) and issubclass(w_obj.pyclass, W_InterpList):
            # this is a ugly special case for now, we need to find a better
            # solution
            return w_obj.fqn.human_name(self.vm)
        #
        # this assumes that w_obj has a valid FQN
        fqn = self.vm.reverse_lookup_global(w_obj)
        assert fqn is not None
        return self.fmt_fqn(fqn)

    def fmt_fqn(self, fqn: FQN) -> str:
        if self.is_pretty("fqn"):
            name = fqn.human_name(self.vm)  # don't show builtins::
        else:
            name = str(fqn)
        #
        if VALID_IDENTIFIER.match(name):
            return name
        else:
            return f"`{name}`"

    # ==============

    def emit_decls(self, decls: list[ast.Decl]) -> None:
        """
        Emit all the decls of a module, separated by a blank line. Consecutive
        imports are not separated.
        """
        prev: Optional[ast.Decl] = None
        for decl in decls:
            both_imports = isinstance(prev, ast.Import) and isinstance(decl, ast.Import)
            if prev is not None and not both_imports:
                self.out.wl()
            self.emit_decl(decl)
            prev = decl

    def emit_decl(self, decl: ast.Decl) -> None:
        magic_dispatch(self, "emit_decl", decl)

    def emit_stmt(self, stmt: ast.Stmt) -> None:
        magic_dispatch(self, "emit_stmt", stmt)

    def fmt_expr(self, expr: ast.Expr) -> str:
        return magic_dispatch(self, "fmt_expr", expr)

    def is_operator_call(self, expr: ast.Expr) -> TypeGuard[ast.Call]:
        return (
            isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.FQNConst)
            and (expr.func.fqn in self.FQN2BinOp or expr.func.fqn in self.FQN2CmpOp)
        )

    def precedence_of(self, expr: ast.Expr) -> int:
        """
        Return the precedence of the expr.

        For most nodes, it's enough to read `expr.precedence`, but for DesugaredExpr the
        actual precedence depends on whether the corresponding pretty rule is active or
        not.  That's why this value belongs here (where we know the state of the pretty
        rules) instead of on ast.DesugaredExpr.

        For example, you might have a DesugaredExpr which is printed as either `a + b`
        or `operator::i32_add(a, b)`: the precedence changes in the two cases.
        """
        if isinstance(expr, ast.DesugaredExpr):
            if self.is_pretty(expr.rule):
                return self.precedence_of(expr.surface.expr)
            return self.precedence_of(expr.lowered)
        if self.is_pretty("op") and self.is_operator_call(expr):
            return self.xform_call_binop(expr).precedence
        return expr.precedence

    def xform_call_binop(self, call: ast.Call) -> ast.Expr:
        """
        Convert an operator::* call into the equivalent BinOp/CmpOp.

        Operands that are themselves operator::* calls are converted recursively.
        Non-call nodes are not explored.
        """
        if not self.is_operator_call(call):
            return call
        assert isinstance(call.func, ast.FQNConst)
        left, right = call.args
        if self.is_operator_call(left):
            left = self.xform_call_binop(left)
        if self.is_operator_call(right):
            right = self.xform_call_binop(right)

        fqn = call.func.fqn
        if fqn in self.FQN2BinOp:
            return ast.BinOp(call.loc, self.FQN2BinOp[fqn], left, right)
        elif fqn in self.FQN2CmpOp:
            return ast.CmpOp(call.loc, self.FQN2CmpOp[fqn], left, right)
        else:
            raise TypeError("Unexpected operator call", fqn)

    # declarations

    def emit_decl_Import(self, decl: ast.Import) -> None:
        ref = decl.ref
        if ref.attr is None:
            line = f"import {ref.modname}"
            name = ref.modname
        else:
            line = f"from {ref.modname} import {ref.attr}"
            name = ref.attr
        if decl.asname != name:
            line += f" as {decl.asname}"
        self.wl(line)

    def emit_decl_GlobalFuncDef(self, decl: ast.GlobalFuncDef) -> None:
        self.emit_stmt(decl.funcdef)

    def emit_decl_GlobalClassDef(self, decl: ast.GlobalClassDef) -> None:
        self.emit_stmt(decl.classdef)

    def emit_decl_GlobalVarDef(self, decl: ast.GlobalVarDef) -> None:
        vardef = decl.vardef
        name = vardef.name.value
        has_type = not isinstance(vardef.type, ast.Auto)
        t = self.fmt_expr(vardef.type) if has_type else ""
        if vardef.value is not None:
            v = self.fmt_expr(vardef.value)
            if has_type:
                self.wl(f"var {name}: {t} = {v}")
            else:
                self.wl(f"var {name} = {v}")
        else:
            self.wl(f"var {name}: {t}")

    # statements

    def get_vartype_to_declare_maybe(self, varname: str) -> Optional[str]:
        frameinfo = self.scope_stack[-1]
        sym = frameinfo.lookup(varname)
        if (
            self.w_func is not None
            and self.w_func.stage not in ("parsed", "astcompiled")
            and sym.frame_depth == 0
            and varname not in self.vars_declared
        ):
            assert self.w_func.locals_types_w is not None
            w_T = self.w_func.locals_types_w[varname]
            t = self.fmt_w_obj(w_T)
            self.vars_declared.add(varname)
            return t
        return None

    def emit_stmt_FuncDef(self, funcdef: ast.FuncDef) -> None:
        name = funcdef.name
        paramlist = []
        for funcarg in funcdef.args:
            n = funcarg.name
            t = self.fmt_expr(funcarg.type)
            paramlist.append(f"{n}: {t}")
        params = ", ".join(paramlist)
        ret = self.fmt_expr(funcdef.return_type)
        self.scope_stack.append(funcdef.frameinfo)
        self.wl(f"def {name}({params}) -> {ret}:")
        with self.out.indent():
            for stmt in funcdef.body.body:
                self.emit_stmt(stmt)
        self.scope_stack.pop()

    def emit_stmt_ClassDef(self, classdef: ast.ClassDef) -> None:
        assert classdef.kind == "struct", "IMPLEMENT ME"
        name = classdef.name
        self.scope_stack.append(classdef.frameinfo)
        self.wl("@struct")
        self.wl(f"class {name}:")
        with self.out.indent():
            for stmt in classdef.body.body:
                self.emit_stmt(stmt)
        self.scope_stack.pop()

    def emit_stmt_Pass(self, stmt: ast.Pass) -> None:
        self.wl("pass")

    def emit_stmt_Break(self, stmt: ast.Break) -> None:
        self.wl("break")

    def emit_stmt_Continue(self, stmt: ast.Continue) -> None:
        self.wl("continue")

    def emit_BlockExpr_inline_maybe(self, expr: ast.Expr) -> ast.Expr:
        """
        If `expr` is a BlockExpr, emit its body as normal statements and return its
        value.

        This is safe only for stmts whose expr is the only thing which is evaluated by
        the stmt itsels, like StmtExpr, Return and Assign.
        """
        while True:
            if isinstance(expr, ast.DesugaredExpr) and not self.is_pretty(expr.rule):
                expr = expr.lowered
            elif isinstance(expr, ast.BlockExpr):
                for stmt in expr.body:
                    self.emit_stmt(stmt)
                expr = expr.value
            else:
                return expr

    def emit_stmt_Return(self, ret: ast.Return) -> None:
        value = self.emit_BlockExpr_inline_maybe(ret.value)
        v = self.fmt_expr(value)
        self.wl(f"return {v}")

    def emit_stmt_Assign(self, assign: ast.Assign) -> None:
        if isinstance(assign.target, ast.SingleTarget):
            varname = assign.target.name.value
            t = self.get_vartype_to_declare_maybe(varname)
            v = self.fmt_expr(assign.value)
            if t is not None:
                self.wl(f"{varname}: {t} = {v}")
            else:
                self.wl(f"{varname} = {v}")
        else:
            unpack = assign.target
            assert isinstance(unpack, ast.UnpackTarget)
            names = []
            for tt in unpack.targets:
                assert isinstance(tt, ast.SingleTarget)
                names.append(tt.name.value)
            targets = ", ".join(names)
            v = self.fmt_expr(assign.value)
            self.wl(f"{targets} = {v}")

    def emit_stmt_AssignLocal(self, assign: ast.AssignLocal) -> None:
        varname = assign.expr.sym.slot_name
        value = self.emit_BlockExpr_inline_maybe(assign.expr.value)
        t = self.get_vartype_to_declare_maybe(varname)
        v = self.fmt_expr(value)
        if self.is_pretty("assign"):
            if t is not None:
                self.wl(f"{varname}: {t} = {v}")
            else:
                self.wl(f"{varname} = {v}")
        else:
            self.wl(f"AssignLocal({varname} := {v})")

    def emit_stmt_AssignUnpack(self, assign: ast.AssignUnpack) -> None:
        targets = ", ".join(t.value for t in assign.targets)
        v = self.fmt_expr(assign.value)
        self.wl(f"{targets} = {v}")

    def emit_stmt_AssignCell(self, assign: ast.AssignCell) -> None:
        varname = (
            self.fmt_fqn(assign.expr.target_fqn)
            if assign.expr.target_fqn is not None
            else assign.expr.sym.slot_name
        )
        value = self.emit_BlockExpr_inline_maybe(assign.expr.value)
        v = self.fmt_expr(value)
        if self.is_pretty("assign"):
            self.wl(f"{varname} = {v}")
        else:
            self.wl(f"AssignCell({varname} := {v})")

    def emit_stmt_AugAssign(self, node: ast.AugAssign) -> None:
        varname = node.target.value
        op = node.op
        v = self.fmt_expr(node.value)
        self.wl(f"{varname} {op}= {v}")

    def emit_stmt_SetAttr(self, node: ast.SetAttr) -> None:
        t = self.fmt_expr(node.target)
        a = node.attr.value
        v = self.fmt_expr(node.value)
        self.wl(f"{t}.{a} = {v}")

    def emit_stmt_AugSetAttr(self, node: ast.AugSetAttr) -> None:
        t = self.fmt_expr(node.target)
        a = node.attr.value
        v = self.fmt_expr(node.value)
        self.wl(f"{t}.{a} {node.op}= {v}")

    def emit_stmt_SetItem(self, node: ast.SetItem) -> None:
        t = self.fmt_expr(node.target)
        arglist = [self.fmt_expr(arg) for arg in node.args]
        args = ", ".join(arglist)
        v = self.fmt_expr(node.value)
        self.wl(f"{t}[{args}] = {v}")

    def emit_stmt_AugSetItem(self, node: ast.AugSetItem) -> None:
        t = self.fmt_expr(node.target)
        arglist = [self.fmt_expr(arg) for arg in node.args]
        args = ", ".join(arglist)
        v = self.fmt_expr(node.value)
        self.wl(f"{t}[{args}] {node.op}= {v}")

    def emit_stmt_VarDef(self, vardef: ast.VarDef) -> None:
        varname = vardef.sym.slot_name
        is_auto = isinstance(vardef.type, ast.Auto)
        if is_auto:
            if vardef.value is None:
                self.wl(f"{varname}: auto")
            else:
                v = self.fmt_expr(vardef.value)
                self.wl(f"{varname} = {v}")
        else:
            t = self.fmt_expr(vardef.type)
            if vardef.value:
                v = self.fmt_expr(vardef.value)
                self.wl(f"{varname}: {t} = {v}")
            else:
                self.wl(f"{varname}: {t}")
        self.vars_declared.add(varname)

    def emit_stmt_StmtExpr(self, stmt: ast.StmtExpr) -> None:
        value = self.emit_BlockExpr_inline_maybe(stmt.value)
        v = self.fmt_expr(value)
        self.wl(f"{v}")

    def emit_stmt_While(self, while_node: ast.While) -> None:
        test = self.fmt_expr(while_node.test)
        self.wl(f"while {test}:")
        with self.out.indent():
            for stmt in while_node.body.body:
                self.emit_stmt(stmt)

    def emit_stmt_DesugaredStmt(self, stmt: ast.DesugaredStmt) -> None:
        if self.is_pretty(stmt.rule):
            self.emit_stmt(stmt.surface.stmt)
        else:
            for lowered in stmt.lowered:
                self.emit_stmt(lowered)

    def emit_stmt_ForUnroll(self, for_node: ast.ForUnroll) -> None:
        target = for_node.target.value
        iter_expr = self.fmt_expr(for_node.iter)
        self.wl(f"for {target} in {iter_expr}:")
        with self.out.indent():
            for stmt in for_node.body.body:
                self.emit_stmt(stmt)

    def emit_stmt_For(self, for_node: ast.For) -> None:
        target = for_node.target.value
        iter_expr = self.fmt_expr(for_node.iter)
        self.wl(f"for {target} in {iter_expr}:")
        with self.out.indent():
            for stmt in for_node.body.body:
                self.emit_stmt(stmt)

    def emit_stmt_If(self, if_node: ast.If) -> None:
        test = self.fmt_expr(if_node.test)
        comment = f"  # {if_node.comment}" if if_node.comment else ""
        self.wl(f"if {test}:{comment}")
        with self.out.indent():
            for stmt in if_node.then.body:
                self.emit_stmt(stmt)
        if if_node.else_.body:
            self.wl("else:")
            with self.out.indent():
                for stmt in if_node.else_.body:
                    self.emit_stmt(stmt)

    def emit_stmt_Raise(self, raise_node: ast.Raise) -> None:
        exc = self.fmt_expr(raise_node.exc)
        self.wl(f"raise {exc}")

    def emit_stmt_Assert(self, assert_node: ast.Assert) -> None:
        test = self.fmt_expr(assert_node.test)

        if assert_node.msg is not None:
            msg = self.fmt_expr(assert_node.msg)
            self.wl(f"assert {test}, {msg}")
        else:
            self.wl(f"assert {test}")

    # expressions

    def fmt_expr_Auto(self, node: ast.Auto) -> str:
        # this should never happen when formatting a module using the SPy backend
        # (because ast.Auto is special-cased by emit_stmt_VarDef, but it happens when
        # using the HTML backend (because it unconditionally formats ALL the ast.Expr,
        # including ast.Auto).
        return ""

    def fmt_expr_Const(self, const: ast.Const) -> str:
        vm = self.vm
        w_T = const.w_T
        w_val = const.w_val
        if w_T is B.w_bool:
            return repr(vm.unwrap_bool(w_val))
        elif w_T is B.w_i32:
            return repr(int(vm.unwrap_i32(w_val)))
        elif w_T is B.w_f64:
            return repr(float(vm.unwrap_f64(w_val)))
        elif w_T is B.w_f32:
            return f"f32({float(vm.unwrap_f32(w_val))})"
        elif w_T is B.w_complex128:
            return repr(vm.unwrap_complex128(w_val))
        elif w_T in (B.w_i8, B.w_u8, B.w_u32, B.w_i64, B.w_u64):
            val = vm.unwrap(w_val)
            prefix = self.IPREFIX[type(val)]
            return f"{prefix}({int(val)})"
        elif w_T is TYPES.w_NoneType:
            assert w_val is B.w_None
            return "None"
        elif isinstance(w_val, W_Ptr):
            assert w_val.addr == 0, "only NULL ptrs can be constants"
            return self.fmt_fqn(w_val.w_T.fqn.join("NULL"))
        elif w_T is TYPES.w_Loc:
            assert isinstance(w_val, W_Loc)
            r = w_val.loc._repr()
            return f"Loc('{r}')"
        else:
            raise NotImplementedError(f"WIP: {w_T}")

    IPREFIX = {cls: name for name, cls in Parser.ITYPES.items()}

    def fmt_expr_Literal(self, const: ast.Literal) -> str:
        # for prefixed literals the value is a fixedint, whose repr is e.g.
        # "Int32(42)"; emit the SPy source form i32(42) instead
        val = const.value
        if isinstance(val, FixedInt):
            prefix = self.IPREFIX[type(val)]
            return f"{prefix}({int(val)})"
        return repr(val)

    def fmt_expr_StrLiteral(self, const: ast.StrLiteral) -> str:
        return repr(const.value)

    def fmt_expr_BytesLiteral(self, const: ast.BytesLiteral) -> str:
        return repr(const.value)

    def fmt_expr_FQNConst(self, const: ast.FQNConst) -> str:
        # hack hack hack: in case of prebuilt exceptions, let's emit a more
        # readable form. This is needed because for now raise supports only
        # blue exceptions, and so all of them are turned into FQNConst.
        w_val = self.vm.lookup_global_maybe(const.fqn)
        if isinstance(w_val, W_Exception):
            t = self.vm.dynamic_type(w_val).fqn.symbol_name  # e.g. 'Exception'
            m = w_val.message
            return f"{t}({m!r})"
        return self.fmt_fqn(const.fqn)

    def fmt_expr_Name(self, name: ast.Name) -> str:
        return name.id

    def fmt_expr_PoisonExpr(self, node: ast.PoisonExpr) -> str:
        if self.is_pretty("poison"):
            # re-emit the original offending source text
            return node.loc.get_src()
        return f"PoisonExpr({node.err.w_exc.message!r})"

    def fmt_expr_NameImportRef(self, name: ast.NameImportRef) -> str:
        if self.is_pretty("name"):
            return name.sym.slot_name
        return f"ImportRef({name.sym.slot_name})"

    def fmt_expr_NameLocalDirect(self, name: ast.NameLocalDirect) -> str:
        if self.is_pretty("name"):
            return name.sym.slot_name
        return f"LocalDirect({name.sym.slot_name})"

    def fmt_expr_NameLocalCell(self, name: ast.NameLocalCell) -> str:
        if self.is_pretty("name"):
            return name.sym.slot_name
        return f"LocalCell({name.sym.slot_name})"

    def fmt_expr_NameOuterDirect(self, name: ast.NameOuterDirect) -> str:
        if self.is_pretty("name"):
            return name.sym.slot_name
        return f"OuterDirect({name.sym.slot_name})"

    def fmt_expr_NameOuterCell(self, name: ast.NameOuterCell) -> str:
        if name.fqn is not None:
            varname = self.fmt_fqn(name.fqn)
        else:
            varname = name.sym.slot_name
        if self.is_pretty("name"):
            return varname
        return f"OuterCell({varname})"

    def fmt_expr_BinOp(self, binop: ast.BinOp) -> str:
        l = self.fmt_expr(binop.left)
        r = self.fmt_expr(binop.right)
        lprec = self.precedence_of(binop.left)
        rprec = self.precedence_of(binop.right)
        # a same-precedence operand on the side opposite the associativity
        # would be regrouped if we printed it without parens (e.g. `a - (b - c)`
        # must not become `a - b - c`), so we parenthesize it.
        if lprec < binop.precedence:
            l = f"({l})"
        elif lprec == binop.precedence and binop.associativity == "R":
            l = f"({l})"
        if rprec < binop.precedence:
            r = f"({r})"
        elif rprec == binop.precedence and binop.associativity == "L":
            r = f"({r})"
        return f"{l} {binop.op} {r}"

    def fmt_expr_CmpOp(self, op: ast.CmpOp) -> str:
        l = self.fmt_expr(op.left)
        r = self.fmt_expr(op.right)
        if self.precedence_of(op.left) < op.precedence:
            l = f"({l})"
        if self.precedence_of(op.right) < op.precedence:
            r = f"({r})"
        return f"{l} {op.op} {r}"

    def fmt_expr_And(self, op: ast.And) -> str:
        l = self.fmt_expr(op.left)
        r = self.fmt_expr(op.right)
        if self.precedence_of(op.left) < op.precedence:
            l = f"({l})"
        if self.precedence_of(op.right) < op.precedence:
            r = f"({r})"
        return f"{l} and {r}"

    def fmt_expr_Or(self, op: ast.Or) -> str:
        l = self.fmt_expr(op.left)
        r = self.fmt_expr(op.right)
        if self.precedence_of(op.left) < op.precedence:
            l = f"({l})"
        if self.precedence_of(op.right) < op.precedence:
            r = f"({r})"
        return f"{l} or {r}"

    def fmt_expr_UnaryOp(self, unary: ast.UnaryOp) -> str:
        v = self.fmt_expr(unary.value)
        if self.precedence_of(unary.value) < unary.precedence:
            v = f"({v})"
        sep = " " if unary.op == "not" else ""
        return f"{unary.op}{sep}{v}"

    def fmt_expr_DesugaredExpr(self, expr: ast.DesugaredExpr) -> str:
        if self.is_pretty(expr.rule):
            return self.fmt_expr(expr.surface.expr)
        return self.fmt_expr(expr.lowered)

    def fmt_expr_JoinedStr(self, fstring: ast.JoinedStr) -> str:
        return 'f"' + self._fmt_fstring_body(fstring) + '"'

    def _fmt_fstring_body(self, fstring: ast.JoinedStr) -> str:
        parts: list[str] = []
        for item in fstring.items:
            if isinstance(item, ast.StrLiteral):
                # repr() escapes the single quote if it picks `'` as the delimiter.
                # We use `"`, so we swap the escaping.
                r = repr(item.value)
                text = r[1:-1]
                if r[0] == "'":
                    text = text.replace("\\'", "'").replace('"', '\\"')
                parts.append(text.replace("{", "{{").replace("}", "}}"))
            else:
                parts.append(self._fmt_FormattedExpr(item))
        return "".join(parts)

    def _fmt_FormattedExpr(self, item: ast.FormattedExpr) -> str:
        value = self.fmt_expr(item.value)
        conversion = f"!{item.conversion}" if item.conversion else ""
        spec = ""
        if item.format_spec is not None:
            spec = ":" + self._fmt_fstring_body(item.format_spec)
        return "{" + value + conversion + spec + "}"

    def fmt_expr_BlockExpr(self, block: ast.BlockExpr) -> str:
        b = SPyBackend(self.vm, pretty_rules=self.pretty_rules)
        b.w_func = self.w_func
        b.scope_stack = self.scope_stack
        b.vars_declared = self.vars_declared
        for stmt in block.body:
            b.emit_stmt(stmt)
        parts = [l for l in b.out.build().splitlines() if l]
        parts.append(self.fmt_expr(block.value))
        return "__block__(" + "; ".join(parts) + ")"

    def fmt_expr_AssignExpr(self, assignexpr: ast.AssignExpr) -> str:
        return self._fmt_assignexpr(
            assignexpr.target.value, assignexpr.value, assignexpr.precedence
        )

    def fmt_expr_AssignExprLocal(self, assignexpr: ast.AssignExprLocal) -> str:
        return self._fmt_assignexpr(
            assignexpr.sym.slot_name, assignexpr.value, assignexpr.precedence
        )

    def fmt_expr_AssignExprCell(self, assignexpr: ast.AssignExprCell) -> str:
        target = (
            self.fmt_fqn(assignexpr.target_fqn)
            if assignexpr.target_fqn is not None
            else assignexpr.sym.slot_name
        )
        return self._fmt_assignexpr(target, assignexpr.value, assignexpr.precedence)

    def _fmt_assignexpr(
        self, target: str, value_expr: ast.Expr, precedence: int
    ) -> str:
        value = self.fmt_expr(value_expr)
        if self.precedence_of(value_expr) < precedence:
            value = f"({value})"
        return f"{target} := {value}"

    # special cases
    FQN2BinOp = {
        FQN("operator::i32_add"): "+",
        FQN("operator::i32_sub"): "-",
        FQN("operator::i32_mul"): "*",
        FQN("operator::i32_div"): "/",
        FQN("operator::i32_floordiv"): "//",
        FQN("operator::f64_add"): "+",
        FQN("operator::f64_sub"): "-",
        FQN("operator::f64_mul"): "*",
        FQN("operator::f64_div"): "/",
        FQN("operator::f64_floordiv"): "//",
    }

    FQN2CmpOp = {
        FQN("operator::i32_eq"): "==",
        FQN("operator::i32_ne"): "!=",
        FQN("operator::i32_lt"): "<",
        FQN("operator::i32_le"): "<=",
        FQN("operator::i32_gt"): ">",
        FQN("operator::i32_ge"): ">=",
        FQN("operator::f64_eq"): "==",
        FQN("operator::f64_ne"): "!=",
        FQN("operator::f64_lt"): "<",
        FQN("operator::f64_le"): "<=",
        FQN("operator::f64_gt"): ">",
        FQN("operator::f64_ge"): ">=",
    }

    def pprint_call_maybe(self, call: ast.Call) -> Optional[str]:
        if not isinstance(call.func, ast.FQNConst):
            # don't pretty print
            return None
        fqn = call.func.fqn

        if self.is_pretty("op") and self.is_operator_call(call):
            # `operator::i32_add`(a, b) --> "a + b"
            return self.fmt_expr(self.xform_call_binop(call))
        elif self.is_pretty("raise") and fqn == FQN("operator::raise"):
            # `operator::raise('TypeError', ...)` -->."raise TypeError(...)"
            assert len(call.args) == 4
            etype, msg, fname, lineno = call.args
            assert isinstance(etype, ast.StrLiteral)
            assert isinstance(msg, ast.StrLiteral)
            assert isinstance(fname, ast.StrLiteral)
            assert isinstance(lineno, ast.Const)
            E = etype.value
            m = self.fmt_expr(msg)
            # show only the last part of the filename
            f = fname.value.split("/")[-1]
            l = int(self.vm.unwrap_i32(lineno.w_val))
            if m == "''":
                return f"raise {etype.value} # /.../{f}:{l}"
            else:
                return f"raise {etype.value}({m}) # /.../{f}:{l}"
        return None

    def fmt_expr_Call(self, call: ast.Call) -> str:
        if res := self.pprint_call_maybe(call):
            # pretty print
            return res
        else:
            # standard case
            name = self.fmt_expr(call.func)
            arglist = [self.fmt_expr(arg) for arg in call.args]
            args = ", ".join(arglist)
            return f"{name}({args})"

    def fmt_expr_CallMethod(self, callm: ast.CallMethod) -> str:
        t = self.fmt_expr(callm.target)
        m = callm.method.value
        arglist = [self.fmt_expr(arg) for arg in callm.args]
        args = ", ".join(arglist)
        return f"{t}.{m}({args})"

    def fmt_expr_GetItem(self, getitem: ast.GetItem) -> str:
        v = self.fmt_expr(getitem.value)
        arglist = [self.fmt_expr(arg) for arg in getitem.args]
        args = ", ".join(arglist)
        return f"{v}[{args}]"

    def fmt_expr_GetAttr(self, node: ast.GetAttr) -> str:
        v = self.fmt_expr(node.value)
        return f"{v}.{node.attr.value}"

    def fmt_expr_List(self, node: ast.List) -> str:
        itemlist = [self.fmt_expr(it) for it in node.items]
        items = ", ".join(itemlist)
        return f"[{items}]"

    def fmt_expr_Tuple(self, node: ast.Tuple) -> str:
        itemlist = [self.fmt_expr(it) for it in node.items]
        items = ", ".join(itemlist)
        return f"({items})"

    def fmt_expr_Slice(self, node: ast.Slice) -> str:
        (start, stop, step) = [
            self.fmt_expr(exp) for exp in (node.start, node.stop, node.step)
        ]

        def hide_none(val: str) -> str:
            return val if val != "None" else ""

        return f"{hide_none(start)}:{hide_none(stop)}{f':{step}' if hide_none(step) else ''}"

    def fmt_expr_Dict(self, node: ast.Dict) -> str:
        pairs = [
            f"{self.fmt_expr(kv.key)}: {self.fmt_expr(kv.value)}" for kv in node.items
        ]
        return "{" + ", ".join(pairs) + "}"
