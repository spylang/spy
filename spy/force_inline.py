"""
Helpers for @force_inline: validation and inlining mechanics.
"""

from typing import TYPE_CHECKING

from spy import ast
from spy.analyze.sym import FrameInfo, Symbol
from spy.errors import SPyError
from spy.rename import rename_syms
from spy.vm.b import B
from spy.vm.function import W_ASTFunc
from spy.vm.primitive import TYPES

if TYPE_CHECKING:
    from spy.vm.object import W_Type
    from spy.vm.vm import SPyVM


def validate_force_inline(w_func: W_ASTFunc) -> None:
    stmts = w_func.funcdef.body.body
    last_stmt = stmts[-1] if stmts else None
    returns_none = w_func.w_functype.w_restype is TYPES.w_NoneType
    if not returns_none and not isinstance(last_stmt, ast.Return):
        err = SPyError(
            "W_TypeError",
            "@force_inline requires a single tail return",
        )
        err.add("error", "missing `return` at the end of the body", w_func.def_loc)
        raise err

    for ret in w_func.funcdef.walk(ast.Return):
        if ret is not last_stmt:
            err = SPyError(
                "W_TypeError",
                "@force_inline requires a single tail return",
            )
            err.add(
                "error",
                "`return` must be the last statement of the body",
                ret.loc,
            )
            raise err


class InlineResult:
    block: ast.BlockExpr
    new_locals_types_w: "dict[str, W_Type]"

    def __init__(
        self,
        block: ast.BlockExpr,
        new_locals_types_w: "dict[str, W_Type]",
    ) -> None:
        self.block = block
        self.new_locals_types_w = new_locals_types_w


def inline_call(
    vm: "SPyVM",
    caller_op: ast.Node,
    caller_frameinfo: FrameInfo,
    w_callee: W_ASTFunc,
    real_args: list[ast.Expr],
) -> InlineResult:
    """
    Build a BlockExpr that inlines the callee at the call site.
    w_callee must already be at stage == "redshifted".

    Variables used by the callee are alpha-renamed and placed into caller_frameinfo.
    """
    assert w_callee.stage == "redshifted"

    assert w_callee.locals_types_w is not None
    new_locals_types_w: dict[str, "W_Type"] = {}

    functype = w_callee.w_functype
    funcdef_args = w_callee.funcdef.args

    # alpha-rename the callee locals into the caller frameinfo
    rename: dict[Symbol, Symbol] = {}  # old -> new
    for sym in w_callee.funcdef.frameinfo._symbols.values():
        if not sym.is_local or sym.src_name.startswith("@"):
            continue
        rename[sym] = caller_frameinfo.add_fresh_sym(sym)
    renamed_slots = {old.slot_name: new.slot_name for old, new in rename.items()}

    param_assigns: list[ast.Stmt] = []
    for i, (func_param, funcdef_arg) in enumerate(zip(functype.params, funcdef_args)):
        old_slot_name = funcdef_arg.sym.slot_name
        new_slot_name = renamed_slots[old_slot_name]
        new_locals_types_w[new_slot_name] = func_param.w_T
        param_sym = rename[funcdef_arg.sym]

        param_assigns.append(
            ast.AssignLocal.make(caller_op.loc, param_sym, real_args[i], func_param.w_T)
        )

    for old_slot_name, w_T in w_callee.locals_types_w.items():
        if old_slot_name.startswith("@"):
            continue  # skip @return and other internal names
        new_slot_name = renamed_slots[old_slot_name]
        if new_slot_name not in new_locals_types_w:
            new_locals_types_w[new_slot_name] = w_T

    new_body = rename_syms(w_callee.funcdef.body, rename, caller_frameinfo)
    assert isinstance(new_body, ast.Block)
    renamed_body = new_body.body

    last_stmt = renamed_body[-1] if renamed_body else None
    if isinstance(last_stmt, ast.Return):
        stmts_before_return = renamed_body[:-1]
        result_value = last_stmt.value
    else:
        stmts_before_return = renamed_body
        result_value = ast.Const(caller_op.loc, B.w_None, w_T=TYPES.w_NoneType)

    body = [*param_assigns, *stmts_before_return]
    block = ast.BlockExpr(
        loc=caller_op.loc,
        body=body,
        value=result_value,
        w_T=w_callee.w_functype.w_restype,
    )
    return InlineResult(block, new_locals_types_w)
