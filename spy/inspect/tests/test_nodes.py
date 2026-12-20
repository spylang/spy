import textwrap
from typing import Optional

from spy import ast
from spy.inspect.nodes import EOL, NodeTree, OutNode, OutputTree, format_names, is_noise
from spy.location import Loc
from spy.parser import Parser

FLOW = """
var N = 10

def f(a: i32) -> i32:
    if a > 0:
        x = 1
        y = 2
    else:
        x = 3
    while x > 0:
        x -= 1
    return x

def main() -> None:
    f(1 + 2)
"""


def make_tree(src: str) -> tuple[NodeTree, list[str]]:
    src = textwrap.dedent(src)
    mod = Parser(src, "test.spy").parse()
    return NodeTree(mod), src.split("\n")


def text(node: Optional[ast.Node], lines: list[str]) -> str:
    assert node is not None
    l = node.loc
    line = lines[l.line_start - 1]
    return line[l.col_start : l.col_end if l.line_start == l.line_end else None]


class TestNodeTree:
    def test_statements_are_in_document_order(self) -> None:
        tree, lines = make_tree(FLOW)
        assert [text(s, lines) for s in tree.stmts] == [
            "var N = 10",
            "def f(a: i32) -> i32:",
            "if a > 0:",
            "x = 1",
            "y = 2",
            "x = 3",  # the first statement of the `else` follows the `then`
            "while x > 0:",
            "x -= 1",
            "return x",
            "def main() -> None:",
            "f(1 + 2)",
        ]

    def test_next_prev_stmt(self) -> None:
        tree, lines = make_tree(FLOW)
        by_text = {text(s, lines): s for s in tree.stmts}
        y, x3 = by_text["y = 2"], by_text["x = 3"]
        assert tree.next_stmt(y) is x3
        assert tree.prev_stmt(x3) is y
        # `def` and `if` are entered, not skipped
        assert tree.next_stmt(by_text["var N = 10"]) is by_text["def f(a: i32) -> i32:"]
        assert tree.next_stmt(by_text["def f(a: i32) -> i32:"]) is by_text["if a > 0:"]
        assert tree.next_stmt(by_text["if a > 0:"]) is by_text["x = 1"]
        # and left in the same way
        assert tree.next_stmt(by_text["return x"]) is by_text["def main() -> None:"]
        assert tree.prev_stmt(by_text["def main() -> None:"]) is by_text["return x"]
        # the ends
        assert tree.prev_stmt(tree.stmts[0]) is None
        assert tree.next_stmt(tree.stmts[-1]) is None

    def test_stmt_of_an_expression(self) -> None:
        tree, lines = make_tree(FLOW)
        call = tree.stmts[-1]
        child = tree.first_child(call)
        assert child is not None
        assert tree.enclosing_stmt(child) is call
        assert tree.enclosing_stmt(call) is call
        assert tree.next_stmt(child) is None
        assert tree.prev_stmt(child) is tree.stmts[-2]

    def test_parent_and_children(self) -> None:
        tree, lines = make_tree(FLOW)
        by_text = {text(s, lines): s for s in tree.stmts}
        x1 = by_text["x = 1"]
        assert tree.parent(x1) is by_text["if a > 0:"]
        assert tree.parent(by_text["if a > 0:"]) is by_text["def f(a: i32) -> i32:"]
        assert tree.parent(by_text["var N = 10"]) is None
        # the first child of a statement is its first expression
        assert text(tree.first_child(x1), lines) == "x"
        assert text(tree.first_child(by_text["if a > 0:"]), lines) == "a > 0"
        # a statement without expressions has no children
        tree2, _ = make_tree("def main() -> None:\n    pass\n")
        assert tree2.first_child(tree2.stmts[1]) is None

    def test_sibling_expressions(self) -> None:
        tree, lines = make_tree(FLOW)
        call = tree.stmts[-1]
        # `f(1 + 2)` and its inner `Call` have the same span: one node
        func = tree.first_child(call)
        assert func is not None and text(func, lines) == "f"
        arg = tree.next_sibling(func)
        assert arg is not None and text(arg, lines) == "1 + 2"
        assert tree.prev_sibling(arg) is func
        assert tree.next_sibling(arg) is None
        assert tree.prev_sibling(func) is None
        assert tree.parent(arg) is call
        lhs = tree.first_child(arg)
        assert lhs is not None
        rhs = tree.next_sibling(lhs)
        assert (text(lhs, lines), text(rhs, lines)) == ("1", "2")
        assert tree.parent(lhs) is arg

    def test_sibling_statements(self) -> None:
        tree, lines = make_tree(FLOW)
        by_text = {text(s, lines): s for s in tree.stmts}
        # siblings are in the same block, the nested ones are skipped
        assert tree.next_sibling(by_text["x = 1"]) is by_text["y = 2"]
        assert tree.next_sibling(by_text["if a > 0:"]) is by_text["while x > 0:"]
        assert tree.prev_sibling(by_text["return x"]) is by_text["while x > 0:"]
        assert tree.prev_sibling(by_text["while x > 0:"]) is by_text["if a > 0:"]
        assert tree.prev_sibling(by_text["var N = 10"]) is None
        assert (
            tree.next_sibling(by_text["var N = 10"]) is by_text["def f(a: i32) -> i32:"]
        )

    def test_span(self) -> None:
        tree, lines = make_tree(FLOW)
        by_text = {text(s, lines): s for s in tree.stmts}
        # lines are 0-based, and a statement which spans many lines is cut at the end
        # of its first line
        line = lines.index("def f(a: i32) -> i32:")
        assert tree.span(by_text["def f(a: i32) -> i32:"]) == (line, 0, EOL)
        line = lines.index("        x = 1")
        assert tree.span(by_text["x = 1"]) == (line, 8, 13)

    def test_stmt_on_line(self) -> None:
        tree, lines = make_tree(FLOW)
        line = lines.index("    if a > 0:") + 1
        assert text(tree.stmt_on_line(line), lines) == "if a > 0:"
        assert tree.stmt_on_line(lines.index("") + 1) is None  # a blank line
        assert tree.stmt_on_line(lines.index("    else:") + 1) is None
        # the nearest statements
        assert (
            text(tree.stmt_at_or_after(lines.index("    else:") + 1), lines) == "x = 3"
        )
        assert (
            text(tree.stmt_at_or_before(lines.index("    else:") + 1), lines) == "y = 2"
        )
        assert tree.stmt_at_or_after(999) is None
        assert tree.stmt_at_or_before(0) is None

    def test_nodes_are_in_walk_order(self) -> None:
        tree, lines = make_tree(FLOW)
        texts = [text(n, lines) for n in tree.nodes]
        i = texts.index("x = 1")
        assert texts[i : i + 4] == ["x = 1", "x", "1", "y = 2"]
        i = texts.index("f(1 + 2)")
        assert texts[i:] == ["f(1 + 2)", "f", "1 + 2", "1", "2"]
        assert tree.prev_node(tree.nodes[0]) is None
        assert tree.next_node(tree.nodes[-1]) is None
        assert tree.next_node(tree.nodes[0]) is tree.nodes[1]
        assert tree.prev_node(tree.nodes[1]) is tree.nodes[0]

    def test_nodes_on_line(self) -> None:
        tree, lines = make_tree(FLOW)
        line = lines.index("        x = 1") + 1
        assert [text(n, lines) for n in tree.nodes_on_line(line)] == ["x = 1", "x", "1"]
        assert tree.nodes_on_line(1) == []  # a blank line
        assert text(tree.node_after_line(1), lines) == "var N = 10"
        # the last node of the `if` header
        assert text(tree.node_before_line(line), lines) == "0"
        assert tree.node_before_line(1) is None
        assert tree.node_after_line(999) is None

    def test_names(self) -> None:
        tree, lines = make_tree(FLOW)
        by_text = {text(n, lines): n for n in tree.nodes}
        # a statement and its only expression are one node
        assert tree.names(by_text["f(1 + 2)"]) == ["StmtExpr", "Call"]
        assert format_names(tree.names(by_text["f(1 + 2)"])) == "StmtExpr(Call(...))"
        assert tree.names(by_text["x = 1"]) == ["Assign"]
        # `Auto` is the placeholder of the missing type
        assert tree.names(by_text["var N = 10"]) == ["VarDef"]

    def test_find_by_loc(self) -> None:
        tree, lines = make_tree(FLOW)
        by_text = {text(n, lines): n for n in tree.nodes}
        node = by_text["1 + 2"]
        assert tree.find_by_loc(node.loc) is node
        other = Loc("test.spy", 99, 99, 0, 1)
        assert tree.find_by_loc(other) is None


