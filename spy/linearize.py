"""
Linearize: IR-to-IR pass which rewrites an already-redshifted AST so that
expression evaluation order is explicit at the statement level.

It runs AFTER doppler and BEFORE the C backend.

The original problem is that Python and SPy guarantee left-to-right evaluation of
expressions, while C doesn't most of the time.  Take this example:

    def foo() -> int:
        print('foo')
        return 1

    def bar() -> int:
        print('bar')
        return 2


    def fn(a: int, b: int) -> int:
        return a + b

    def main() -> None:
        fn(foo(), bar())

SPy guarantees that `foo` is called before `bar`, and thus the output is always
`foo\nbar`.

However, C doesn't guarantee order of evaluation. So a naive C translation into
`fn(foo(), bar())` might print `bar\nfoo`.

The solution is to emit something like this:

    int main(void) {
        int $v0 = foo();
        int $v1 = bar();
        fn($v0, $v1);
    }

"Linearize" does exactly that, so that the C backend has an easier time to emit the
correct C code.

The pass enforces two invariants on the output AST:

1. Flattening: ``ast.BlockExpr`` nodes are eliminated. Their ``body``
   statements are hoisted into statement position, and the ``value``
   expression takes the place of the BlockExpr in the surrounding context.

2. Sequencing: when an expression contains side-effecting subexpressions
   which may be evaluated in an order that C does not guarantee (e.g. the
   two operands of a ``+``, or the arguments of a call), the operands are
   spilled into temporaries in the correct left-to-right order.

Both transformations share the same machinery: a "hoisted statements" list
threaded through expression visitors, plus a helper which spills an expr to
a fresh temp and records the spill in that list.

Short-circuit / conditional contexts (``and``, ``or``, ternary-like
constructs) are lowered into explicit ``if`` statements whenever their
non-leading branch contains hoisted statements: we cannot spill *into* the
branch without changing evaluation semantics, so we must materialize the
branch as a proper conditional instead.
"""

from contextlib import contextmanager
from typing import TYPE_CHECKING, Iterator, Optional

from spy import ast
from spy.analyze.sym import FrameInfo, Scope, Symbol
from spy.location import Loc
from spy.util import magic_dispatch
from spy.vm.b import B
from spy.vm.function import W_ASTFunc, W_Func
from spy.vm.modules.operator import OP
from spy.vm.modules.unsafe.ptr import W_RefType

if TYPE_CHECKING:
    from spy.vm.object import W_Type
    from spy.vm.vm import SPyVM


IMMEDIATE_EXPRS = (
    ast.Const,
    ast.Literal,
    ast.StrLiteral,
    ast.BytesLiteral,
    ast.FQNConst,
)
NAME_EXPRS = (
    ast.NameLocalDirect,
    ast.NameOuterDirect,
    ast.NameOuterCell,
)


def linearize(vm: "SPyVM", w_func: W_ASTFunc) -> W_ASTFunc:
    """
    Run the linearize pass on the given already-redshifted function.
    """
    assert w_func.stage == "redshifted", "linearize must run after redshift"
    lin = Linearizer(vm, w_func)
    return lin.linearize()


