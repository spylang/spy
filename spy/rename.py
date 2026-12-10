import dataclasses
from typing import Any

from spy import ast
from spy.analyze.sym import FrameInfo, Scope, Symbol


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

    def visit(value: Any) -> Any:
        if isinstance(value, Symbol):
            return rename.get(value, value)
        elif isinstance(value, Scope):
            return clone_scope(value)
        elif isinstance(value, list):
            return [visit(x) for x in value]
        elif isinstance(value, (ast.FuncDef, ast.ClassDef)):
            return value
        elif isinstance(value, ast.Node):
            if isinstance(value, ast.Block) and value.scope is not None:
                # Block.body comes before Block.scope: clone the scope first, else the
                # nested blocks would be attached to the original parent.
                clone_scope(value.scope)
            changes = {
                f.name: visit(getattr(value, f.name)) for f in dataclasses.fields(value)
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
            return new
        else:
            return value

    return visit(node)  # type: ignore[no-any-return]
