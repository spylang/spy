import dataclasses
from typing import Any, Optional

from spy import ast
from spy.analyze.sym import FrameInfo, Scope, Symbol

Memo = dict[ast.Node, ast.Node]  # used by rename_syms::visit


def rename_syms(
    node: ast.Node,
    rename: dict[Symbol, Symbol],
    frameinfo: FrameInfo,
) -> ast.Node:
    """
    Return a deep copy of `node` in which every Symbol in `rename` is replaced by
    its new Symbol.  Used by shift_stmt_ForUnroll and by @force_inline.

    `Scope` objects attached to `ast.Block` nodes are copied by calling
    `scope.clone(parent, rename, frameinfo)`. This is needed to make sure that
    Block.scope info are up to date, which is needed for astcompile_interactive and
    SPdb.

    `frameinfo` is the FrameInfo which contains the new symbols, i.e. the one of the
    frame where the copied code will live.

    Nodes of type ast.FuncDef and ast.ClassDef are not visited: they have their own
    frameinfo.
    """
    slots = {old.slot_name: new.slot_name for old, new in rename.items()}
    scopes: dict[Scope, Scope] = {}

    def clone_scope(scope: Scope) -> Scope:
        # The scope of the root of the cloned scope keeps the original parent, the
        # nested ones are attached to the clone of their parent.
        if scope not in scopes:
            parent = scope.parent
            if parent is not None:
                parent = scopes.get(parent, parent)
            scopes[scope] = scope.clone(parent, rename, frameinfo)
        return scopes[scope]

    # Rename the syms of a node and all its children.
    #
    # The memo mechanism is triggered ONLY by DesugaredStmt, see the inline comment:
    #   - if `memo_write` is set, we record  old_node -> new_node
    #   - if `memo_read` is set, we reuse memoized nodes as result
    def visit(
        value: Any,
        memo_write: Optional[Memo] = None,
        memo_read: Optional[Memo] = None,
    ) -> Any:
        if memo_read is not None and isinstance(value, ast.Node) and value in memo_read:
            # node was memoized, just return it
            return memo_read[value]
        elif isinstance(value, Symbol):
            return rename.get(value, value)
        elif isinstance(value, Scope):
            return clone_scope(value)
        elif isinstance(value, list):
            return [visit(x, memo_write, memo_read) for x in value]
        elif isinstance(value, (ast.FuncDef, ast.ClassDef)):
            return value
        elif isinstance(value, ast.OpaqueStmt):
            return ast.OpaqueStmt(visit(value.stmt, memo_write, memo_read))
        elif isinstance(value, ast.OpaqueExpr):
            # <ai>No memo is needed for DesugaredExpr: nobody relies on its surface
            # sharing nodes with its lowered expr.</ai>
            return ast.OpaqueExpr(visit(value.expr, memo_write, memo_read))
        elif isinstance(value, ast.DesugaredStmt):
            # value.surface might contain references to nodes presents in
            # value.lowered. We must ensure to keep the sharing:
            #   1. visit lowered and record the new nodes
            #   2. visit surface and replace the renamed nodes with the new ones
            #
            # See also test_force_inline_renames_DesgugaredStmt
            memo: Memo = {}
            lowered = visit(value.lowered, memo_write=memo)
            surface = visit(value.surface, memo_read=memo)
            new_stmt = value.replace(surface=surface, lowered=lowered)
            if memo_write is not None:
                memo_write[value] = new_stmt
            return new_stmt
        elif isinstance(value, ast.Node):
            if isinstance(value, ast.Block) and value.scope is not None:
                # Block.body comes before Block.scope: clone the scope first, else the
                # nested blocks would be attached to the original parent.
                clone_scope(value.scope)
            changes = {
                f.name: visit(getattr(value, f.name), memo_write, memo_read)
                for f in dataclasses.fields(value)
            }
            new = value.replace(**changes)
            # nodes which refer to the slot by name, in addition to the Symbol
            if isinstance(new, ast.AssignUnpack):
                new.targets = [
                    t.replace(value=slots.get(t.value, t.value)) for t in new.targets
                ]
            elif isinstance(new, ast.VarDef) and new._sym is not None:
                new.name = new.name.replace(value=new._sym.slot_name)
            elif isinstance(new, ast.AssignExprLocal):
                new.target = new.target.replace(value=new.sym.slot_name)
            elif isinstance(new, ast.For):
                new.target = new.target.replace(
                    value=slots.get(new.target.value, new.target.value)
                )

            # cache the result if memo is active
            if memo_write is not None:
                memo_write[value] = new
            return new
        else:
            return value

    return visit(node)  # type: ignore[no-any-return]
