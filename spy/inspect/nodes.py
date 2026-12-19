"""
Navigation inside the AST of a SPy module.

The tree which we navigate is made of statements and expressions. Two nodes with exactly
the same span in the source (e.g. `StmtExpr` and the `Call` it contains) are shown as
one node: we keep the outer one, and its children are the children of the inner one.
"""

from dataclasses import dataclass, field
from typing import Iterator, Optional, Union

from spy import ast
from spy.location import Loc

Node = ast.Node
# (0-based line, start column, end column)
Span = tuple[int, int, int]
# the end column of a span which goes on until the end of the line
EOL = 10**6


LocKey = tuple[str, int, int, int, int]


def loc_key(loc: Loc) -> LocKey:
    """
    Two nodes "correspond" (e.g. one in the source and one in the redshifted code) if
    they have the same Loc.
    """
    return (loc.filename, loc.line_start, loc.line_end, loc.col_start, loc.col_end)


@dataclass(eq=False)
class OutNode:
    """
    A node as it is printed in the redshifted code.

    `loc` is where it comes from in the source, `span` where it is in the output.
    `alts` are the Locs of the other nodes which are printed exactly in the same
    place (we show them as one node).
    """

    kind: str
    loc: Loc
    span: Span
    is_stmt: bool
    alts: list[Loc] = field(default_factory=list)
    # the classes of this node and of the ones which are printed in the same place,
    # from the outermost to the innermost
    names: list[str] = field(default_factory=list)


AnyNode = Union[ast.Node, OutNode]


def is_noise(name: str) -> bool:
    """
    The classes which are an implementation detail of the compiler: the wrappers which
    remember the surface syntax of a lowered node, and the placeholder of a missing
    type annotation. They are never shown in the names of the nodes.
    """
    return name.startswith("Desugared") or name == "Auto"


def format_names(names: list[str]) -> str:
    """
    ["StmtExpr", "Call"] -> "StmtExpr(Call(...))"
    """
    text = "..."
    for name in reversed(names):
        text = f"{name}({text})"
    return text


def _is_visible(node: Node) -> bool:
    return isinstance(node, (ast.Stmt, ast.Expr))


def _same_span(a: Node, b: Node) -> bool:
    la, lb = a.loc, b.loc
    return (la.line_start, la.line_end, la.col_start, la.col_end) == (
        lb.line_start,
        lb.line_end,
        lb.col_start,
        lb.col_end,
    )


def _direct_visible_children(node: Node) -> Iterator[Node]:
    """
    The nearest descendants of `node` which are statements or expressions: the
    nodes in between (blocks, arguments, ...) are not shown.
    """
    for child in node.get_children():
        if _is_visible(child):
            yield child
        else:
            yield from _direct_visible_children(child)


def _visible_children(node: Node) -> list[Node]:
    result: list[Node] = []
    for child in _direct_visible_children(node):
        if _is_visible(node) and _same_span(child, node):
            result.extend(_visible_children(child))
        else:
            result.append(child)
    # the order of the fields is not always the order in the source (e.g. decorators)
    result.sort(key=lambda n: (n.loc.line_start, n.loc.col_start))
    return result


