from typing import TYPE_CHECKING, Literal, Optional

from fixedint import FixedInt

from spy import ast
from spy.analyze.sym import Color, Symbol
from spy.errors import SPyError
from spy.force_inline import inline_call
from spy.fqn import FQN
from spy.linearize import IMMEDIATE_EXPRS
from spy.location import Loc
from spy.rename import rename_syms
from spy.util import magic_dispatch
from spy.vm.astframe import ASTFrame
from spy.vm.b import B
from spy.vm.cell import W_Cell
from spy.vm.exc import W_Exception, W_StaticError
from spy.vm.function import LocalVar, W_ASTFunc, W_Func
from spy.vm.modules.__spy__ import SPY
from spy.vm.modules.__spy__.interp_dict import W_InterpDict
from spy.vm.modules.__spy__.interp_tuple import W_InterpTuple
from spy.vm.modules.__spy__.unroll_iterator import W_UnrollIterator
from spy.vm.modules._simd import W_Simd, W_SimdType
from spy.vm.modules.types import TYPES
from spy.vm.modules.unsafe.misc import W_Align
from spy.vm.modules.unsafe.ptr import W_Ptr
from spy.vm.object import W_Object, W_Type
from spy.vm.opimpl import ArgSpec, W_OpImpl
from spy.vm.opspec import W_MetaArg
from spy.vm.struct import W_Struct

if TYPE_CHECKING:
    from spy.vm.vm import SPyVM

ErrorMode = Literal["eager", "lazy", "warn"]

# Nodes that we can safely remove from the redshifted ASTs because they are guaranteed
# not to have any side effect, and they don't have any children.
TRIVIALLY_SIDE_EFFECT_FREE_EXPRS = IMMEDIATE_EXPRS + (
    ast.NameImportRef,
    ast.NameLocalDirect,
    ast.NameLocalCell,
    ast.NameOuterDirect,
    ast.NameOuterCell,
)


def is_immediate(expr: ast.Expr) -> bool:
    if isinstance(expr, ast.ResugaredExpr):
        return is_immediate(expr.lowered)
    if isinstance(expr, ast.Tuple):
        return all(is_immediate(item) for item in expr.items)
    return isinstance(expr, IMMEDIATE_EXPRS)


def is_trivially_side_effect_free(vm: "SPyVM", expr: ast.Expr) -> bool:
    if isinstance(expr, ast.ResugaredExpr):
        return is_trivially_side_effect_free(vm, expr.lowered)
    if isinstance(expr, ast.Tuple):
        return all(is_trivially_side_effect_free(vm, item) for item in expr.items)
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.FQNConst):
        # A call to a pure function with side-effect-free args is side-effect-free.
        # This happens e.g. when we invoke MyStruct.__make__(1, 2, 3). See
        # test_doppler.py::test_blue_struct_assign_no_dead_code.
        w_func = vm.lookup_global(expr.func.fqn)
        return (
            isinstance(w_func, W_Func)
            and w_func.is_pure()
            and all(is_trivially_side_effect_free(vm, arg) for arg in expr.args)
        )
    return isinstance(expr, TRIVIALLY_SIDE_EFFECT_FREE_EXPRS)


def redshift(vm: "SPyVM", w_func: W_ASTFunc, error_mode: ErrorMode) -> W_ASTFunc:
    dop = DopplerFrame(vm, w_func, error_mode)
    return dop.redshift()


def make_const(vm: "SPyVM", loc: Loc, w_val: W_Object) -> ast.Expr:
    """
    Create an AST node to represent a constant of the given w_val.

    For primitive types, we use ast.Const (an IR-only typed node).
    For non primitive types, we assign an unique FQN to the w_val, and we
    return ast.FQNConst.
    """
    res: ast.Expr
    w_T = vm.dynamic_type(w_val)
    if w_T in (
        B.w_i32,
        B.w_i64,
        B.w_u64,
        B.w_i8,
        B.w_u8,
        B.w_u32,
        B.w_f32,
        B.w_f64,
        B.w_complex128,
        B.w_bool,
        TYPES.w_NoneType,
    ):
        res = ast.Const(loc, w_val, w_T=w_T)

    elif w_T is B.w_str:
        value = vm.unwrap_str(w_val)
        res = ast.StrLiteral(loc, value, w_T=w_T)

    elif w_T is B.w_bytes:
        value = vm.unwrap(w_val)
        assert isinstance(value, bytes)
        res = ast.BytesLiteral(loc, value, w_T=w_T)

    elif w_T is SPY.w_interp_tuple:
        assert isinstance(w_val, W_InterpTuple)
        items = [make_const(vm, loc, w_item) for w_item in w_val.items_w]
        res = ast.Tuple(loc, items, w_T=w_T)

    elif vm.is_tuple_type(w_T) and not vm.is_specialized_tuple_type(w_T):
        # tuples are special-cased and transformed into a syntactical ast.Tuple
        # node. This is mostly done to improve the readability of the redshifted output,
        # but it's not strictly necessary, as tuples are _also_ structs and they would
        # be handled by the next `elif`. The difference is more or less this:
        #    (1, 2, "hello")
        # vs
        #    `tuple[i32, i32, str]::__make__`(1, 2, 'hello')
        #
        # Note that specialized tuples don't take the shortcut and they are rendered
        # redshifted as normal structs
        assert isinstance(w_val, W_Struct)
        n = len(w_val.values_w)  # length of the tuple
        items_w = [w_val.values_w[f"_item{i}"] for i in range(n)]
        items = [make_const(vm, loc, w_item) for w_item in items_w]
        res = ast.Tuple(loc, items, w_T=w_T)

    elif isinstance(w_val, W_Struct):
        w_make = vm.lookup_global(w_T.fqn.join("__make__"))
        args = [
            make_const(vm, loc, w_val.values_w[w_field.name])
            for w_field in w_val.w_structtype.iterfields_w()
        ]
        res = ast.Call(loc, make_const(vm, loc, w_make), args, w_T=w_T)

    elif isinstance(w_val, W_Ptr):
        res = ast.Const(loc, w_val, w_T=w_T)

    elif w_T is TYPES.w_Loc:
        # interp-level only, should not survive redshifting
        res = ast.Const(loc, w_val, w_T=w_T)

    elif isinstance(w_val, W_Align):
        # interp-level only: it can appear as an argument of a blue call such
        # as gc_ptr[T, align(N)], but it never survives redshifting
        res = ast.Const(loc, w_val, w_T=w_T)

    elif isinstance(w_val, W_Exception):
        # interp-level only, should not survive redshifting
        res = ast.Const(loc, w_val, w_T=w_T)

    elif isinstance(w_val, W_InterpDict):
        # interp-level only, should not survive redshifting
        res = ast.Const(loc, w_val, w_T=w_T)

    elif isinstance(w_val, W_MetaArg):
        # <ai>interp-level only: it shows up when unpacking an interp_tuple of
        # MetaArgs, e.g. `m0, m1 = args_m` in a metafunc. The getter returns it as a
        # closure constant, and it never survives redshifting.</ai>
        res = ast.Const(loc, w_val, w_T=w_T)

    elif isinstance(w_val, W_UnrollIterator):
        # interp-level only: it is consumed by `for x in unroll(seq)` and it never
        # survives redshifting
        res = ast.Const(loc, w_val, w_T=w_T)

    elif isinstance(w_val, W_Simd):
        # a constant SIMD vector: rebuild it as a call to __make__ with constant
        # lanes, which the C backend renders as a compound literal
        assert isinstance(w_T, W_SimdType)
        w_make = vm.lookup_global(w_T.fqn.join("__make__"))
        assert isinstance(w_make, W_Func)
        func = ast.FQNConst(loc, w_make.fqn, w_T=vm.dynamic_type(w_make))
        args = [make_const(vm, loc, w_lane) for w_lane in w_val.lanes_w]
        res = ast.Call(loc, func, args, w_T=w_T)

    else:
        # this is a non-primitive prebuilt constant.
        fqn = vm.make_fqn_const(w_val)
        res = ast.FQNConst(loc, fqn, w_T=w_T)

    if vm.ast_color_map is not None:
        vm.ast_color_map[res] = "blue"
    return res