class TestOutputTree:
    def make(self) -> tuple[OutputTree, list[OutNode]]:
        loc = Loc("test.spy", 1, 1, 0, 1)
        loc2 = Loc("test.spy", 2, 2, 0, 1)
        a = OutNode("A", loc, (0, 0, 10), True, names=["A"])
        b = OutNode("B", loc, (0, 4, 6), False, names=["B"])
        c = OutNode("C", loc2, (2, 0, 5), True, names=["C", "D"])
        hidden = OutNode("Resugared", loc2, (2, 0, 5), False)
        return OutputTree([a, b, c], {hidden: c}), [a, b, c, hidden]

    def test_walk(self) -> None:
        tree, (a, b, c, _) = self.make()
        assert tree.next_node(a) is b and tree.next_node(b) is c
        assert tree.prev_node(c) is b and tree.prev_node(a) is None
        assert tree.next_node(c) is None
        assert tree.span(b) == (0, 4, 6)
        assert tree.names(c) == ["C", "D"]

    def test_lines(self) -> None:
        tree, (a, b, c, _) = self.make()
        assert tree.nodes_on_line(1) == [a, b]  # 1-based
        assert tree.nodes_on_line(2) == []
        assert tree.node_after_line(1) is c
        assert tree.node_before_line(3) is b
        assert tree.node_before_line(1) is None
        assert tree.node_after_line(3) is None

    def test_find_by_loc_returns_the_shown_nodes(self) -> None:
        tree, (a, b, c, hidden) = self.make()
        assert tree.find_by_loc(a.loc) == [a, b]
        # a hidden node is found as the node which is shown in its place
        assert tree.find_by_loc(c.loc) == [c]
        assert tree.find_by_loc(Loc("test.spy", 9, 9, 0, 1)) == []


def test_format_names() -> None:
    assert format_names(["Call"]) == "Call(...)"
    assert format_names(["StmtExpr", "Call"]) == "StmtExpr(Call(...))"
    assert format_names(["A", "B", "C"]) == "A(B(C(...)))"


def test_is_noise() -> None:
    assert is_noise("ResugaredExpr") and is_noise("ResugaredStmt") and is_noise("Auto")
    assert not is_noise("Call") and not is_noise("Assign")