class NodeTree:
    """
    The statements and expressions of a module, with the operations to move between
    them.
    """

    def __init__(self, module: ast.Module) -> None:
        self.roots: list[Node] = _visible_children(module)
        self._parent: dict[Node, Optional[Node]] = {}
        self._children: dict[Node, list[Node]] = {}
        # all the statements, in document order: the body of a function, of an `if`
        # or of a loop comes right after the statement which owns it
        self.stmts: list[ast.Stmt] = []
        self._index: dict[Node, int] = {}
        # all the nodes (statements and expressions) in the order of `walk()`
        self.nodes: list[Node] = []
        self._node_index: dict[Node, int] = {}
        self._by_loc: dict[LocKey, Node] = {}
        self._build(None, self.roots)

    def _build(self, parent: Optional[Node], children: list[Node]) -> None:
        for node in children:
            self._parent[node] = parent
            self._node_index[node] = len(self.nodes)
            self.nodes.append(node)
            self._by_loc.setdefault(loc_key(node.loc), node)
            if isinstance(node, ast.Stmt):
                self._index[node] = len(self.stmts)
                self.stmts.append(node)
            kids = _visible_children(node)
            self._children[node] = kids
            self._build(node, kids)

    def find_by_loc(self, loc: Loc) -> Optional[Node]:
        return self._by_loc.get(loc_key(loc))

    def names(self, node: Node) -> list[str]:
        """
        The classes of `node` and of the nodes inside it which have the same span (we
        show them as one node), from the outermost to the innermost.
        """
        result = [type(node).__name__]
        cur = node
        while True:
            same = [c for c in _direct_visible_children(cur) if _same_span(c, cur)]
            if not same:
                break
            cur = same[0]
            result.append(type(cur).__name__)
        return [n for n in result if not is_noise(n)] or result[:1]

    def nodes_on_line(self, line: int) -> list[Node]:
        """
        The nodes which start on the given 1-based line, in `walk()` order.
        """
        return [n for n in self.nodes if n.loc.line_start == line]

    def node_after_line(self, line: int) -> Optional[Node]:
        return next((n for n in self.nodes if n.loc.line_start > line), None)

    def node_before_line(self, line: int) -> Optional[Node]:
        return next((n for n in reversed(self.nodes) if n.loc.line_start < line), None)

    def next_node(self, node: Node) -> Optional[Node]:
        i = self._node_index[node] + 1
        return self.nodes[i] if i < len(self.nodes) else None

    def prev_node(self, node: Node) -> Optional[Node]:
        i = self._node_index[node] - 1
        return self.nodes[i] if i >= 0 else None

    # statements

    def enclosing_stmt(self, node: Node) -> Optional[ast.Stmt]:
        cur: Optional[Node] = node
        while cur is not None and not isinstance(cur, ast.Stmt):
            cur = self._parent[cur]
        return cur

    def next_stmt(self, node: Node) -> Optional[ast.Stmt]:
        stmt = self.enclosing_stmt(node)
        if stmt is None:
            return None
        i = self._index[stmt] + 1
        return self.stmts[i] if i < len(self.stmts) else None

    def prev_stmt(self, node: Node) -> Optional[ast.Stmt]:
        stmt = self.enclosing_stmt(node)
        if stmt is None:
            return None
        i = self._index[stmt] - 1
        return self.stmts[i] if i >= 0 else None

    def stmt_on_line(self, line: int) -> Optional[ast.Stmt]:
        """
        The (outermost) statement which starts on the given 1-based line.
        """
        for stmt in self.stmts:
            if stmt.loc.line_start == line:
                return stmt
        return None

    def stmt_at_or_after(self, line: int) -> Optional[ast.Stmt]:
        for stmt in self.stmts:
            if stmt.loc.line_start >= line:
                return stmt
        return None

    def stmt_at_or_before(self, line: int) -> Optional[ast.Stmt]:
        result = None
        for stmt in self.stmts:
            if stmt.loc.line_start > line:
                break
            result = stmt
        return result

    # tree

    def parent(self, node: Node) -> Optional[Node]:
        return self._parent[node]

    def first_child(self, node: Node) -> Optional[Node]:
        kids = self._children[node]
        return kids[0] if kids else None

    def _siblings(self, node: Node) -> list[Node]:
        parent = self._parent[node]
        kids = self.roots if parent is None else self._children[parent]
        # statements are siblings of statements, and expressions of expressions
        kind = ast.Stmt if isinstance(node, ast.Stmt) else ast.Expr
        return [k for k in kids if isinstance(k, kind)]

    def next_sibling(self, node: Node) -> Optional[Node]:
        siblings = self._siblings(node)
        i = siblings.index(node) + 1
        return siblings[i] if i < len(siblings) else None

    def prev_sibling(self, node: Node) -> Optional[Node]:
        siblings = self._siblings(node)
        i = siblings.index(node) - 1
        return siblings[i] if i >= 0 else None

    # display

    def span(self, node: Node) -> Span:
        """
        Where to highlight `node`. A node which spans many lines (e.g. a function) is
        cut at the end of its first line, so that it is its header which is shown.
        """
        loc = node.loc
        end = loc.col_end if loc.line_start == loc.line_end else EOL
        return (loc.line_start - 1, loc.col_start, end)


class OutputTree:
    """
    The nodes of the redshifted code, as printed. It has the same interface of
    `NodeTree` for what is needed to move between the nodes.

    `nodes` are the nodes which we show, in the order of the text. `hidden` are the
    ones which are printed exactly as another node: we keep them to find the nodes
    which correspond to a node of the source (`find_by_loc` returns shown nodes).
    """

    def __init__(self, nodes: list[OutNode], hidden: dict[OutNode, OutNode]) -> None:
        # `hidden` maps each hidden node to the node which is shown in its place
        self.nodes = nodes
        self.hidden = hidden
        self._index = {n: i for i, n in enumerate(nodes)}
        self._by_loc: dict[LocKey, list[OutNode]] = {}
        for n in [*nodes, *hidden]:
            shown = hidden.get(n, n)
            found = self._by_loc.setdefault(loc_key(n.loc), [])
            if shown not in found:
                found.append(shown)

    def find_by_loc(self, loc: Loc) -> list[OutNode]:
        return self._by_loc.get(loc_key(loc), [])

    def nodes_on_line(self, line: int) -> list[OutNode]:
        return [n for n in self.nodes if n.span[0] + 1 == line]

    def node_after_line(self, line: int) -> Optional[OutNode]:
        return next((n for n in self.nodes if n.span[0] + 1 > line), None)

    def node_before_line(self, line: int) -> Optional[OutNode]:
        return next((n for n in reversed(self.nodes) if n.span[0] + 1 < line), None)

    def next_node(self, node: OutNode) -> Optional[OutNode]:
        i = self._index[node] + 1
        return self.nodes[i] if i < len(self.nodes) else None

    def prev_node(self, node: OutNode) -> Optional[OutNode]:
        i = self._index[node] - 1
        return self.nodes[i] if i >= 0 else None

    def span(self, node: OutNode) -> Span:
        return node.span

    def names(self, node: OutNode) -> list[str]:
        return node.names