def unmake_const_maybe(vm: "SPyVM", expr: ast.Expr) -> Optional[W_Object]:
    """
    The inverse of make_const: if `expr` is a constant AST node, return its
    W_Object value. Otherwise return None.
    """
    if isinstance(expr, ast.Const):
        return expr.w_val
    elif isinstance(expr, ast.StrLiteral):
        return vm.wrap(expr.value)
    elif isinstance(expr, ast.FQNConst):
        return vm.lookup_global(expr.fqn)
    return None


class DopplerFrame(ASTFrame):
    """
    Perform redshift on a W_ASTFunc
    """

    shifted_expr: dict[ast.Expr, ast.Expr]
    shifted_stmts: dict[ast.Stmt, list[ast.Stmt]]
    shifted_block_bodies: dict[ast.BlockExpr, list[ast.Stmt]]
    opimpl: dict[ast.Node, W_OpImpl]
    error_mode: ErrorMode

    def __init__(self, vm: "SPyVM", w_func: W_ASTFunc, error_mode: ErrorMode) -> None:
        assert w_func.color == "red"
        super().__init__(vm, w_func, args_w=None)
        self.shifted_expr = {}
        self.shifted_stmts = {}
        self.shifted_block_bodies = {}
        self.opimpl = {}
        assert error_mode != "warn"
        self.error_mode = error_mode
        self._new_locals_types_w: dict[str, "W_Type"] = {}
        self._new_frameinfo = w_func.funcdef.frameinfo.copy()
        # when we encounter a deferred inference VarDef, we don't know its actual type
        # yet: we will discover it later on first assignment
        self._deferred_auto_vardefs: dict[str, ast.VarDef] = {}

    # overridden
    @property
    def redshifting(self) -> bool:
        return True

    def redshift(self) -> W_ASTFunc:
        assert self.w_func.stage == "astcompiled", "cannot redshift twice"
        self.w_func.stage = "redshifting"
        self.declare_arguments()
        funcdef = self.w_func.funcdef
        # fwdecl of types
        for stmt in funcdef.body.body:
            if isinstance(stmt, ast.ClassDef):
                self.fwdecl_ClassDef(stmt)

        new_body = self.shift_block(funcdef.body)

        new_funcdef = funcdef.replace(
            stage="redshifted",
            body=new_body,
            _frameinfo=self._new_frameinfo,
        )
        new_funcdef.assert_valid_at("redshifted")
        #
        new_fqn = self.w_func.fqn
        # all the non-local lookups are redshifted into constants, so the
        # closure will be empty
        new_closure = ()
        w_newfunctype = self.w_func.w_functype
        locals_types_w = {**self.get_locals_types_w(), **self._new_locals_types_w}
        w_newfunc = W_ASTFunc(
            fqn=new_fqn,
            closure=new_closure,
            w_functype=w_newfunctype,
            funcdef=new_funcdef,
            defaults_w=self.w_func.defaults_w,
            stage="redshifted",
            locals_types_w=locals_types_w,
            is_force_inline=self.w_func.is_force_inline,
            is_autogen=self.w_func.is_autogen,
            is_pure=self.w_func._is_pure,
        )
        # mark the original function as invalid
        self.w_func.replace_with(w_newfunc)
        return w_newfunc

    # =========

    # ==== statements ====

    def shift_stmt(self, stmt: ast.Stmt) -> list[ast.Stmt]:
        # shift a stmt and record it into shifted_stmts. Needed by ResugaredStmt.
        stmts = self._shift_stmt(stmt)
        self.shifted_stmts[stmt] = stmts
        return stmts

    def _shift_stmt(self, stmt: ast.Stmt) -> list[ast.Stmt]:
        try:
            stmts = magic_dispatch(self, "shift_stmt", stmt)
            # sanity check: after redshifting, ALL nodes should be typed
            for new_stmt in stmts:
                new_stmt.assert_fully_typed("this is probably a bug in redshift")
            return stmts
        except SPyError as err:
            if self.error_mode == "lazy" and err.match(W_StaticError):
                # turn the exception into a lazy "raise" statement
                self.vm.emit_warning(err)
                return self.make_raise_from_SPyError(stmt, err)
            else:
                # else, just raise the exception as usual
                raise

    def make_raise_from_SPyError(self, stmt: ast.Stmt, err: SPyError) -> list[ast.Stmt]:
        """
        Turn the given stmt into a "raise"
        """
        w_exc = err.w_exc
        w_T = self.vm.dynamic_type(w_exc)
        exc = ast.Const(loc=stmt.loc, w_val=w_exc, w_T=w_T)
        return self.shift_stmt(ast.Raise(exc=exc, loc=stmt.loc))

    def record_node_color(self, node: ast.Node, color: Color) -> None:
        if self.vm.ast_color_map is not None:
            self.vm.ast_color_map[node] = color

    def shift_stmt_Return(self, ret: ast.Return) -> list[ast.Stmt]:
        newvalue = self.eval_and_shift(ret.value, varname="@return")
        return [ret.replace(value=newvalue)]

    def shift_stmt_Pass(self, stmt: ast.Pass) -> list[ast.Stmt]:
        return [stmt]

    def shift_stmt_Break(self, stmt: ast.Break) -> list[ast.Stmt]:
        return [stmt]

    def shift_stmt_Continue(self, stmt: ast.Continue) -> list[ast.Stmt]:
        return [stmt]

    def _shift_blue_assign(self, shifted_value: ast.Expr) -> list[ast.Stmt]:
        """
        Redshift away an assignment to a blue local, but preserve the side effects
        of the value.
        """
        stmts: list[ast.Stmt] = []
        if isinstance(shifted_value, ast.BlockExpr):
            stmts += shifted_value.body
            shifted_value = shifted_value.value
        if not is_trivially_side_effect_free(self.vm, shifted_value):
            stmts.append(ast.StmtExpr(shifted_value.loc, shifted_value))
        return stmts

    def shift_stmt_VarDef(self, vardef: ast.VarDef) -> list[ast.Stmt]:
        # the frame is indexed by slot_name
        varname = vardef.sym.slot_name
        is_auto = isinstance(vardef.type, ast.Auto)
        self.exec_stmt_VarDef(vardef)

        if self.locals[varname].color == "blue":
            if vardef.value is None:
                return []
            return self._shift_blue_assign(self.shifted_expr[vardef.value])

        newname = vardef.name.as_typed_node()
        if is_auto and vardef.value is None:
            # deferred inference: the type will be fixed later, see
            # fix_deferred_inference_type.
            assert isinstance(vardef.type, ast.Auto)
            newvardef = vardef.replace(
                name=newname,
                type=vardef.type.as_typed_node(),
            )
            self._deferred_auto_vardefs[varname] = newvardef
            return [newvardef]
        elif is_auto:
            # use the actual type computed during type inference
            w_T = self.locals[varname].w_T
            assert isinstance(w_T, W_Type)
            newtype = make_const(self.vm, vardef.type.loc, w_T)
        else:
            newtype = self.shifted_expr[vardef.type]

        if vardef.value is None:
            newvalue = None
        else:
            newvalue = self.shifted_expr[vardef.value]
        return [vardef.replace(name=newname, type=newtype, value=newvalue)]

    def fix_deferred_inference_type(self, name: str, w_T: "W_Type") -> None:
        super().fix_deferred_inference_type(name, w_T)
        vardef = self._deferred_auto_vardefs.pop(name)
        vardef.type = make_const(self.vm, vardef.type.loc, w_T)

    def shift_stmt_AssignLocal(self, assign: ast.AssignLocal) -> list[ast.Stmt]:
        self.exec_stmt(assign)
        expr = assign.expr
        varname = expr.sym.slot_name
        lv = self.locals[varname]
        self.record_node_color(assign, lv.color)
        if lv.color == "blue":
            return self._shift_blue_assign(self.shifted_expr[expr.value])
        else:
            new_expr = self.shifted_expr[expr]
            return [assign.replace(expr=new_expr)]

    def shift_stmt_AssignCell(self, assign: ast.AssignCell) -> list[ast.Stmt]:
        self.exec_stmt(assign)
        new_expr = self.shifted_expr[assign.expr]
        return [assign.replace(expr=new_expr)]

    def shift_stmt_AssignUnpack(self, unpack: ast.AssignUnpack) -> list[ast.Stmt]:
        lowered: list[ast.Stmt] = []
        for stmt in self.desugar_AssignUnpack(unpack):
            lowered += self.shift_stmt(stmt)
        # ResugaredStmt:
        #   - surface: a, b = t
        #   - lowered: a = `tuple[i32, i32]::__get__item0__`(t)
        #              b = `tuple[i32, i32]::__get__item1__`(t)
        newtargets = [target.as_typed_node() for target in unpack.targets]
        newvalue = self.shifted_expr[unpack.value]
        surface = unpack.replace(targets=newtargets, value=newvalue)
        return [
            ast.ResugaredStmt(
                unpack.loc,
                rule="unpack",
                surface=ast.OpaqueStmt(surface),
                lowered=lowered,
            )
        ]

    def shift_stmt_SetAttr(self, node: ast.SetAttr) -> list[ast.Stmt]:
        self.exec_stmt(node)
        w_opimpl = self.opimpl[node]
        v_target = self.shifted_expr[node.target]
        v_attr = self.shifted_expr[node.attr]
        v_value = self.shifted_expr[node.value]
        call = self.shift_opimpl(node, w_opimpl, [v_target, v_attr, v_value])
        # ResugaredStmt:
        #   - surface: a.x = 1
        #   - lowered: setx(a, 1)
        surface = node.replace(target=v_target, value=v_value)
        return [
            ast.ResugaredStmt(
                node.loc,
                rule="metafunc",
                surface=ast.OpaqueStmt(surface),
                lowered=[ast.StmtExpr(node.loc, call)],
            )
        ]

    def shift_stmt_SetItem(self, node: ast.SetItem) -> list[ast.Stmt]:
        self.exec_stmt(node)
        w_opimpl = self.opimpl[node]
        v_target = self.shifted_expr[node.target]
        args_v = [self.shifted_expr[arg] for arg in node.args]
        v_value = self.shifted_expr[node.value]
        call = self.shift_opimpl(node, w_opimpl, [v_target] + args_v + [v_value])
        # ResugaredStmt:
        #   - surface: l[i] = x
        #   - lowered: `list[i32]::_setitem_int`(l, i, x)
        surface = node.replace(target=v_target, args=args_v, value=v_value)
        return [
            ast.ResugaredStmt(
                node.loc,
                rule="metafunc",
                surface=ast.OpaqueStmt(surface),
                lowered=[ast.StmtExpr(node.loc, call)],
            )
        ]

    def shift_stmt_StmtExpr(self, stmt: ast.StmtExpr) -> list[ast.Stmt]:
        newvalue = self.eval_and_shift(stmt.value)
        return [stmt.replace(value=newvalue)]

    def shift_body(self, body: list[ast.Stmt]) -> list[ast.Stmt]:
        newbody = []
        for stmt in body:
            newbody += self.shift_stmt(stmt)
        return newbody

    def shift_block(self, block: ast.Block) -> ast.Block:
        return block.replace(body=self.shift_body(block.body))

    def shift_stmt_ResugaredStmt(self, stmt: ast.ResugaredStmt) -> list[ast.Stmt]:
        # shift the lowered part as normal
        new_lowered = self.shift_body(stmt.lowered)

        # shift the surface: we want to preserve the structure, but replace inner stmts
        # and exprs with their shifted versions. This way we can show e.g. a "for" loop
        # with a redshifted body.
        surface = stmt.surface.stmt
        new_surface = magic_dispatch(self, "shift_surface", surface)
        if new_surface is None:
            # might happen in lazy error mode: if we got a StaticError and we turned it
            # into a `raise`, some of the surface nodes might be missing. In this case,
            # the only reasonable thing to do is to drop the surface entirely and just
            # return a lowered `raise`.  See test_for_lazy_error_in_iter.
            return new_lowered
        return [stmt.replace(lowered=new_lowered, surface=ast.OpaqueStmt(new_surface))]

    def shift_surface_For(self, surface: ast.For) -> Optional[ast.Stmt]:
        if surface.iter not in self.shifted_expr or not all(
            user_stmt in self.shifted_stmts for user_stmt in surface.body.body
        ):
            # got some lazy error, nothing to do
            return None
        new_body: list[ast.Stmt] = []
        for user_stmt in surface.body.body:
            new_body += self.shifted_stmts[user_stmt]
        return surface.replace(
            iter=self.shifted_expr[surface.iter],
            body=surface.body.replace(body=new_body),
        )

    def shift_surface_AugAssign(self, surface: ast.AugAssign) -> Optional[ast.Stmt]:
        if surface.value not in self.shifted_expr:
            # got some lazy error, nothing to do
            return None
        return surface.replace(value=self.shifted_expr[surface.value])

    def shift_surface_AugSetAttr(self, surface: ast.AugSetAttr) -> Optional[ast.Stmt]:
        if (
            surface.target not in self.shifted_expr
            or surface.value not in self.shifted_expr
        ):
            return None
        return surface.replace(
            target=self.shifted_expr[surface.target],
            value=self.shifted_expr[surface.value],
        )

    def shift_surface_AugSetItem(self, surface: ast.AugSetItem) -> Optional[ast.Stmt]:
        exprs = [surface.target, *surface.args, surface.value]
        if not all(expr in self.shifted_expr for expr in exprs):
            return None
        return surface.replace(
            target=self.shifted_expr[surface.target],
            args=[self.shifted_expr[arg] for arg in surface.args],
            value=self.shifted_expr[surface.value],
        )

    def shift_stmt_If(self, if_node: ast.If) -> list[ast.Stmt]:
        newtest = self.eval_and_shift(if_node.test, varname="@if")
        newthen = self.shift_block(if_node.then)
        newelse = self.shift_block(if_node.else_)
        return [if_node.replace(test=newtest, then=newthen, else_=newelse)]

    def shift_stmt_While(self, while_node: ast.While) -> list[ast.Stmt]:
        newtest = self.eval_and_shift(while_node.test, varname="@while")
        newbody = self.shift_block(while_node.body)
        return [while_node.replace(test=newtest, body=newbody)]

    def all_declared_syms(self, stmt: ast.ForUnroll) -> list[Symbol]:
        """
        Get all the locals of this frame which are declared inside the ForUnroll,
        including the target and the ones declared in nested blocks, but not in nested
        funcdefs/classdefs: each unrolled copy of the body needs its own fresh ones.
        """
        assert stmt.body.scope is not None
        frameinfo = stmt.body.scope.frameinfo
        result: list[Symbol] = []
        for block in stmt.body.walk(ast.Block):
            assert isinstance(block, ast.Block) and block.scope is not None
            if block.scope.frameinfo is not frameinfo:
                # the body of a nested funcdef/classdef: it belongs to another frame
                continue
            for sym in block.scope.symbols.values():
                if sym.storage in ("decl-global", "decl-cannot-lift"):
                    # analysis-only markers, they are not variables
                    continue
                result.append(sym)
        return result

    def shift_stmt_ForUnroll(self, stmt: ast.ForUnroll) -> list[ast.Stmt]:
        # This is the actual logic to unroll a `for x in unroll(seq)`:
        #   1. evaluate `unroll(seq)`
        #   2. it is guaranteed to return a blue unroll_iterator, which contains the
        #      getters of the items of seq
        #   3. for each getter, emit a copy of the loop body. The body starts with
        #      `x = getter(seq)`, see astcompile
        #
        # Each unrolled copy gets its own block, for scoping reasons:
        #     for x in unroll(range(2)): ...
        # becomes:
        #    if True:  # unrolled #0
        #        i = 0
        #        ...
        #    if True:  # unrolled #1
        #        i = 1
        #        ...
        self.check_is_unroll_builtin(stmt)
        wam_items = self.eval_expr(stmt.iter)
        w_items = wam_items.w_val
        assert isinstance(w_items, W_UnrollIterator)
        declared_syms = self.all_declared_syms(stmt)
        assert stmt.body.scope is not None
        body_frameinfo = stmt.body.scope.frameinfo
        result: list[ast.Stmt] = []
        for i, w_getter in enumerate(w_items.getters_w):
            # every copy of the body gets its own fresh locals
            rename: dict[Symbol, Symbol] = {}
            for sym in declared_syms:
                # add the new slot&local to the new frame
                new_sym = self._new_frameinfo.add_fresh_sym(sym)
                # and to the old one
                self.frameinfo.add(new_sym)
                self.reset_local(new_sym.slot_name)
                rename[sym] = new_sym
            body = rename_syms(stmt.body, rename, body_frameinfo)
            assert isinstance(body, ast.Block)

            target_slot = rename[stmt.target_sym].slot_name
            self.locals[target_slot] = LocalVar(
                varname=target_slot,
                decl_loc=stmt.target.loc,
                color="blue",
                w_T=self.vm.dynamic_type(w_getter),
                w_val=w_getter,
            )
            new_body = self.shift_block(body)

            loc = stmt.loc.replace(colorize=False)
            result.append(
                ast.If(
                    loc=loc,
                    test=ast.Const(loc=loc, w_val=B.w_True, w_T=B.w_bool),
                    then=new_body,
                    else_=ast.Block(loc=loc, body=[], scope=new_body.scope),
                    comment=f"unrolled #{i}",
                )
            )
        return result

    def shift_stmt_Raise(self, raise_node: ast.Raise) -> list[ast.Stmt]:
        self.exec_stmt(raise_node)
        w_opimpl = self.opimpl[raise_node]
        v_exc = self.shifted_expr[raise_node.exc]
        call = self.shift_opimpl(raise_node, w_opimpl, [v_exc])
        return [ast.StmtExpr(raise_node.loc, call)]

    def shift_stmt_Assert(self, assert_node: ast.Assert) -> list[ast.Stmt]:
        new_test = self.eval_and_shift(assert_node.test, varname="@assert")
        new_msg = None

        if assert_node.msg is not None:
            wam_msg = self.eval_expr(assert_node.msg)

            if wam_msg.w_static_T is not B.w_str:
                err = SPyError("W_TypeError", "mismatched types")
                got = wam_msg.w_static_T.fqn.human_name(self.vm)
                err.add("error", f"expected `str`, got `{got}`", loc=wam_msg.loc)
                raise err

            new_msg = self.shifted_expr[assert_node.msg]

        return [assert_node.replace(test=new_test, msg=new_msg)]

    # ==== expressions ====

    def eval_and_shift(
        self,
        expr: ast.Expr,
        *,
        varname: Optional[str] = None,
    ) -> ast.Expr:
        """
        Just a shortcut to call eval_expr() and get its shifted version.
        """
        self.eval_expr(expr, varname=varname)
        return self.shifted_expr[expr]

    def eval_expr(
        self,
        expr: ast.Expr,
        *,
        varname: Optional[str] = None,
    ) -> W_MetaArg:
        """
        Override ASTFrame.eval_expr.
        For each expr, also compute its shifted version.

        The execution flow is a bit of a ping-pong between astframe and
        doppler. It is better explained by tracing what happens when shifting
        a statement like "return 1 + 3":

        FuncDoppler.shift_stmt_Return
          -> call self.eval_and_shift(ret.value)

          FuncDoppler.eval_and_shift
            -> call self.eval_expr
            -> return self.shifted_expr[...]

            FuncDoppler.eval_expr
              -> call eval_expr_*
              -> call shift_expr_*

              ASTFrame.eval_expr_BinOp
                -> recursive call eval_expr() on binop.{left,right}
                -> call FuncDoppler.eval_opimpl

                FuncDoppler.eval_opimpl
                  -> save self.opimpl[op]
                  -> call ASTFrame.eval_opimpl
                  -> return W_MetaArg

              FuncDoppler.shift_expr_BinOp
                  -> retrieve shifted operands for binop.{left,right}
                  -> compute shited binop (stored in .shifted_expr)
        """
        assert self.redshifting
        wam = magic_dispatch(self, "eval_expr", expr)
        new_expr = self.shift_expr(expr, wam)
        assert new_expr.w_T is not None, "shift_expr should return a typed ast.Expr"

        # do we need a type conversion because we are assigning to a local var?
        w_typeconv_opimpl = self.typecheck_maybe(wam, varname)
        if w_typeconv_opimpl:
            assert varname is not None
            lv = self.locals[varname]
            if wam.color == "blue" and w_typeconv_opimpl.is_pure():
                # apply it eagerly: see the case "local var conv" in
                # test_doppler::test_eager_type_conversion
                wam = self.vm.eval_opimpl(w_typeconv_opimpl, [wam], loc=expr.loc)
                assert wam.color == "blue"
                new_expr = make_const(self.vm, expr.loc, wam.w_val)
            else:
                # add a residual call to the convert function
                assert isinstance(lv.w_T, W_Type)
                expT = make_const(self.vm, lv.decl_loc, lv.w_T)
                gotT = make_const(self.vm, wam.loc, wam.w_static_T)
                new_expr = self.shift_opimpl(
                    expr,
                    w_typeconv_opimpl,
                    [expT, gotT, new_expr],
                )
                # The conversion is a residual call, so the result is red even if the
                # original value is blue. See
                # e.g. test_converted_blue_empty_list_can_mutate
                wam = W_MetaArg(self.vm, "red", lv.w_T, None, wam.loc)

        self.shifted_expr[expr] = new_expr
        # record the color of the ORIGINAL expression
        self.record_node_color(expr, wam.color)
        return wam

    def eval_opimpl(
        self, op: ast.Node, w_opimpl: W_OpImpl, args_wam: list[W_MetaArg]
    ) -> W_MetaArg:
        """
        Override ASTFrame.eval_opimpl.
        This is a bug ugly, but too bad: record a mapping from op to w_opimpl.
        """
        self.opimpl[op] = w_opimpl
        return super().eval_opimpl(op, w_opimpl, args_wam)

    def shift_expr(self, expr: ast.Expr, wam: W_MetaArg) -> ast.Expr:
        """
        Shift an expression.

        "wam" is the result of "eval_expr(expr)".
        """
        # If we have a blue value AND no side effects, we can just turn it into a
        # constant.  If the op MIGHT have side effects, we need to go through
        # shift_expr, even if it's blue.
        #
        # This happens e.g. if we call `STATIC_TYPE(foo())`. The result is blue, but we
        # still must evaluate `foo()`.
        if wam.color == "blue" and isinstance(expr, TRIVIALLY_SIDE_EFFECT_FREE_EXPRS):
            return make_const(self.vm, expr.loc, wam.w_val)
        else:
            res = magic_dispatch(self, "shift_expr", expr, wam)

            # remove sugar from blue values: we want to see the folded result (e.g. `3`
            # instead of `1 + 2`). In the future, we might introduce a new pretty rule
            # to re-wrap them.
            while wam.color == "blue" and isinstance(res, ast.ResugaredExpr):
                res = res.lowered

            # record the color of the SHIFTED expression, plus any ResugaredExpr which
            # belongs to it
            node = res
            self.record_node_color(node, wam.color)
            while isinstance(node, ast.ResugaredExpr):
                node = node.lowered
                self.record_node_color(node, wam.color)
            return res

    def shift_blue_op(
        self, op: ast.Node, wam: W_MetaArg, children: list[ast.Expr]
    ) -> ast.Expr:
        """
        Turn the given op into an AST constant.

        Children nodes MIGHT cause side effect: if so, we return a BlockExpr which
        evaluates the children and then return the blue const.
        """
        const = make_const(self.vm, op.loc, wam.w_val)  # the intended result
        children = [
            c for c in children if not is_trivially_side_effect_free(self.vm, c)
        ]
        stmts, _ = self._spill_args(op, children)
        if not stmts:
            return const
        assert const.w_T is not None
        return ast.BlockExpr(op.loc, stmts, const, w_T=const.w_T)

    def is_simple_opimpl(self, w_opimpl: W_OpImpl, orig_args: list[ast.Expr]) -> bool:
        """
        An OpImpl is "simple" if it uses all the non-constant args exactly once, and
        in the original order.  If it is not simple, the caller must spill the args into
        temporaries to preserve the evaluation order.

        Note that we need to check about immediate/constant nodes, not just blue
        values. A blue value MIGHT have a side effect, e.g. if it has been shifted into
        a BlockExpr which evaluates some red args (see shift_blue_op).

        Note that we exempt only constants, NOT the other TRIVIALLY_SIDE_EFFECT_FREE
        exprs: reading a name has no side effects, but its *value* is order-sensitive,
        because a sibling arg might assign it with a walrus expression. E.g.:
            swap(x, (x := 10))
        must read `x` before executing the walrus.
        """
        non_const = [i for i, arg in enumerate(orig_args) if not is_immediate(arg)]
        used = [i for i in w_opimpl.used_args() if i in non_const]
        return used == non_const

    def shift_opimpl(
        self,
        op: ast.Node,
        w_opimpl: W_OpImpl,
        orig_args: list[ast.Expr],
        wam: Optional[W_MetaArg] = None,
    ) -> ast.Expr:
        if wam is not None and wam.color == "blue":
            return self.shift_blue_op(op, wam, orig_args)

        assert w_opimpl.is_func_call()

        # SPy guarantees that call arguments are always evaluated left-to-right. This is
        # tricky in case a metafunc returns an OpImpl which drops, reorder or duplicate
        # its metaargs.
        #
        # The general solution is to spill all the arguments into temp variables, to be
        # used for the actual call. However, in order to make the output of the SPy
        # backend nicer in the common case, we add a special case: if an OpImpl is
        # "simple", we can emit the call directly.
        #
        # See also test_doppler_side_effects.py::test_MetaArg_eval_order_red_result and
        # test_doppler_side_effects.py::test_MetaArg_eval_order_blue_result
        if self.is_simple_opimpl(w_opimpl, orig_args):
            # simple case
            return self._shift_call(op, w_opimpl, orig_args)

        # general case: first, spill the args into temps, then do the call
        stmts, tmp_args = self._spill_args(op, orig_args)
        call = self._shift_call(op, w_opimpl, tmp_args)
        if stmts:
            # we had to spill some arguments, create the BlockExpr
            return ast.BlockExpr(op.loc, stmts, call, w_T=w_opimpl.w_functype.w_restype)
        else:
            # this happens if _spill_args didn't produce any actual spilling, e.g. if
            # all the args are immediate. In this case, we can just return the simple
            # call
            return call

    def _shift_call(
        self, op: ast.Node, w_opimpl: W_OpImpl, orig_args: list[ast.Expr]
    ) -> ast.Expr:
        real_args = self._shift_opimpl_args(w_opimpl, orig_args)
        w_func = w_opimpl.w_func
        if isinstance(w_func, W_ASTFunc) and w_func.is_force_inline:
            return self._inline_call(op, w_func, real_args)
        func = make_const(self.vm, op.loc, w_func)
        w_T = w_opimpl.w_functype.w_restype
        return ast.Call(op.loc, func, real_args, w_T=w_T)

    def _spill_args(
        self, op: ast.Node, args: list[ast.Expr]
    ) -> tuple[list[ast.Stmt], list[ast.Expr]]:
        """
        Evaluate all the args in order into fresh temporaries.

        Return the assignments, and the list of args to use in place of the original
        ones (i.e., reads of the temporaries). Immediates are not spilled.
        """
        stmts: list[ast.Stmt] = []
        new_args: list[ast.Expr] = []
        for arg in args:
            if is_immediate(arg):
                new_args.append(arg)
                continue
            assert arg.w_T is not None
            slot = self._new_frameinfo.get_fresh_slot("tmp")
            sym = Symbol.new_tmp(slot, arg.loc)
            self._new_frameinfo.add(sym)
            self._new_locals_types_w[slot] = arg.w_T
            stmts.append(ast.AssignLocal.make(arg.loc, sym, arg, arg.w_T))
            new_args.append(ast.NameLocalDirect(arg.loc, sym, w_T=arg.w_T))
        return stmts, new_args

    def _inline_call(
        self,
        op: ast.Node,
        w_func: W_ASTFunc,
        real_args: list[ast.Expr],
    ) -> ast.Expr:
        w_callee = w_func.get_most_lowered_version()
        stage = w_callee.stage
        if stage == "redshifting":
            callee = w_callee.fqn.human_name(self.vm)
            err = SPyError(
                "W_TypeError",
                f"cannot inline a recursive call to @force_inline function `{callee}`",
            )
            err.add("error", "recursive inline call", op.loc)
            raise err
        if stage == "astcompiled":
            self.vm._redshift_some([(w_callee.fqn, w_callee)], self.error_mode)
            w_callee = w_callee.get_most_lowered_version()
        assert w_callee.stage == "redshifted"

        result = inline_call(self.vm, op, self._new_frameinfo, w_callee, real_args)
        self._new_locals_types_w.update(result.new_locals_types_w)

        # "inlined-call" pretty rule:
        #   - surface: the call to the function which we inlined
        #   - lowered: the inlined body
        func = make_const(self.vm, op.loc, w_func)
        w_T = result.block.w_T
        surface = ast.Call(op.loc, func, real_args, w_T=w_T)
        return ast.ResugaredExpr(
            op.loc,
            rule="inlined-call",
            surface=ast.OpaqueExpr(surface),
            lowered=result.block,
            w_T=w_T,
        )

    def _shift_opimpl_args(
        self, w_opimpl: W_OpImpl, orig_args: list[ast.Expr]
    ) -> list[ast.Expr]:
        # sanity check
        assert w_opimpl.w_functype.arity == len(orig_args)

        def getarg(spec: ArgSpec) -> ast.Expr:
            if isinstance(spec, ArgSpec.Arg):
                return orig_args[spec.i]
            elif isinstance(spec, ArgSpec.Const):
                return make_const(self.vm, spec.loc, spec.w_const)
            elif isinstance(spec, ArgSpec.Convert):
                expT = getarg(spec.expT)
                gotT = getarg(spec.gotT)
                arg = getarg(spec.arg)

                # try to evaluate the conversion eagerly, if the opimpl is pure and the
                # the arg is known. See the case "func arg conv" in
                # test_doppler::test_eager_type_conversion
                is_pure = spec.w_conv_opimpl.is_pure()
                if is_pure and (w_arg := unmake_const_maybe(self.vm, arg)) is not None:
                    w_expT = unmake_const_maybe(self.vm, expT)
                    w_gotT = unmake_const_maybe(self.vm, gotT)
                    assert w_expT is not None and w_gotT is not None
                    w_res = spec.w_conv_opimpl._execute(
                        self.vm, [w_expT, w_gotT, w_arg]
                    )
                    return make_const(self.vm, arg.loc, w_res)
                else:
                    # no eager evaluation: insert a residual call to the conversion func
                    return self.shift_opimpl(arg, spec.w_conv_opimpl, [expT, gotT, arg])
            else:
                assert False

        real_args = [getarg(spec) for spec in w_opimpl.args]
        return real_args

    def shift_expr_Const(self, const: ast.Const, wam: W_MetaArg) -> ast.Expr:
        return const.replace(w_T=wam.w_static_T)

    def shift_expr_Literal(self, const: ast.Literal, wam: W_MetaArg) -> ast.Expr:
        w_val = self.vm.wrap(const.value)
        return ast.Const(const.loc, w_val, w_T=wam.w_static_T)

    def shift_expr_NameLocalDirect(
        self, name: ast.NameLocalDirect, wam: W_MetaArg
    ) -> ast.Expr:
        return name.replace(w_T=wam.w_static_T)

    def shift_expr_NameOuterDirect(
        self, name: ast.NameOuterDirect, wam: W_MetaArg
    ) -> ast.Expr:
        return name.replace(w_T=wam.w_static_T)

    def shift_expr_NameOuterCell(
        self, name: ast.NameOuterCell, wam: W_MetaArg
    ) -> ast.Expr:
        # NameOuterCell is a bit special: at redshift time we KNOW the FQN of the cell,
        # so we want to record it in the node. This is a small code duplication with
        # ASTFrame, but too bad.  See also shift_stmt_AssignCell.
        sym = name.sym
        outervars = self.closure[-sym.frame_depth]
        w_cell = outervars[sym.slot_name].w_val
        assert isinstance(w_cell, W_Cell)
        return name.replace(w_T=wam.w_static_T, fqn=w_cell.fqn)

    def shift_expr_BinOp(self, binop: ast.BinOp, wam: W_MetaArg) -> ast.Expr:
        w_opimpl = self.opimpl[binop]
        l = self.shifted_expr[binop.left]
        r = self.shifted_expr[binop.right]
        # ResugaredExpr:
        #   - surface: a + b
        #   - lowered: operator::i32_add(a, b)
        surface = binop.replace(left=l, right=r, w_T=wam.w_static_T)
        lowered = self.shift_opimpl(binop, w_opimpl, [l, r], wam)
        return ast.ResugaredExpr(
            binop.loc,
            rule="metafunc",
            surface=ast.OpaqueExpr(surface),
            lowered=lowered,
            w_T=wam.w_static_T,
        )

    def shift_expr_CmpOp(self, op: ast.CmpOp, wam: W_MetaArg) -> ast.Expr:
        w_opimpl = self.opimpl[op]
        l = self.shifted_expr[op.left]
        r = self.shifted_expr[op.right]
        # ResugaredExpr:
        #   - surface: a < b
        #   - lowered: operator::i32_lt(a, b)
        lowered = self.shift_opimpl(op, w_opimpl, [l, r], wam)
        surface = op.replace(left=l, right=r, w_T=wam.w_static_T)
        return ast.ResugaredExpr(
            op.loc,
            rule="metafunc",
            surface=ast.OpaqueExpr(surface),
            lowered=lowered,
            w_T=wam.w_static_T,
        )

    def shift_expr_And(self, op: ast.And, wam: W_MetaArg) -> ast.Expr:
        l = self.shifted_expr[op.left]
        r = self.shifted_expr[op.right]
        if wam.color == "blue":
            return self.shift_blue_op(op, wam, [l, r])
        return ast.And(op.loc, l, r, w_T=wam.w_static_T)

    def shift_expr_Or(self, op: ast.Or, wam: W_MetaArg) -> ast.Expr:
        l = self.shifted_expr[op.left]
        r = self.shifted_expr[op.right]
        if wam.color == "blue":
            return self.shift_blue_op(op, wam, [l, r])
        return ast.Or(op.loc, l, r, w_T=wam.w_static_T)

    def shift_expr_UnaryOp(self, unop: ast.UnaryOp, wam: W_MetaArg) -> ast.Expr:
        w_opimpl = self.opimpl[unop]
        v = self.shifted_expr[unop.value]
        # ResugaredExpr:
        #   - surface: -x
        #   - lowered: operator::i32_neg(x)
        lowered = self.shift_opimpl(unop, w_opimpl, [v], wam)
        surface = unop.replace(value=v, w_T=wam.w_static_T)
        return ast.ResugaredExpr(
            unop.loc,
            rule="metafunc",
            surface=ast.OpaqueExpr(surface),
            lowered=lowered,
            w_T=wam.w_static_T,
        )

    def shift_expr_Tuple(self, tup: ast.Tuple, wam: W_MetaArg) -> ast.Expr:
        w_opimpl = self.opimpl[tup]
        v_T = make_const(self.vm, tup.loc, wam.w_static_T)
        newitems_v = [self.shifted_expr[item] for item in tup.items]
        lowered = self.shift_opimpl(tup, w_opimpl, [v_T] + newitems_v, wam)
        return ast.ResugaredExpr(
            tup.loc,
            rule="tuple",
            surface=ast.OpaqueExpr(tup.replace(items=newitems_v)),
            lowered=lowered,
            w_T=wam.w_static_T,
        )

    def shift_expr_Slice(self, op: ast.Slice, wam: W_MetaArg) -> ast.Expr:
        w_opimpl = self.opimpl[op]
        v_T = make_const(self.vm, op.loc, wam.w_static_T)
        v_start = self.shifted_expr[op.start]
        v_stop = self.shifted_expr[op.stop]
        v_step = self.shifted_expr[op.step]
        return self.shift_opimpl(op, w_opimpl, [v_T, v_start, v_stop, v_step], wam)

    def shift_expr_GetItem(self, op: ast.GetItem, wam: W_MetaArg) -> ast.Expr:
        w_opimpl = self.opimpl[op]
        v = self.shifted_expr[op.value]
        args = [self.shifted_expr[arg] for arg in op.args]
        # ResugaredExpr:
        #   - surface: l[i]
        #   - lowered: `_list[i32]::_getitem_int`(l, i)
        lowered = self.shift_opimpl(op, w_opimpl, [v] + args, wam)
        surface = op.replace(value=v, args=args, w_T=wam.w_static_T)
        return ast.ResugaredExpr(
            op.loc,
            rule="metafunc",
            surface=ast.OpaqueExpr(surface),
            lowered=lowered,
            w_T=wam.w_static_T,
        )

    def shift_expr_GetAttr(self, op: ast.GetAttr, wam: W_MetaArg) -> ast.Expr:
        w_opimpl = self.opimpl[op]
        v = self.shifted_expr[op.value]
        v_attr = self.shifted_expr[op.attr]
        lowered = self.shift_opimpl(op, w_opimpl, [v, v_attr], wam)
        # ResugaredExpr:
        #   - surface: a.x
        #   - lowered: getx(a)
        surface = op.replace(value=v, w_T=wam.w_static_T)
        return ast.ResugaredExpr(
            op.loc,
            rule="metafunc",
            surface=ast.OpaqueExpr(surface),
            lowered=lowered,
            w_T=wam.w_static_T,
        )

    def shift_expr_Call(self, call: ast.Call, wam: W_MetaArg) -> ast.Expr:
        w_opimpl = self.opimpl[call]
        newfunc = self.shifted_expr[call.func]
        newargs = [self.shifted_expr[arg] for arg in call.args]

        if self.special_calls.get(call) in ("getattr", "hasattr", "setattr"):
            # see also the corresponding code in ASTFrame.eval_expr_Call.
            lowered = self.shift_opimpl(call, w_opimpl, newargs, wam)
        else:
            lowered = self.shift_opimpl(call, w_opimpl, [newfunc] + newargs, wam)

        if w_opimpl.is_direct_call:
            # A plain call to a function: nothing to resugar
            return lowered

        # if it's not a direct call, the opimpl is the result of calling a metafunc.
        # Let's resugar it:
        #   - surface: `print(x)`
        #   - lowered: `_print::println[i32](x)`
        surface = call.replace(func=newfunc, args=newargs, w_T=wam.w_static_T)
        return ast.ResugaredExpr(
            call.loc,
            rule="metafunc",
            surface=ast.OpaqueExpr(surface),
            lowered=lowered,
            w_T=wam.w_static_T,
        )

    def shift_expr_CallMethod(self, op: ast.CallMethod, wam: W_MetaArg) -> ast.Expr:
        w_opimpl = self.opimpl[op]
        v_obj = self.shifted_expr[op.target]
        v_meth = self.shifted_expr[op.method]
        newargs_v = [self.shifted_expr[arg] for arg in op.args]
        lowered = self.shift_opimpl(op, w_opimpl, [v_obj, v_meth] + newargs_v, wam)
        surface = op.replace(target=v_obj, args=newargs_v, w_T=wam.w_static_T)
        return ast.ResugaredExpr(
            op.loc,
            rule="metafunc",
            surface=ast.OpaqueExpr(surface),
            lowered=lowered,
            w_T=wam.w_static_T,
        )

    def shift_expr_ResugaredExpr(
        self, expr: ast.ResugaredExpr, wam: W_MetaArg
    ) -> ast.Expr:
        # Same as shift_stmt_ResugaredStmt: shift lowered as normal, and rebuild
        # the surface around the shifted children.
        new_lowered = self.shifted_expr[expr.lowered]
        new_surface = magic_dispatch(self, "shift_surface", expr.surface.expr)
        return expr.replace(
            surface=ast.OpaqueExpr(new_surface),
            lowered=new_lowered,
            w_T=wam.w_static_T,
        )

    def shift_surface_List(self, surface: ast.List) -> ast.List:
        return surface.replace(items=[self.shifted_expr[it] for it in surface.items])

    def shift_surface_Dict(self, surface: ast.Dict) -> ast.Dict:
        return surface.replace(
            items=[
                kv.replace(
                    key=self.shifted_expr[kv.key], value=self.shifted_expr[kv.value]
                )
                for kv in surface.items
            ]
        )

    def shift_surface_JoinedStr(self, surface: ast.JoinedStr) -> ast.JoinedStr:
        new_items: list[ast.StrLiteral | ast.FormattedExpr] = []
        for item in surface.items:
            if isinstance(item, ast.FormattedExpr):
                spec = item.format_spec
                if spec is not None:
                    spec = self.shift_surface_JoinedStr(spec)
                item = item.replace(
                    value=self.shifted_expr[item.value], format_spec=spec
                )
            new_items.append(item)
        return surface.replace(items=new_items)

    def eval_expr_BlockExpr(self, block: ast.BlockExpr) -> W_MetaArg:
        # shift_stmt both evaluates and shifts each statement, so we store
        # the shifted body here for use in shift_expr_BlockExpr
        self.shifted_block_bodies[block] = self.shift_body(block.body)
        return self.eval_expr(block.value)

    def shift_expr_BlockExpr(self, block: ast.BlockExpr, wam: W_MetaArg) -> ast.Expr:
        new_body = self.shifted_block_bodies.pop(block)
        new_value = self.shifted_expr[block.value]
        return block.replace(body=new_body, value=new_value, w_T=wam.w_static_T)

    def shift_expr_AssignExprLocal(
        self, assignexpr: ast.AssignExprLocal, wam: W_MetaArg
    ) -> ast.Expr:
        new_value = self.shifted_expr[assignexpr.value]
        if wam.color == "blue":
            # The assignment is redshifted away, but we keep the shifted value because
            # it might might have side effects.
            return new_value
        new_target = assignexpr.target.as_typed_node()
        return assignexpr.replace(
            target=new_target,
            value=new_value,
            w_T=wam.w_static_T,
        )

    def shift_expr_AssignExprCell(
        self, assignexpr: ast.AssignExprCell, wam: W_MetaArg
    ) -> ast.Expr:
        new_target = assignexpr.target.as_typed_node()
        new_value = self.shifted_expr[assignexpr.value]
        # at redshift time we KNOW the FQN of the cell
        assert assignexpr.target_fqn is None, "already redshifted?"
        sym = assignexpr.sym
        outervars = self.closure[-sym.frame_depth]
        w_cell = outervars[sym.slot_name].w_val
        assert isinstance(w_cell, W_Cell)
        return assignexpr.replace(
            target=new_target,
            target_fqn=w_cell.fqn,
            value=new_value,
            w_T=wam.w_static_T,
        )