class Linearizer:
    w_func: W_ASTFunc
    # new local variables introduced by spilling, mapped to their type
    new_locals: dict[str, "W_Type"]
    # monotonically increasing counter for fresh temp names
    tmp_counter: int
    # the currently-open "hoisted statements" list: expression visitors
    # append to this list when they need to hoist stmts out of an
    # expression (either from a BlockExpr body, or from spilling)
    hoisted: list[ast.Stmt]
    # the scope of the Block currently being rewritten; compiler-internal Blocks
    # synthesized here (break_if, short-circuit if) reuse it
    cur_scope: Optional[Scope]

    def __init__(self, vm: "SPyVM", w_func: W_ASTFunc) -> None:
        self.vm = vm
        self.w_func = w_func
        self.new_locals = {}
        self.new_symbols: list[Symbol] = []
        self.tmp_counter = 0
        self.hoisted = []
        self.cur_scope = None

    def linearize(self) -> W_ASTFunc:
        funcdef = self.w_func.funcdef
        new_body = self.rewrite_block(funcdef.body)
        new_frameinfo = self._copy_frameinfo(funcdef.frameinfo)
        new_funcdef = funcdef.replace(
            stage="linearized", body=new_body, _frameinfo=new_frameinfo
        )
        new_funcdef.assert_valid_at("linearized")

        assert self.w_func.locals_types_w is not None
        new_locals_types_w = dict(self.w_func.locals_types_w)
        new_locals_types_w.update(self.new_locals)

        w_newfunc = W_ASTFunc(
            fqn=self.w_func.fqn,
            closure=self.w_func.closure,
            w_functype=self.w_func.w_functype,
            funcdef=new_funcdef,
            defaults_w=self.w_func.defaults_w,
            stage="linearized",
            locals_types_w=new_locals_types_w,
            is_force_inline=self.w_func.is_force_inline,
            is_pure=self.w_func._is_pure,
        )
        # mark the original function as invalid
        self.w_func.replace_with(w_newfunc)
        return w_newfunc

    # ==== helpers ====

    def _copy_frameinfo(self, frameinfo: FrameInfo) -> FrameInfo:
        new_st = frameinfo.copy()
        for sym in self.new_symbols:
            new_st.add(sym)
        return new_st

    @contextmanager
    def capture_hoisted(self) -> "Iterator[list[ast.Stmt]]":
        """
        Open a fresh hoisted scope: within the ``with``-block, any stmt
        appended to ``self.hoisted`` is captured into the yielded list
        instead of leaking to the outer scope. On exit, the outer
        ``self.hoisted`` is restored.
        """
        captured: list[ast.Stmt] = []
        outer = self.hoisted
        self.hoisted = captured
        try:
            yield captured
        finally:
            self.hoisted = outer

    def is_spillable_type(self, w_T: "W_Type") -> bool:
        # raw_ref/gc_ref are C pointer-like views that cannot be materialized
        # as standalone local variables
        return not isinstance(w_T, W_RefType)

    def spill(self, expr: ast.Expr) -> ast.Expr:
        assert expr.w_T is not None
        if not self.is_spillable_type(expr.w_T):
            return expr
        loc = expr.loc
        name, sym = self.fresh_tmp(expr.w_T, loc)
        self.hoisted.append(ast.AssignLocal.make(loc, sym, expr, expr.w_T))
        return ast.NameLocalDirect(loc=loc, sym=sym, w_T=expr.w_T)

    def fresh_tmp(self, w_T: "W_Type", loc: Loc) -> tuple[str, Symbol]:
        """
        Allocate a fresh local name of the given type: $v0, $v1, ...
        """
        name = f"$v{self.tmp_counter}"
        self.tmp_counter += 1
        self.new_locals[name] = w_T
        sym = Symbol.new_tmp(name, loc)
        self.new_symbols.append(sym)
        return name, sym

    def rewrite_body(self, body: list[ast.Stmt]) -> list[ast.Stmt]:
        new_body: list[ast.Stmt] = []
        for stmt in body:
            with self.capture_hoisted() as hoisted:
                new_stmts = magic_dispatch(self, "rewrite_stmt", stmt)
            new_body += hoisted + new_stmts
        return new_body

    def rewrite_block(self, block: ast.Block) -> ast.Block:
        outer_scope = self.cur_scope
        self.cur_scope = block.scope
        try:
            return block.replace(body=self.rewrite_body(block.body))
        finally:
            self.cur_scope = outer_scope

    def rewrite_stmt_DesugaredStmt(self, stmt: ast.DesugaredStmt) -> list[ast.Stmt]:
        # drop DesugaredStmt: after linearize, only lowered nodes are left
        return self.rewrite_body(stmt.lowered)

    def rewrite_stmt_Return(self, ret: ast.Return) -> list[ast.Stmt]:
        to_spill = self.mark_to_spill([ret.value])
        new_value = self.rewrite_expr(ret.value, to_spill)
        return [ret.replace(value=new_value)]

    def rewrite_stmt_StmtExpr(self, stmt: ast.StmtExpr) -> list[ast.Stmt]:
        to_spill = self.mark_to_spill([stmt.value])
        new_value = self.rewrite_expr(stmt.value, to_spill)
        return [stmt.replace(value=new_value)]

    def rewrite_stmt_VarDef(self, vardef: ast.VarDef) -> list[ast.Stmt]:
        to_spill = self.mark_to_spill([vardef.type])
        assert not to_spill  # the type is blue, never spilled
        new_type = self.rewrite_expr(vardef.type, to_spill)
        if vardef.value is None:
            new_vardef = vardef.replace(type=new_type)
        else:
            to_spill = self.mark_to_spill([vardef.value])
            new_value = self.rewrite_expr(vardef.value, to_spill)
            new_vardef = vardef.replace(type=new_type, value=new_value)
        return [new_vardef]

    def rewrite_stmt_AssignLocal(self, assign: ast.AssignLocal) -> list[ast.Stmt]:
        to_spill = self.mark_to_spill([assign.expr.value])
        new_value = self.rewrite_expr(assign.expr.value, to_spill)
        return [assign.replace(expr=assign.expr.replace(value=new_value))]

    def rewrite_stmt_Assign(self, assign: ast.Assign) -> list[ast.Stmt]:
        to_spill = self.mark_to_spill([assign.value])
        new_value = self.rewrite_expr(assign.value, to_spill)
        return [assign.replace(value=new_value)]

    def rewrite_stmt_AssignCell(self, assign: ast.AssignCell) -> list[ast.Stmt]:
        to_spill = self.mark_to_spill([assign.expr.value])
        new_value = self.rewrite_expr(assign.expr.value, to_spill)
        return [assign.replace(expr=assign.expr.replace(value=new_value))]

    def rewrite_stmt_AssignUnpack(self, unpack: ast.AssignUnpack) -> list[ast.Stmt]:
        to_spill = self.mark_to_spill([unpack.value])
        new_value = self.rewrite_expr(unpack.value, to_spill)
        return [unpack.replace(value=new_value)]

    def rewrite_stmt_Pass(self, stmt: ast.Pass) -> list[ast.Stmt]:
        return [stmt]

    def rewrite_stmt_Break(self, stmt: ast.Break) -> list[ast.Stmt]:
        return [stmt]

    def rewrite_stmt_Continue(self, stmt: ast.Continue) -> list[ast.Stmt]:
        return [stmt]

    def rewrite_stmt_Assert(self, assert_node: ast.Assert) -> list[ast.Stmt]:
        exprs: list[ast.Expr] = [assert_node.test]
        if assert_node.msg is not None:
            exprs.append(assert_node.msg)
        to_spill = self.mark_to_spill(exprs)
        new_test = self.rewrite_expr(assert_node.test, to_spill)
        new_msg = (
            self.rewrite_expr(assert_node.msg, to_spill)
            if assert_node.msg is not None
            else None
        )
        return [assert_node.replace(test=new_test, msg=new_msg)]

    def rewrite_stmt_While(self, while_node: ast.While) -> list[ast.Stmt]:
        # Rewrite the test in a sandboxed hoisted scope. If it produces no
        # hoisted stmts, keep the While as-is. Otherwise lower to:
        #     while True:
        #         <test-hoisted>
        #         if not <test>:
        #             break
        #         <body>
        # so that the test's hoisted stmts re-run on every iteration.
        with self.capture_hoisted() as test_hoisted:
            to_spill = self.mark_to_spill([while_node.test])
            new_test = self.rewrite_expr(while_node.test, to_spill)

        new_body = self.rewrite_block(while_node.body)

        if not test_hoisted:
            return [while_node.replace(test=new_test, body=new_body)]

        loc = while_node.loc
        true_const = ast.Const(loc=loc, w_val=B.w_True, w_T=B.w_bool)
        not_test = ast.Call(
            loc=loc,
            func=ast.FQNConst(loc=loc, fqn=OP.w_bool_not.fqn, w_T=B.w_dynamic),
            args=[new_test],
            w_T=B.w_bool,
        )
        break_if = ast.If(
            loc=loc,
            test=not_test,
            then=ast.Block(
                loc=loc,
                body=[ast.Break(loc=loc)],
                scope=new_body.scope,
            ),
            else_=ast.Block(loc=loc, body=[], scope=new_body.scope),
        )
        new_while_body = new_body.replace(
            body=test_hoisted + [break_if] + new_body.body
        )
        return [while_node.replace(test=true_const, body=new_while_body)]

    def rewrite_stmt_If(self, if_node: ast.If) -> list[ast.Stmt]:
        to_spill = self.mark_to_spill([if_node.test])
        new_test = self.rewrite_expr(if_node.test, to_spill)
        new_then = self.rewrite_block(if_node.then)
        new_else = self.rewrite_block(if_node.else_)
        return [if_node.replace(test=new_test, then=new_then, else_=new_else)]

    # ==== pass 1: mark ====
    #
    # Determine which expressions should be spilled to guarantee the right order of
    # evaluation.
    #
    # Expressions can be:
    #   - immediate (e.g. constants and literals) or calls to pure functions: no side
    #     effects, no dependence on mutable state; never spilled. Note that for a call
    #     to a pure function we check only the callee: the args are checked separately,
    #     because they are visited by walk_postorder.
    #
    #   - names: trivially side-effect free, but they are not pure because earlier calls
    #     might modify their value. The gets added to `pending_spills`
    #
    #   - side-effecting (impure Call, or anything not whitelisted): acts
    #     as a sequence point. Promote ``pending_spills`` into ``to_spill``
    #     and mark self for spill.

    def is_immediate_expr(self, expr: ast.Expr) -> bool:
        return isinstance(expr, IMMEDIATE_EXPRS)

    def is_call_to_pure_func(self, expr: ast.Expr) -> bool:
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.FQNConst):
            w_obj = self.vm.lookup_global(expr.func.fqn)
            return isinstance(w_obj, W_Func) and w_obj.is_pure()
        return False

    def walk_postorder(self, top: ast.Expr) -> "Iterator[ast.Expr]":
        """
        Visit children of the given expr in postorder, which is the same order as
        normal Python/SPy evaluation order.

        E.g. for `fn(1, 2, 3)` we evaluate them as `1, 2, 3, fn(...)`.

        This is like `ast.Node.walk_postorder(ast.Expr)`, but with a special case for
        `BlockExpr`, which is always treated as an opaque node with side effects (the
        .body and .value of BlockExpr will be re-linearized when rewritten).
        """
        if isinstance(top, ast.DesugaredExpr):
            # linearize ignore and drop DesugaredExpr, just visit its lowered body
            yield from self.walk_postorder(top.lowered)
            return
        if not isinstance(top, ast.BlockExpr):
            for child in top.get_children():
                if isinstance(child, ast.Expr):
                    yield from self.walk_postorder(child)
        yield top

    def mark_to_spill(self, top_exprs: list[ast.Expr]) -> set[ast.Expr]:
        """
        Walk all the given exprs and determine which sub-exprs are to spill.

        If the stmt has only ONE top-level expr (e.g. Return, StmtExpr), that expr is at
        a sequence point w.r.t. the containing stmt and is never spilled.  This is just
        a minor cosmetic optimization to avoid things like:
            v2 = ...;
            return v2;

        we can directly do:
            return ...;
        """
        to_skip = top_exprs[0] if len(top_exprs) == 1 else None
        while isinstance(to_skip, ast.DesugaredExpr):
            to_skip = to_skip.lowered
        pending_spills: set[ast.Expr] = set()
        to_spill: set[ast.Expr] = set()
        for top in top_exprs:
            for node in self.walk_postorder(top):
                if node is to_skip:
                    continue
                if self.is_immediate_expr(node) or self.is_call_to_pure_func(node):
                    continue
                if isinstance(node, NAME_EXPRS):
                    pending_spills.add(node)
                    continue
                # side-effecting: flush pending into to_spill and mark self
                to_spill |= pending_spills
                pending_spills.clear()
                to_spill.add(node)
        return to_spill

    # ==== pass 2: rewrite ====

    def rewrite_expr(self, expr: ast.Expr, to_spill: set[ast.Expr]) -> ast.Expr:
        new_expr = magic_dispatch(self, "rewrite_expr", expr, to_spill)
        if expr in to_spill:
            return self.spill(new_expr)
        return new_expr

    def rewrite_expr_And(self, and_: ast.And, to_spill: set[ast.Expr]) -> ast.Expr:
        return self._rewrite_short_circuit(and_, "and")

    def rewrite_expr_Or(self, or_: ast.Or, to_spill: set[ast.Expr]) -> ast.Expr:
        return self._rewrite_short_circuit(or_, "or")

    def _rewrite_short_circuit(self, op: "ast.And | ast.Or", kind: str) -> ast.Expr:
        # Rewrite the LHS normally: its hoists go to the outer scope (LHS
        # is always evaluated).
        to_spill_left = self.mark_to_spill([op.left])
        new_left = self.rewrite_expr(op.left, to_spill_left)

        # Rewrite the RHS in a sandboxed hoisted scope so we can see
        # whether it produces any hoisted stmts. If it doesn't, we can
        # keep the And/Or expr as-is.
        with self.capture_hoisted() as rhs_hoisted:
            to_spill_right = self.mark_to_spill([op.right])
            new_right = self.rewrite_expr(op.right, to_spill_right)

        if not rhs_hoisted:
            return op.replace(left=new_left, right=new_right)

        # RHS has hoists: lower to an explicit if/else so that the hoists
        # only run on the short-circuit path.
        loc = op.loc
        assert op.w_T is not None
        name, sym = self.fresh_tmp(op.w_T, loc)
        assign_rhs = ast.AssignLocal.make(loc, sym, new_right, op.w_T)

        # new_left is used as both the if-test and the value for the
        # short-circuit branch; spill it if needed so it is only evaluated once.
        # Names are safe to reuse without spilling (reading a name is not a call).
        if not isinstance(new_left, NAME_EXPRS):
            new_left = self.spill(new_left)
        assign_left = ast.AssignLocal.make(loc, sym, new_left, op.w_T)

        if kind == "and":
            then_body: list[ast.Stmt] = rhs_hoisted + [assign_rhs]
            else_body: list[ast.Stmt] = [assign_left]
        else:  # or
            then_body = [assign_left]
            else_body = rhs_hoisted + [assign_rhs]

        if_stmt = ast.If(
            loc=loc,
            test=new_left,
            then=ast.Block(loc=loc, body=then_body, scope=self.cur_scope),
            else_=ast.Block(loc=loc, body=else_body, scope=self.cur_scope),
        )
        self.hoisted.append(if_stmt)
        return ast.NameLocalDirect(loc=loc, sym=sym, w_T=op.w_T)

    def rewrite_expr_BlockExpr(
        self, block: ast.BlockExpr, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        # hoist the body into the surrounding stmt context (each body
        # stmt is itself linearized) and return the rewritten value.
        self.hoisted += self.rewrite_body(block.body)
        return self.rewrite_expr(block.value, to_spill)

    def rewrite_expr_DesugaredExpr(
        self, expr: ast.DesugaredExpr, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        # drop DesugaredExpr and keep only the lowered nodes
        return self.rewrite_expr(expr.lowered, to_spill)

    def rewrite_expr_Call(self, call: ast.Call, to_spill: set[ast.Expr]) -> ast.Expr:
        new_func = self.rewrite_expr(call.func, to_spill)
        new_args = [self.rewrite_expr(a, to_spill) for a in call.args]
        return call.replace(func=new_func, args=new_args)

    def rewrite_expr_AssignExprLocal(
        self, assign: ast.AssignExprLocal, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        new_value = self.rewrite_expr(assign.value, to_spill)
        return assign.replace(value=new_value)

    def rewrite_expr_AssignExprCell(
        self, assign: ast.AssignExprCell, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        new_value = self.rewrite_expr(assign.value, to_spill)
        return assign.replace(value=new_value)

    def rewrite_expr_Tuple(self, tup: ast.Tuple, to_spill: set[ast.Expr]) -> ast.Expr:
        new_items = [self.rewrite_expr(item, to_spill) for item in tup.items]
        return tup.replace(items=new_items)

    def rewrite_expr_FQNConst(
        self, const: ast.FQNConst, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        return const

    def rewrite_expr_NameLocalDirect(
        self, name: ast.NameLocalDirect, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        return name

    def rewrite_expr_NameOuterDirect(
        self, name: ast.NameOuterDirect, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        return name

    def rewrite_expr_NameOuterCell(
        self, name: ast.NameOuterCell, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        return name

    def rewrite_expr_StrLiteral(
        self, const: ast.StrLiteral, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        return const

    def rewrite_expr_BytesLiteral(
        self, const: ast.BytesLiteral, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        return const

    def rewrite_expr_Const(self, const: ast.Const, to_spill: set[ast.Expr]) -> ast.Expr:
        return const

    def rewrite_expr_Literal(
        self, const: ast.Literal, to_spill: set[ast.Expr]
    ) -> ast.Expr:
        assert False, "ast.Literal should not appear after redshift"
