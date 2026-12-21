import math
from types import NoneType
from typing import TYPE_CHECKING

from spy import ast
from spy.backend.c import c_ast as C
from spy.backend.c.context import C_Ident, C_Type, Context
from spy.errors import SPyError
from spy.fqn import FQN
from spy.location import Loc
from spy.textbuilder import TextBuilder
from spy.util import magic_dispatch, shortrepr
from spy.vm.b import TYPES, B
from spy.vm.function import W_ASTFunc, W_Func
from spy.vm.irtag import IRTag
from spy.vm.modules._simd import SIMD_INT_DTYPES, W_SimdType
from spy.vm.modules.posix import W__FILE
from spy.vm.modules.unsafe.misc import sizeof
from spy.vm.modules.unsafe.ptr import W_Ptr, W_PtrType

if TYPE_CHECKING:
    from spy.backend.c.cmodwriter import CModuleWriter


class CFuncWriter:
    ctx: Context
    cmodw: "CModuleWriter"
    tbc: TextBuilder
    fqn: FQN
    w_func: W_ASTFunc
    last_emitted_linenos: tuple[int, int]

    def __init__(
        self, ctx: Context, cmodw: "CModuleWriter", fqn: FQN, w_func: W_ASTFunc
    ) -> None:
        self.ctx = ctx
        self.cmodw = cmodw
        self.tbc = cmodw.tbc
        self.fqn = fqn
        self.last_emitted_linenos = (-1, -1)  # see emit_lineno_maybe

        assert w_func.stage == "linearized"
        self.w_func = w_func

    def ppc(self) -> None:
        """
        Pretty print the C code generated so far
        """
        print(self.tbc.build())

    def ppast(self) -> None:
        """
        Pretty print the AST
        """
        self.w_func.funcdef.pp()

    def emit(self) -> None:
        """
        Emit the code for the whole function
        """
        self.emit_lineno(self.w_func.funcdef.loc.line_start)
        c_func = self.ctx.c_function(self.fqn.c_name, self.w_func)
        self.tbc.wl(c_func.decl() + " {")
        with self.tbc.indent():
            self.emit_local_vars()
            for stmt in self.w_func.funcdef.body.body:
                self.emit_stmt(stmt)

            if self.w_func.w_functype.w_restype is not TYPES.w_NoneType:
                # this is a non-void function: if we arrive here, it means we
                # reached the end of the function without a return. Ideally,
                # we would like to also report an error message, but for now
                # we just abort.
                msg = "reached the end of the function without a `return`"
                self.tbc.wl(f"abort(); /* {msg} */")
        self.tbc.wl("}")

    def emit_local_vars(self) -> None:
        """
        Declare all local variables.

        We need to declare all of them in advance because C scoping rules are
        different than SPy scoping rules, so we emit the C declaration when we
        see e.g. a VarDef.
        """
        assert self.w_func.locals_types_w is not None
        funcdef = self.w_func.funcdef
        param_names = [arg.sym.slot_name for arg in funcdef.args]
        for varname, w_T in self.w_func.locals_types_w.items():
            c_type = self.ctx.w2c(w_T)
            if (
                varname not in ("@return", "@if", "@and", "@or", "@while", "@assert")
                and varname not in param_names
            ):
                c_varname = C_Ident(varname)
                if w_T is TYPES.w_NoneType:
                    # we emit a "void myname;" fake declaration for readability
                    self.tbc.wl(f"/* {c_type} {c_varname}; */")
                else:
                    self.tbc.wl(f"{c_type} {c_varname};")

    # ==============

    def emit_lineno_maybe(self, loc: Loc) -> None:
        """
        Emit a #line directive, but only if it's needed.
        """
        # line numbers corresponding to the last emitted #line
        last_spy, last_c = self.last_emitted_linenos
        #
        # line numbers as they are understood by the C compiler, i.e. what
        # goes to debuginfo if we don't emit a new #line
        cur_c = self.tbc.lineno
        cur_spy = last_spy + (cur_c - last_c) - 1
        #
        # desired spy line number, i.e. what we would like it to be
        desired_spy = loc.line_start
        if desired_spy != cur_spy:
            # time to emit a new #line directive
            self.emit_lineno(desired_spy)

    def emit_lineno(self, spyline: int) -> None:
        """
        Emit a #line directive, unconditionally
        """
        if self.cmodw.c_mod.spyfile is None:
            # we don't have an associated spyfile, so we cannot emit SPY_LINE
            return
        cline = self.tbc.lineno
        self.tbc.wl(f"#line SPY_LINE({spyline}, {cline})")
        self.last_emitted_linenos = (spyline, cline)

    def emit_stmt(self, stmt: ast.Stmt) -> None:
        self.emit_lineno_maybe(stmt.loc)
        magic_dispatch(self, "emit_stmt", stmt)

    def fmt_expr(self, expr: ast.Expr) -> C.Expr:
        # XXX: here we should probably handle typeconv, if present.
        # However, we cannot yet write a test for it because:
        #   - we cannot test DynamicCast because we don't support object
        #   - we cannot test NumericConv because the expressions are
        #     automatically converted by the C compiler anyway
        return magic_dispatch(self, "fmt_expr", expr)

    def fmt_expr_BlockExpr(self, expr: ast.BlockExpr) -> C.Expr:
        msg = (
            "The C backend doesn't support ast.BlockExpr.\n"
            + "This probably means that there is a bug in the compilation pipeline\n"
            + "and that `linearize` was not called."
        )
        raise SPyError.simple("W_ValueError", msg, "", expr.loc)
        # raise Exception(msg)

    # ===== statements =====

    def emit_stmt_Pass(self, stmt: ast.Pass) -> None:
        pass

    def emit_stmt_Break(self, stmt: ast.Break) -> None:
        self.tbc.wl("break;")

    def emit_stmt_Continue(self, stmt: ast.Continue) -> None:
        self.tbc.wl("continue;")

    def emit_stmt_Return(self, ret: ast.Return) -> None:
        v = self.fmt_expr(ret.value)
        if v is C.Void():
            self.tbc.wl("return;")
        else:
            self.tbc.wl(f"return {v};")

    def emit_stmt_VarDef(self, vardef: ast.VarDef) -> None:
        # NOTE: the local variable declaration happens in emit_local_vars, here we just
        # assign the value
        if vardef.value:
            target = vardef.sym.slot_name
            v = self.fmt_expr(vardef.value)
            if vardef.value.w_T is TYPES.w_NoneType:
                self.tbc.wl(f"/* {target} = */ {v};")
            else:
                self.tbc.wl(f"{target} = {v};")

    def emit_stmt_AssignLocal(self, assign: ast.AssignLocal) -> None:
        target = assign.expr.sym.slot_name
        v = self.fmt_expr(assign.expr.value)
        c_varname = C_Ident(target)
        if assign.expr.value.w_T is TYPES.w_NoneType:
            self.tbc.wl(f"/* {c_varname} = */ {v};")
        else:
            self.tbc.wl(f"{c_varname} = {v};")

    def emit_stmt_AssignCell(self, assign: ast.AssignCell) -> None:
        v = self.fmt_expr(assign.expr.value)
        assert assign.expr.target_fqn is not None, "fqn is set during redshift"
        target = assign.expr.target_fqn.c_name
        c_varname = C_Ident(target)
        self.tbc.wl(f"{c_varname} = {v};")

    def emit_stmt_AssignUnpack(self, assign: ast.AssignUnpack) -> None:
        if isinstance(assign.value, ast.Tuple):
            # Blue tuple literal: directly assign each item to its target
            assert self.w_func.locals_types_w is not None
            for target, item in zip(assign.targets, assign.value.items):
                if target.value not in self.w_func.locals_types_w:
                    # HACK HACK HACK: this happens when we have a blue target inside an
                    # AssignUnpack: a blue target doesn't have a C local variable, so we
                    # just ignore it.  See test_tuple::test_unpacking_blue
                    continue
                c_target = C_Ident(target.value)
                v = self.fmt_expr(item)
                self.tbc.wl(f"{c_target} = {v};")
        else:
            # Red tuple (struct): we save the result into a tmp variable and the assign
            # all fields one by one. The code look like this more or less:
            # {
            #     T tmp = some_expression()
            #     a = tmp._item0;
            #     b = tmp._item1;
            # }
            assert assign.value.w_T is not None
            c_tuple_type = self.ctx.w2c(assign.value.w_T)
            v = self.fmt_expr(assign.value)
            self.tbc.wl("{")
            with self.tbc.indent():
                self.tbc.wl(f"{c_tuple_type} tmp = {v};")
                for i, target in enumerate(assign.targets):
                    c_target = C_Ident(target.value)
                    self.tbc.wl(f"{c_target} = tmp._item{i};")
            self.tbc.wl("}")

    def emit_stmt_StmtExpr(self, stmt: ast.StmtExpr) -> None:
        v = self.fmt_expr(stmt.value)
        if v is C.Void():
            pass
        else:
            self.tbc.wl(f"{v};")

    def emit_stmt_If(self, if_node: ast.If) -> None:
        test = self.fmt_expr(if_node.test)
        comment = f"  // {if_node.comment}" if if_node.comment else ""
        self.tbc.wl(f"if ({test}) " + "{" + comment)
        with self.tbc.indent():
            for stmt in if_node.then.body:
                self.emit_stmt(stmt)
        #
        if if_node.else_.body:
            self.tbc.wl("} else {")
            with self.tbc.indent():
                for stmt in if_node.else_.body:
                    self.emit_stmt(stmt)
        #
        self.tbc.wl("}")

    def emit_stmt_While(self, while_node: ast.While) -> None:
        test = self.fmt_expr(while_node.test)
        self.tbc.wl(f"while ({test}) " + "{")
        with self.tbc.indent():
            for stmt in while_node.body.body:
                self.emit_stmt(stmt)
        self.tbc.wl("}")

    def emit_stmt_Assert(self, assert_node: ast.Assert) -> None:
        test = self.fmt_expr(assert_node.test)
        self.tbc.wl(f"if (!({test}))" + " {")
        with self.tbc.indent():
            if assert_node.msg is not None:
                # TODO: assuming msg is always a string. extend the logic to work with other types
                msg = self.fmt_expr(assert_node.msg)
                self.tbc.wl(
                    f'spy_panic("AssertionError", spy_StrObject_CHARS({msg}), '
                    f'"{assert_node.loc.filename}", {assert_node.loc.line_start});'
                )
            else:
                self.tbc.wl(
                    f'spy_panic("AssertionError", "assertion failed", '
                    f'"{assert_node.loc.filename}", {assert_node.loc.line_start});'
                )

        self.tbc.wl("}")

    # ===== expressions =====

    def fmt_expr_Const(self, const: ast.Const) -> C.Expr:
        vm = self.ctx.vm
        w_T = const.w_T
        w_val = const.w_val
        if w_T is B.w_bool:
            return C.Literal(str(vm.unwrap_bool(w_val)).lower())
        elif w_T in (B.w_i32, B.w_u32, B.w_i8, B.w_u8):
            intval = int(vm.unwrap(w_val))
            return C.Literal(str(intval))
        elif w_T in (B.w_i64, B.w_u64):
            intval = int(vm.unwrap(w_val))
            # use LL/ULL suffix to ensure 64-bit literals compile correctly
            suffix = "LL" if w_T is B.w_i64 else "ULL"
            return C.Literal(f"{intval}{suffix}")
        elif w_T is B.w_f64:
            return C.Literal(str(vm.unwrap_f64(w_val)))
        elif w_T is B.w_f32:
            value = float(vm.unwrap_f32(w_val))
            # Python's "inf" and "nan" spellings are not C literals. Use the
            # C99 macros so folded non-finite values remain valid float constants.
            if math.isnan(value):
                return C.Literal("NAN")
            if math.isinf(value):
                sign = "-" if value < 0 else ""
                return C.Literal(f"{sign}INFINITY")
            # the 'f' suffix makes it a float literal, avoiding double->float
            # narrowing warnings
            return C.Literal(f"{value}f")
        elif w_T is B.w_complex128:
            val = vm.unwrap_complex128(w_val)
            return C.Literal(
                "(spy_Complex128) {" + str(val.real) + ", " + str(val.imag) + "}"
            )
        elif w_T is TYPES.w_NoneType:
            assert w_val is B.w_None
            return C.Void()
        elif isinstance(w_val, W_Ptr):
            assert w_val.addr == 0, "only NULL ptrs can be constants"
            return C.Literal(w_val.w_T.fqn.join("NULL").c_name)
        elif w_T is TYPES.w_Loc:
            raise SPyError.simple(
                "W_WIP",
                "cannot use a `Loc` value at runtime",
                "this value has type `Loc`, which only exists at redshift "
                "time and has no C-level representation",
                const.loc,
            )
        else:
            raise NotImplementedError(f"WIP: unsupported Const in the C backend: {w_T}")

    def fmt_expr_Literal(self, const: ast.Literal) -> C.Expr:
        assert False, "ast.Literal should not appear in C backend (use ast.Const)"

    def fmt_expr_BytesLiteral(self, const: ast.BytesLiteral) -> C.Expr:
        # Similar to fmt_expr_StrLiteral: emit a static spy_BytesObject global
        # and return a pointer to it.
        #
        #     static spy_BytesObject SPY_g_bytes0 = SPY_BYTES_LITERAL(3, "abc");
        #     ...
        #     &SPY_g_bytes0 /* b'abc' */
        b = const.value
        v = self.cmodw.new_global_var("bytes")
        n = len(b)
        lit = C.Literal.from_bytes(b)
        init = f"SPY_BYTES_LITERAL({n}, {lit})"
        self.cmodw.tbc_globals.wl(f"static spy_BytesObject {v} = {init};")
        comment = shortrepr(repr(b), 15)
        v = f"{v} /* {comment} */"
        return C.UnaryOp("&", C.Literal(v))

    def fmt_expr_StrLiteral(self, const: ast.StrLiteral) -> C.Expr:
        # SPy string literals must be initialized as C globals. We want to
        # generate the following:
        #
        #     // global declarations
        #     static spy_StrObject SPY_g_str0 = SPY_STR_LITERAL(5, "hello");
        #     ...
        #     // literal expr
        #     &SPY_g_str0 /* "hello" */
        #
        # SPY_STR_LITERAL hides the difference between debug and release
        # layouts of spy_gc_ptr_u8 (see str.h).
        #
        # Note that in the literal expr we also put a comment showing what is
        # the content of the literal: hopefully this will make the code more
        # readable for humans.
        #
        # Emit the global decl
        s = const.value
        utf8 = s.encode("utf-8")
        v = self.cmodw.new_global_var("str")  # SPY_g_str0
        n = len(utf8)
        lit = C.Literal.from_bytes(utf8)
        init = f"SPY_STR_LITERAL({n}, {lit})"
        self.cmodw.tbc_globals.wl(f"static spy_StrObject {v} = {init};")
        #
        # shortstr is what we show in the comment, with a length limit
        comment = shortrepr(utf8.decode("utf-8"), 15)
        v = f"{v} /* {comment} */"
        return C.UnaryOp("&", C.Literal(v))

    def fmt_expr_Tuple(self, tup: ast.Tuple) -> C.Expr:
        assert tup.w_T is not None
        c_structtype = self.ctx.w2c(tup.w_T)
        c_items = [self.fmt_expr(item) for item in tup.items]
        stritems = ", ".join(map(str, c_items))
        return C.Cast(c_structtype, C.Literal("{ %s }" % stritems))

    def fmt_expr_FQNConst(self, const: ast.FQNConst) -> C.Expr:
        w_obj = self.ctx.vm.lookup_global(const.fqn)
        if isinstance(w_obj, W_Ptr):
            # for each PtrType, we emit the corresponding NULL define with the
            # appropriate fqn name, see Context.new_ptr_type
            assert w_obj.addr == 0, "only NULL ptrs can be constants"
            return C.Literal(const.fqn.c_name)
        elif isinstance(w_obj, W_Func):
            return C.Literal(const.fqn.c_name)
        elif isinstance(w_obj, W__FILE):
            assert w_obj.h == 0, "only NULL _FILE can be a constant"
            return C.Literal("NULL")
        else:
            w_T = self.ctx.vm.dynamic_type(w_obj)
            t = w_T.fqn.human_name(self.ctx.vm)
            raise SPyError.simple(
                "W_WIP",
                f"Prebuilt constant of type `{t}` are not supported by the C backend",
                f"This is `{t}`",
                const.loc,
            )

    def fmt_expr_Name(self, name: ast.Name) -> C.Expr:
        assert False, "ast.Name nodes should not survive astcompile"

    def fmt_expr_NameLocalDirect(self, name: ast.NameLocalDirect) -> C.Expr:
        varname = C_Ident(name.sym.slot_name)
        if name.w_T is TYPES.w_NoneType:
            return C.Literal(f"/* {varname} */")
        else:
            return C.Literal(f"{varname}")

    def fmt_expr_NameOuterCell(self, name: ast.NameOuterCell) -> C.Expr:
        assert name.fqn is not None, "fqn is set during redshift"
        return C.Literal(name.fqn.c_name)

    def fmt_expr_NameOuterDirect(self, name: ast.NameOuterDirect) -> C.Expr:
        # at the moment of writing, closed-over variables are always blue, so
        # they should not survive redshifting
        assert False, "unexpected NameOuterDirect"

    def fmt_expr_AssignExpr(self, assignexpr: ast.AssignExpr) -> C.Expr:
        assert False, "ast.AssignExpr nodes should not survive astcompile"

    def fmt_expr_AssignExprLocal(self, assignexpr: ast.AssignExprLocal) -> C.Expr:
        return self._fmt_assignexpr(assignexpr.sym.slot_name, assignexpr.value)

    def fmt_expr_AssignExprCell(self, assignexpr: ast.AssignExprCell) -> C.Expr:
        assert assignexpr.target_fqn is not None, "fqn is set during redshift"
        return self._fmt_assignexpr(assignexpr.target_fqn.c_name, assignexpr.value)

    def _fmt_assignexpr(self, target: str, value_expr: ast.Expr) -> C.Expr:
        target_lit = C.Literal(target)
        value = self.fmt_expr(value_expr)
        return C.BinOp("=", target_lit, value)

    def fmt_expr_BinOp(self, binop: ast.BinOp) -> C.Expr:
        raise NotImplementedError(
            "ast.BinOp not supported. It should have been redshifted away"
        )

    def fmt_expr_And(self, op: ast.And) -> C.Expr:
        l = self.fmt_expr(op.left)
        r = self.fmt_expr(op.right)
        return C.BinOp("&&", l, r)

    def fmt_expr_Or(self, op: ast.Or) -> C.Expr:
        l = self.fmt_expr(op.left)
        r = self.fmt_expr(op.right)
        return C.BinOp("||", l, r)

    FQN2BinOp = {
        FQN("operator::i8_add"): "+",
        FQN("operator::i8_sub"): "-",
        FQN("operator::i8_mul"): "*",
        FQN("operator::i8_lshift"): "<<",
        FQN("operator::i8_rshift"): ">>",
        FQN("operator::i8_and"): "&",
        FQN("operator::i8_or"): "|",
        FQN("operator::i8_xor"): "^",
        FQN("operator::i8_eq"): "==",
        FQN("operator::i8_ne"): "!=",
        FQN("operator::i8_lt"): "<",
        FQN("operator::i8_le"): "<=",
        FQN("operator::i8_gt"): ">",
        FQN("operator::i8_ge"): ">=",
        #
        FQN("operator::u8_add"): "+",
        FQN("operator::u8_sub"): "-",
        FQN("operator::u8_mul"): "*",
        FQN("operator::u8_lshift"): "<<",
        FQN("operator::u8_rshift"): ">>",
        FQN("operator::u8_and"): "&",
        FQN("operator::u8_or"): "|",
        FQN("operator::u8_xor"): "^",
        FQN("operator::u8_eq"): "==",
        FQN("operator::u8_ne"): "!=",
        FQN("operator::u8_lt"): "<",
        FQN("operator::u8_le"): "<=",
        FQN("operator::u8_gt"): ">",
        FQN("operator::u8_ge"): ">=",
        #
        FQN("operator::i32_add"): "+",
        FQN("operator::i32_sub"): "-",
        FQN("operator::i32_mul"): "*",
        FQN("operator::i32_lshift"): "<<",
        FQN("operator::i32_rshift"): ">>",
        FQN("operator::i32_and"): "&",
        FQN("operator::i32_or"): "|",
        FQN("operator::i32_xor"): "^",
        FQN("operator::i32_eq"): "==",
        FQN("operator::i32_ne"): "!=",
        FQN("operator::i32_lt"): "<",
        FQN("operator::i32_le"): "<=",
        FQN("operator::i32_gt"): ">",
        FQN("operator::i32_ge"): ">=",
        #
        FQN("operator::u32_add"): "+",
        FQN("operator::u32_sub"): "-",
        FQN("operator::u32_mul"): "*",
        FQN("operator::u32_lshift"): "<<",
        FQN("operator::u32_rshift"): ">>",
        FQN("operator::u32_and"): "&",
        FQN("operator::u32_or"): "|",
        FQN("operator::u32_xor"): "^",
        FQN("operator::u32_eq"): "==",
        FQN("operator::u32_ne"): "!=",
        FQN("operator::u32_lt"): "<",
        FQN("operator::u32_le"): "<=",
        FQN("operator::u32_gt"): ">",
        FQN("operator::u32_ge"): ">=",
        #
        FQN("operator::i64_add"): "+",
        FQN("operator::i64_sub"): "-",
        FQN("operator::i64_mul"): "*",
        FQN("operator::i64_lshift"): "<<",
        FQN("operator::i64_rshift"): ">>",
        FQN("operator::i64_and"): "&",
        FQN("operator::i64_or"): "|",
        FQN("operator::i64_xor"): "^",
        FQN("operator::i64_eq"): "==",
        FQN("operator::i64_ne"): "!=",
        FQN("operator::i64_lt"): "<",
        FQN("operator::i64_le"): "<=",
        FQN("operator::i64_gt"): ">",
        FQN("operator::i64_ge"): ">=",
        #
        FQN("operator::u64_add"): "+",
        FQN("operator::u64_sub"): "-",
        FQN("operator::u64_mul"): "*",
        FQN("operator::u64_lshift"): "<<",
        FQN("operator::u64_rshift"): ">>",
        FQN("operator::u64_and"): "&",
        FQN("operator::u64_or"): "|",
        FQN("operator::u64_xor"): "^",
        FQN("operator::u64_eq"): "==",
        FQN("operator::u64_ne"): "!=",
        FQN("operator::u64_lt"): "<",
        FQN("operator::u64_le"): "<=",
        FQN("operator::u64_gt"): ">",
        FQN("operator::u64_ge"): ">=",
        #
        FQN("operator::f64_add"): "+",
        FQN("operator::f64_sub"): "-",
        FQN("operator::f64_mul"): "*",
        FQN("unsafe::f64_ieee754_div"): "/",
        FQN("operator::f64_eq"): "==",
        FQN("operator::f64_ne"): "!=",
        FQN("operator::f64_lt"): "<",
        FQN("operator::f64_le"): "<=",
        FQN("operator::f64_gt"): ">",
        FQN("operator::f64_ge"): ">=",
        # the following are NOT special cased, and are implemented in
        # operator.h. They are listed here to make emphasize that they are not
        # omitted from above by mistake:
        # T is any of the following types: i8, u8, i32, u32, f32 and f64
        # FQN('operator::T_div')
        # FQN('operator::T_floordiv')
        # FQN('operator::T_mod')
        # FQN('unsafe::T_unchecked_div')
        # FQN('unsafe::T_unchecked_floordiv')
        # FQN('unsafe::T_unchecked_mod')
    }

    FQN2UnaryOp = {
        FQN("operator::i8_neg"): "-",
        FQN("operator::i32_neg"): "-",
        FQN("operator::i64_neg"): "-",
        FQN("operator::f64_neg"): "-",
    }

    def fmt_expr_Call(self, call: ast.Call) -> C.Expr:
        assert isinstance(call.func, ast.FQNConst), (
            "indirect calls are not supported yet"
        )
        fqn = call.func.fqn

        irtag = self.ctx.vm.get_irtag(fqn)
        if call.func.fqn.modname == "jsffi":
            self.cmodw.emit_jsffi_error_maybe()

        if op := self.FQN2BinOp.get(fqn):
            # binop special case
            assert len(call.args) == 2
            l, r = [self.fmt_expr(arg) for arg in call.args]
            return C.BinOp(op, l, r)

        elif op := self.FQN2UnaryOp.get(fqn):
            # unary op special case
            assert len(call.args) == 1
            v = self.fmt_expr(call.args[0])
            return C.UnaryOp(op, v)

        elif irtag.tag == "struct.make":
            return self.fmt_struct_make(fqn, call, irtag)

        elif irtag.tag == "struct.getfield":
            return self.fmt_struct_getfield(fqn, call, irtag)

        elif irtag.tag in ("simd.make", "simd.splat", "simd.zeros", "simd.iota"):
            return self.fmt_simd_make(fqn, call, irtag)

        elif irtag.tag == "simd.with_lane":
            return self.fmt_simd_with_lane(fqn, call)

        elif irtag.tag == "simd.getitem":
            return self.fmt_simd_getitem(fqn, call)

        elif irtag.tag in ("simd.binop", "simd.cmp"):
            return self.fmt_simd_binop(fqn, call, irtag)

        elif irtag.tag == "simd.elementwise":
            return self.fmt_simd_elementwise(fqn, call, irtag)

        elif irtag.tag == "simd.lanewise":
            return self.fmt_simd_lanewise(fqn, call, irtag)

        elif irtag.tag == "simd.select":
            return self.fmt_simd_select(fqn, call)

        elif irtag.tag == "simd.reduce":
            return self.fmt_simd_reduce(fqn, call, irtag)

        elif irtag.tag == "simd.anyall":
            return self.fmt_simd_anyall(fqn, call, irtag)

        elif irtag.tag == "simd.reinterpret":
            return self.fmt_simd_reinterpret(fqn, call)

        elif irtag.tag == "simd.convert":
            return self.fmt_simd_convert(fqn, call)

        elif irtag.tag == "ptr.getfield":
            return self.fmt_ptr_getfield(fqn, call, irtag)

        elif irtag.tag == "ptr.setfield":
            return self.fmt_ptr_setfield(fqn, call)

        elif irtag.tag == "ptr.deref":
            # this is not strictly necessary as it's just a generic call, but
            # we handle ptr.deref explicitly for extra clarity
            return self.fmt_generic_call(fqn, call)

        elif irtag.tag == "ptr.weaken_align":
            return self.fmt_ptr_weaken_align(fqn, call)

        elif irtag.tag == "unsafe.cast":
            return self.fmt_cast(fqn, call)

        elif irtag.tag == "unsafe.align_cast":
            return self.fmt_align_cast(fqn, call, irtag)

        elif irtag.tag in ("ptr.getitem", "ptr.store"):
            # see unsafe/ptr.py::w_GETITEM and w_SETITEM there, we insert an
            # extra "w_loc" argument, which is not needed by the C backend
            # because we rely on C's own mechanism to get line numbers.
            # Moreover, we don't have a way to render "W_Loc" consts to C.
            #
            # So, we just remove the last arguments. Note that this much match
            # with the signature of the load/store functions generated by
            # unsafe.h:SPY_PTR_FUNCTIONS.
            assert (
                isinstance(call.args[-1], ast.Const)
                and call.args[-1].w_T is TYPES.w_Loc
            )
            call.args.pop()  # remove it
            return self.fmt_generic_call(fqn, call)

        elif irtag.tag == "unsafe.memop":
            # ptr_copy, ptr_move, etc.
            return self.fmt_memop(fqn, call, irtag)

        elif irtag.tag == "object.repr":
            return self.fmt_object_repr(call, irtag)

        else:
            return self.fmt_generic_call(fqn, call)

    def fmt_object_repr(self, call: ast.Call, irtag: IRTag) -> C.Expr:
        # Fallback repr() for objects which don't define __repr__
        assert len(call.args) == 1
        # Use human_name(vm), so that we honor vm.fqn_human_aliases.
        # Keep in sync with w_generic_repr in spy/vm/object.py.
        tname = irtag.data["w_T"].fqn.human_name(self.ctx.vm)
        lit = ast.StrLiteral(call.loc, f"<spy `{tname}` object>")
        return self.fmt_expr_StrLiteral(lit)

    def fmt_generic_call(self, fqn: FQN, call: ast.Call) -> C.Expr:
        # default case: call a function with the corresponding name
        self.ctx.add_include_maybe(fqn)
        c_name = fqn.c_name
        c_args = [self.fmt_expr(arg) for arg in call.args]
        return C.Call(c_name, c_args)

    def fmt_struct_make(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        c_structtype = self.ctx.c_restype_by_fqn(fqn)
        c_args = [self.fmt_expr(arg) for arg in call.args]
        strargs = ", ".join(map(str, c_args))
        return C.Cast(c_structtype, C.Literal("{ %s }" % strargs))

    def fmt_struct_getfield(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        assert len(call.args) == 1
        c_struct = self.fmt_expr(call.args[0])
        name = irtag.data["name"]
        return C.Dot(c_struct, name)

    def fmt_ptr_weaken_align(self, fqn: FQN, call: ast.Call) -> C.Expr:
        """
        gc_ptr[T, align(N)] -> gc_ptr[T, align(M)] weakening conversion. Both types have
        byte-identical C layout ({T *p; length}), so this is just a
        relabeling.
        """
        assert len(call.args) == 1
        w_srcT = call.args[0].w_T
        assert w_srcT is not None
        assert call.w_T is not None
        c_src = self.fmt_expr(call.args[0])
        c_srctype = self.ctx.w2c(w_srcT)
        c_targettype = self.ctx.w2c(call.w_T)
        c_p = C.Literal(f"({c_src}).p")
        c_length = C.Call(f"{c_srctype}_get_length", [c_src])
        return C.Call(f"{c_targettype}_from_raw", [c_p, c_length])

    def fmt_cast(self, fqn: FQN, call: ast.Call) -> C.Expr:
        """
        cast[DstItemT](ptr) -> ptr with a new item type, same address and alignment.
        """
        assert len(call.args) == 1
        w_srcT = call.args[0].w_T
        assert isinstance(w_srcT, W_PtrType)
        c_src = self.fmt_expr(call.args[0])
        c_srctype = self.ctx.w2c(w_srcT)
        w_dstT = call.w_T
        assert isinstance(w_dstT, W_PtrType)
        c_targettype = self.ctx.w2c(w_dstT)

        src_size = sizeof(w_srcT.w_itemT)
        dst_size = sizeof(w_dstT.w_itemT)

        c_itemtype = self.ctx.w2c(w_dstT.w_itemT)
        c_p = C.Literal(f"({c_itemtype} *)({c_src}).p")
        c_old_length = C.Call(f"{c_srctype}_get_length", [c_src])
        c_new_length = C.Literal(f"(({c_old_length}) * {src_size} / {dst_size})")
        return C.Call(f"{c_targettype}_from_raw", [c_p, c_new_length])

    def fmt_align_cast(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        """
        align_cast[N](ptr) -> ptr with a new alignment, same address and item type.
        """
        assert len(call.args) == 1
        w_srcT = call.args[0].w_T
        assert isinstance(w_srcT, W_PtrType)
        c_src = self.fmt_expr(call.args[0])
        c_srctype = self.ctx.w2c(w_srcT)
        c_targettype = self.ctx.c_restype_by_fqn(fqn)

        dst_align = irtag.data["dst_align"]
        src_align = irtag.data["src_align"]

        c_p = C.Literal(f"({c_src}).p")
        c_length = C.Call(f"{c_srctype}_get_length", [c_src])

        if dst_align > src_align:
            c_checked_p = C.Call("spy_check_align", [c_p, C.Literal(str(dst_align))])
            return C.Call(f"{c_targettype}_from_raw", [c_checked_p, c_length])
        else:
            return C.Call(f"{c_targettype}_from_raw", [c_p, c_length])

    def fmt_simd_make(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        w_func = self.ctx.vm.lookup_global(fqn)
        assert isinstance(w_func, W_Func)
        w_simdtype = w_func.w_functype.w_restype
        assert isinstance(w_simdtype, W_SimdType)
        c_simdtype = self.ctx.w2c(w_simdtype)

        c_args = [self.fmt_expr(arg) for arg in call.args]
        if irtag.tag == "simd.zeros":
            # SIMD[T, N].zeros() -> (V){ 0 }: a partial initializer zeroes
            # all the remaining lanes
            strargs = "0"
        elif irtag.tag == "simd.splat":
            # SIMD[T, N].splat(x) -> (V){x, x, ..., x}
            assert len(c_args) == 1
            s_arg = str(c_args[0])
            strargs = ", ".join([s_arg] * w_simdtype.length)
        elif irtag.tag == "simd.iota":
            return self.fmt_simd_iota(w_simdtype, c_simdtype, c_args)
        elif irtag.tag == "simd.make":
            # SIMD[T, N](v0, ..., v_{N-1}) -> (V){v0, ..., v_{N-1}}
            strargs = ", ".join(map(str, c_args))
        else:
            assert False
        return C.Cast(c_simdtype, C.Literal("{ %s }" % strargs))

    def fmt_simd_iota(
        self, w_simdtype: W_SimdType, c_simdtype: C_Type, c_args: list[C.Expr]
    ) -> C.Expr:
        """
        SIMD[T, N].iota(start, step) -> splat(start) + splat(step) * {0, 1, ..., N-1}

        For integer lanes the arithmetic is done on the unsigned counterpart
        of T, because `step * i` can overflow T (undefined behavior for signed
        types) even when every lane is representable.

        Since the lanes are monotonic in i, checking the last lane is enough
        to guarantee that none overflows.
        """
        assert len(c_args) == 2
        s_start, s_step = str(c_args[0]), str(c_args[1])
        vm = self.ctx.vm
        w_dtype = w_simdtype.w_dtype
        N = w_simdtype.length
        c_dtype = self.ctx.w2c(w_dtype)
        ramp = ", ".join(str(i) for i in range(N))
        decl = f"{c_dtype} _spy_start = ({s_start}); {c_dtype} _spy_step = ({s_step}); "

        if w_dtype in (B.w_f32, B.w_f64):
            # the ramp is exactly representable in f32 and f64 (for any
            # reasonable N), no overflow check for floats
            return C.Literal(
                f"({{ {decl}({c_simdtype}){{ {ramp} }} * _spy_step + _spy_start; }})"
            )

        # int lanes must not overflow: emit a runtime check which panics on overflow
        limits = vm.int_limits(w_dtype)
        assert limits is not None
        w_utype = vm.make_unsigned_type(w_dtype)
        c_utype = self.ctx.w2c(w_utype)
        nbytes = sizeof(w_dtype) * N
        base = str(c_dtype).upper().replace("_T", "")
        c_min = "0" if limits[0] == 0 else f"{base}_MIN"
        c_max = f"{base}_MAX"
        # a type wide enough so that start + step * (N-1) cannot overflow it
        c_wide = "int64_t" if sizeof(w_dtype) < 8 else "__int128"
        t = w_simdtype.fqn.human_name(vm)
        dtype = w_dtype.fqn.human_name(vm)
        c_msg = C.Literal.from_bytes(f"`{t}.iota` overflows `{dtype}`".encode())
        return C.Literal(
            f"({{ "
            f"typedef {c_utype} _spy_U __attribute__((vector_size({nbytes}))); "
            f"{decl}"
            f"{c_wide} _spy_last = ({c_wide})_spy_start + ({c_wide})_spy_step * {N - 1}; "
            f"if (_spy_last < {c_min} || _spy_last > {c_max}) "
            f'spy_panic("PanicError", {c_msg}, __FILE__, __LINE__); '
            f"({c_simdtype})((_spy_U){{ {ramp} }} * ({c_utype})_spy_step "
            f"+ ({c_utype})_spy_start); "
            f"}})"
        )

    def fmt_simd_with_lane(self, fqn: FQN, call: ast.Call) -> C.Expr:
        # v._with_lane(i, x): vectors are values, so we modify a copy. A
        # GNU statement expression is the only way to do it in one expression.
        assert len(call.args) == 3
        c_v = self.fmt_expr(call.args[0])
        c_i = self.fmt_expr(call.args[1])
        c_x = self.fmt_expr(call.args[2])
        assert call.w_T is not None
        c_simdtype = self.ctx.w2c(call.w_T)
        return C.Literal(
            f"({{ {c_simdtype} _spy_v = {c_v}; _spy_v[{c_i}] = {c_x}; _spy_v; }})"
        )

    def fmt_simd_getitem(self, fqn: FQN, call: ast.Call) -> C.Expr:
        assert len(call.args) == 2
        c_v = self.fmt_expr(call.args[0])
        c_i = self.fmt_expr(call.args[1])
        return C.Index(c_v, c_i)

    def fmt_simd_binop(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        # also used for comparisons: the result is the mask vector of gcc/clang
        assert len(call.args) == 2
        c_l = self.fmt_expr(call.args[0])
        c_r = self.fmt_expr(call.args[1])
        return C.BinOp(irtag.data["op"], c_l, c_r)

    def fmt_simd_elementwise(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        # The macros are defined in libspy's simd.h: clang's real vector builtins,
        # or a generic implementation for gcc.
        fn = irtag.data["fn"]
        if fn == "abs":
            # the generic implementations are different for ints and floats
            w_simdtype = call.w_T
            assert isinstance(w_simdtype, W_SimdType)
            is_int = w_simdtype.w_dtype in SIMD_INT_DTYPES
            fn = "abs_int" if is_int else "abs_float"
        return C.Call(f"spy_simd_{fn}", self.fmt_simd_macro_args(call))

    def fmt_simd_lanewise(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        # a loop over the scalar libm function, see `spy_simd_lanewise_*` in
        # libspy's simd.h
        return C.Call(
            f"spy_simd_lanewise_{irtag.data['fn']}", self.fmt_simd_macro_args(call)
        )

    def fmt_simd_macro_args(self, call: ast.Call) -> list[C.Expr]:
        # the arguments are wrapped in parentheses: they can contain commas outside
        # of parentheses (e.g. a compound literal `(V){a, b}`), which would be
        # split into several macro arguments
        return [C.Literal(f"({self.fmt_expr(arg)})") for arg in call.args]

    def fmt_simd_select(self, fqn: FQN, call: ast.Call) -> C.Expr:
        # call.args = [mask, a, b]
        from spy.vm.modules._simd import W_SimdType

        assert len(call.args) == 3
        w_func = self.ctx.vm.lookup_global(fqn)
        assert isinstance(w_func, W_Func)
        w_mask_t = w_func.w_functype.params[0].w_T
        w_op_t = w_func.w_functype.w_restype
        assert isinstance(w_mask_t, W_SimdType)
        assert isinstance(w_op_t, W_SimdType)
        c_mask_t = self.ctx.w2c(w_mask_t)
        c_op_t = self.ctx.w2c(w_op_t)
        c_m = self.fmt_expr(call.args[0])
        c_a = self.fmt_expr(call.args[1])
        c_b = self.fmt_expr(call.args[2])
        # (T)((m & (M)a) | (~m & (M)b))
        blend = C.BinOp(
            "|",
            C.BinOp("&", c_m, C.Cast(c_mask_t, c_a)),
            C.BinOp("&", C.UnaryOp("~", c_m), C.Cast(c_mask_t, c_b)),
        )
        return C.Cast(c_op_t, blend)

    def fmt_simd_reduce(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        # v.reduce_add() etc.: an unrolled left-to-right fold inside a GNU statement expression
        assert len(call.args) == 1
        w_simdtype = call.args[0].w_T
        assert isinstance(w_simdtype, W_SimdType)
        w_dtype = w_simdtype.w_dtype
        N = w_simdtype.length
        op = irtag.data["op"]
        c_v = self.fmt_expr(call.args[0])
        c_simdtype = self.ctx.w2c(w_simdtype)
        c_dtype = self.ctx.w2c(w_dtype)
        decl = f"{c_simdtype} _spy_v = {c_v}; "

        if op in ("add", "mul"):
            c_op = "+" if op == "add" else "*"
            if w_dtype in SIMD_INT_DTYPES:
                # signed overflow is UB in C: accumulate in the unsigned
                # counterpart of the lane type and cast back at the end
                w_utype = self.ctx.vm.make_unsigned_type(w_dtype)
                c_utype = self.ctx.w2c(w_utype)
                lanes = [f"({c_utype})_spy_v[{i}]" for i in range(N)]
            else:
                lanes = [f"_spy_v[{i}]" for i in range(N)]
            expr = lanes[0]
            for lane in lanes[1:]:
                expr = f"({expr} {c_op} {lane})"
            if w_dtype in SIMD_INT_DTYPES:
                expr = f"({c_dtype})({expr})"
            return C.Literal(f"({{ {decl}{expr}; }})")

        # min/max: a NaN lane never wins unless it is lane 0
        c_cmp = "<" if op == "min" else ">"
        stmts = f"{c_dtype} _spy_acc = _spy_v[0]; "
        for i in range(1, N):
            stmts += (
                f"_spy_acc = _spy_v[{i}] {c_cmp} _spy_acc ? _spy_v[{i}] : _spy_acc; "
            )
        return C.Literal(f"({{ {decl}{stmts}_spy_acc; }})")

    def fmt_simd_anyall(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        # v.any() / v.all(): lane != 0 for every dtype (NaN counts as non-zero)
        assert len(call.args) == 1
        w_simdtype = call.args[0].w_T
        assert isinstance(w_simdtype, W_SimdType)
        N = w_simdtype.length
        op = irtag.data["op"]
        c_v = self.fmt_expr(call.args[0])
        c_simdtype = self.ctx.w2c(w_simdtype)
        c_bool = self.ctx.w2c(B.w_bool)
        c_op = "||" if op == "any" else "&&"
        cond = f" {c_op} ".join(f"_spy_v[{i}] != 0" for i in range(N))
        return C.Literal(
            f"({{ {c_simdtype} _spy_v = {c_v}; {c_bool} _spy_r = {cond}; _spy_r; }})"
        )

    def fmt_simd_reinterpret(self, fqn: FQN, call: ast.Call) -> C.Expr:
        # v.reinterpret_as(T): a value cast between vector types of the same
        # size is a bit-level reinterpretation
        assert len(call.args) == 1
        c_v = self.fmt_expr(call.args[0])
        assert call.w_T is not None
        c_targettype = self.ctx.w2c(call.w_T)
        return C.Cast(c_targettype, c_v)

    def fmt_simd_convert(self, fqn: FQN, call: ast.Call) -> C.Expr:
        # v.convert_to(T): per-lane numeric conversion (int -> float). The lane
        # count is the same, so __builtin_convertvector applies (gcc >= 9
        # and clang).
        assert len(call.args) == 1
        c_v = self.fmt_expr(call.args[0])
        assert call.w_T is not None
        c_targettype = self.ctx.w2c(call.w_T)
        return C.Literal(f"__builtin_convertvector({c_v}, {c_targettype})")

    def fmt_ptr_getfield(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        assert isinstance(call.args[1], ast.StrLiteral)
        c_ptr = self.fmt_expr(call.args[0])
        attr = call.args[1].value
        offset = call.args[2]  # ignored

        w_ptr = call.args[0].w_T
        if isinstance(w_ptr, W_PtrType) and w_ptr.is_under_aligned_field(attr):
            c_ptrtype = self.ctx.w2c(w_ptr)
            return C.Call(f"{c_ptrtype}$getfield_{attr}_unaligned", [c_ptr])

        c_field = C.PtrField(c_ptr, attr)
        if irtag.data["by"] == "byref":
            c_restype = self.ctx.c_restype_by_fqn(fqn)
            return C.PtrFieldByRef(c_restype, c_field)
        else:
            return c_field

    def fmt_ptr_setfield(self, fqn: FQN, call: ast.Call) -> C.Expr:
        assert isinstance(call.args[1], ast.StrLiteral)
        c_ptr = self.fmt_expr(call.args[0])
        attr = call.args[1].value
        offset = call.args[2]  # ignored
        c_rval = self.fmt_expr(call.args[3])

        w_ptr = call.args[0].w_T
        if isinstance(w_ptr, W_PtrType) and w_ptr.is_under_aligned_field(attr):
            c_ptrtype = self.ctx.w2c(w_ptr)
            return C.Call(f"{c_ptrtype}$setfield_{attr}_unaligned", [c_ptr, c_rval])

        c_lval = C.PtrField(c_ptr, attr)
        return C.BinOp("=", c_lval, c_rval)

    def fmt_memop(self, fqn: FQN, call: ast.Call, irtag: IRTag) -> C.Expr:
        cfunc = irtag.data["cfunc"]
        assert cfunc in (
            "spy_ptr_copy",
            "spy_ptr_copy_slice",
            "spy_ptr_move",
            "spy_ptr_move_slice",
            "spy_ptr_cmp",
            "spy_ptr_cmp_slice",
            "spy_ptr_setbytes",
            "spy_ptr_setbytes_slice",
        )
        c_args = [self.fmt_expr(arg) for arg in call.args]
        return C.Call(cfunc, c_args)
