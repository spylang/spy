import re
import textwrap

import py.path
import pytest

from spy.backend.spy import SPyBackend, resolve_pretty_rules
from spy.inspect.nodes import EOL, format_names
from spy.inspect.session import Rendered, Session
from spy.textbuilder import ANN_CLOSE, ANN_OPEN, ANN_SEP


class TestSession:
    def compile(self, tmpdir: py.path.local, src: str) -> Session:
        f = tmpdir.join("test.spy")
        f.write(textwrap.dedent(src))
        return Session.from_file(f)

    def test_render_maps_lines_to_source(self, tmpdir: py.path.local) -> None:
        src = """
        def add(a: i32, b: i32) -> i32:
            return a + b

        def main() -> None:
            x = add(1, 2)
            print(x)
        """
        session = self.compile(tmpdir, src)
        out = session.render()
        assert out.lines == [
            "def add(a: i32, b: i32) -> i32:",
            "    return a$0 + b$0",
            "",
            "def main() -> None:",
            "    x$0: i32 = `test::add`(1, 2)",
            "    print(x$0)",
        ]
        # source line numbers are 1-based; the first line of `src` is empty
        assert out.src_lines == [2, 3, None, 5, 6, 7]

    def test_lines_of_src(self, tmpdir: py.path.local) -> None:
        # `Dummy.repeat` is much faster to compile than `range`
        src = """\
        from _testing_helpers import Dummy
        def main(d: Dummy) -> None:
            for i in d.repeat(3):
                print(i)
        """
        session = self.compile(tmpdir, src)
        out = session.render(resolve_pretty_rules(["none"]))
        # the `for` is lowered to many lines
        assert len(out.lines_of_src(3)) > 1
        assert out.lines_of_src(2) == [0]
        assert out.lines_of_src(99) == []

    def test_render_with_overrides(self, tmpdir: py.path.local) -> None:
        src = """\
        from _testing_helpers import Dummy
        def main(d: Dummy) -> None:
            x = 1
            for i in d.repeat(3):
                x += i
            print(x)
        """
        session = self.compile(tmpdir, src)
        glob = resolve_pretty_rules()
        base = session.render(glob).lines
        # lower only the `for` (line 4): the other lines are not touched
        override = {4: resolve_pretty_rules(["none"])}
        out = session.render(glob, override)
        assert out.lines != base
        assert len(out.lines_of_src(4)) > 1
        before = [l for l, n in zip(base, session.render(glob).src_lines) if n != 4]
        after = [l for l, n in zip(out.lines, out.src_lines) if n != 4]
        assert after == before
        # the body of the `for` (line 5) uses the global rules
        assert [l for l, n in zip(out.lines, out.src_lines) if n == 5] == [
            l for l, n in zip(base, session.render(glob).src_lines) if n == 5
        ]

    def test_override_of_the_def_line(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            print(1)
        """
        session = self.compile(tmpdir, src)
        glob = resolve_pretty_rules()
        out = session.render(glob, {2: resolve_pretty_rules(["none"])})
        assert out.lines[0] == "def `test::main`() -> `types::NoneType`:"
        assert out.lines[1] == session.render(glob).lines[1]

    def test_compile_error(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            x: i32 = "hello"
            print(x)
        """
        session = self.compile(tmpdir, src)
        assert session.failure is not None
        assert session.failure.kind == "compile error"
        assert session.failure.src_line == 3
        out = session.render()
        assert any("TypeError: mismatched types" in l for l in out.lines)
        assert "expected `i32`, got `str`" in "\n".join(out.lines)
        assert "\x1b" not in "\n".join(out.lines)  # no colors
        # the pretty rules make no difference
        assert session.render(resolve_pretty_rules(["none"])) == out

    def test_parse_error(self, tmpdir: py.path.local) -> None:
        session = self.compile(tmpdir, "def main() -> None:\n    x = (\n")
        assert session.failure is not None
        assert session.failure.kind == "compile error"
        assert session.failure.src_line == 2
        assert session.source_lines[1] == "    x = ("

    def test_internal_error(
        self, tmpdir: py.path.local, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(self: object, *args: object, **kwargs: object) -> None:
            raise RuntimeError("bug in the compiler")

        monkeypatch.setattr("spy.vm.vm.SPyVM.redshift", boom)
        session = self.compile(tmpdir, "def main() -> None:\n    pass\n")
        assert session.failure is not None
        assert session.failure.kind == "internal error"
        assert session.failure.src_line is None
        text = "\n".join(session.render().lines)
        assert "Traceback (most recent call last)" in text
        assert "RuntimeError: bug in the compiler" in text

    def test_compile_error_locations(self, tmpdir: py.path.local) -> None:
        src = """
        def add(a: i32, b: i32) -> i32:
            return a + b

        def main() -> None:
            print(add(1, "x"))
        """
        session = self.compile(tmpdir, src)
        out = session.render()
        assert session.failure is not None
        assert session.failure.src_line == 6  # the primary annotation
        by_text = {}
        for line, n in zip(out.lines, out.src_lines):
            by_text[line.strip()] = n
        # the frame of the traceback
        assert by_text['|     print(add(1, "x"))'] == 6
        # the note "function defined here" points to the `def`
        i = next(i for i, l in enumerate(out.lines) if "function defined here" in l)
        assert out.src_lines[i - 2 : i + 1] == [2, 2, 2]  # header, source, underline
        assert out.lines[i - 2].endswith("test.spy:2")
        assert out.src_lines[i + 1] is None  # the blank line between annotations
        # the lines which do not point to a location are not linked
        assert (
            out.src_lines[out.lines.index("Traceback (most recent call last):")] is None
        )
        i = next(i for i, l in enumerate(out.lines) if l.startswith("TypeError"))
        assert out.src_lines[i] is None
        # the same source line is linked to many parts of the error
        assert len(out.lines_of_src(6)) > 3
        assert len(out.lines_of_src(2)) == 3

    def test_compile_error_colors(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            x: i32 = "hello"
        """
        session = self.compile(tmpdir, src)
        out = session.render()
        assert out.ansi is not None
        assert len(out.ansi) == len(out.lines)
        assert any("\x1b[" in l for l in out.ansi)
        # same text, without the colors
        assert [re.sub(r"\x1b\[[0-9;]*m", "", l) for l in out.ansi] == out.lines
        assert session.render(resolve_pretty_rules(["none"])).lines == out.lines
        ok = self.compile(tmpdir, "def main() -> None:\n    pass\n")
        assert ok.render().ansi is None

    def shown(self, out: Rendered) -> list[tuple[str, str]]:
        assert out.tree is not None
        result = []
        for node in out.tree.nodes:
            line, start, end = node.span
            end = len(out.lines[line]) if end == EOL else end
            result.append((format_names(node.names), out.lines[line][start:end]))
        return result

    def test_output_nodes(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            x = 0
            x += 1 + 2
            print(x)
        """
        session = self.compile(tmpdir, src)
        out = session.render()
        assert out.lines == [
            "def main() -> None:",
            "    x$0: i32 = 0",
            "    x$0 += 3",
            "    print(x$0)",
        ]
        assert self.shown(out) == [
            ("FuncDef(...)", "def main() -> None:"),
            ("AssignLocal(...)", "x$0: i32 = 0"),
            ("Const(...)", "0"),
            ("AugAssign(...)", "x$0 += 3"),
            ("Const(...)", "3"),
            ("StmtExpr(Call(...))", "print(x$0)"),
            ("FQNConst(...)", "print"),
            ("NameLocalDirect(...)", "x$0"),
        ]
        assert out.tree is not None
        # `3` was folded from `1 + 2`: it keeps the location of the source
        const = out.tree.nodes[4]
        assert (const.loc.line_start, const.loc.col_start, const.loc.col_end) == (
            4,
            9,
            14,
        )
        assert out.tree.find_by_loc(const.loc) == [const]
        # the statement is found by the Loc of any of the nodes printed in its place
        stmt = out.tree.nodes[3]
        assert out.tree.find_by_loc(stmt.loc) == [stmt]
        assert len(stmt.alts) >= 1

    def test_output_nodes_follow_the_rules(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            x = 0
            x += 1
        """
        session = self.compile(tmpdir, src)
        lowered = session.render(resolve_pretty_rules(["none"]))
        assert (
            lowered.lines[2]
            == "    AssignLocal(x$0 := `operator::i32_add`(LocalDirect(x$0), 1))"
        )
        assert lowered.tree is not None
        stmt = [n for n in lowered.tree.nodes if n.span[0] == 2][0]
        assert stmt.names == ["AssignLocal"]
        assert stmt.span == (2, 4, len(lowered.lines[2]))
        # the nodes are computed again for each rendering
        pretty = session.render()
        assert pretty.tree is not None
        assert [n.names for n in pretty.tree.nodes if n.span[0] == 2][0] == [
            "AugAssign"
        ]

    def test_wrapped_lines(self, tmpdir: py.path.local) -> None:
        src = """
        def long_function_name(first_argument: i32, second_argument: i32, third_argument: i32) -> i32:
            first_result = first_argument + second_argument + third_argument + first_argument
            return first_result + second_argument + third_argument + first_argument + 1
        """
        session = self.compile(tmpdir, src)
        out = session.render(resolve_pretty_rules(["none"]))
        assert out.tree is not None
        # the def and the stmts are split in many lines, but all of them come from the
        # line of the stmt
        header = [i for i, n in enumerate(out.src_lines) if n == 2]
        assert header == [0, 1, 2, 3, 4]
        # a stmt is a node of its first line
        starts = {node.span[0]: node.names for node in out.tree.nodes if node.is_stmt}
        assert starts[0] == ["FuncDef"]
        assert starts[5] == ["AssignLocal"]
        assert starts[14] == ["Return"]

    def test_inlined_call_statements(self, tmpdir: py.path.local) -> None:
        src = """
        from __spy__ import force_inline

        @force_inline
        def sq(x: i32) -> i32:
            y = x * x
            return y

        def g(a: i32) -> i32:
            sq(a)
            return a
        """
        session = self.compile(tmpdir, src)
        out = session.render(resolve_pretty_rules(["none"]))
        assert out.tree is not None
        stmts = {
            line: node.names
            for node in out.tree.nodes
            if node.is_stmt
            for line in [node.span[0]]
        }
        # `sq(a)` is inlined: its own statement is the last line which it prints, the
        # lines before come from the body of `sq`
        stmt_line = out.lines.index("    LocalDirect(y$0)")
        assert stmts[stmt_line] == ["StmtExpr", "NameLocalDirect"]
        assert stmts[stmt_line - 1] == ["AssignLocal"]
        assert stmts[stmt_line - 2] == ["AssignLocal"]
        assert [l for l, names in stmts.items() if names[0] == "StmtExpr"] == [
            stmt_line
        ]

    def test_annotations_do_not_leak(self, tmpdir: py.path.local) -> None:
        src = """
        def add(a: i32, b: i32) -> i32:
            return a + b

        def main() -> None:
            x = add(1, 2)
            print(x)
            pass
        """
        session = self.compile(tmpdir, src)
        for names in ((), ("none",)):
            rules = resolve_pretty_rules(names)
            out = session.render(rules)
            text = "\n".join(out.lines)
            assert not any(c in text for c in (ANN_OPEN, ANN_SEP, ANN_CLOSE))
            # the output is the one of the normal backend
            assert session.vm is not None
            plain = SPyBackend(session.vm, pretty_rules=rules).dump_mod(session.modname)
            assert text == plain.rstrip("\n")

    def test_no_nodes_for_errors(self, tmpdir: py.path.local) -> None:
        session = self.compile(tmpdir, 'def main() -> None:\n    x: i32 = "a"\n')
        assert session.render().tree is None

    def test_colors(self, tmpdir: py.path.local) -> None:
        src = """
        @blue
        def get_T():
            return i32

        def main() -> None:
            T = get_T()
            x: T = 1
        """
        session = self.compile(tmpdir, src)
        assert session.colors is not None
        # the same information of `spy colorize`: line -> [(first:last column, color)]
        assert ("4:14", "blue") in session.colors[7]
        assert all(
            color in ("blue", "red")
            for spans in session.colors.values()
            for _, color in spans
        )
        assert 1 not in session.colors  # the blank line

    def test_no_colors_on_errors(self, tmpdir: py.path.local) -> None:
        session = self.compile(tmpdir, 'def main() -> None:\n    x: i32 = "a"\n')
        assert session.colors is None
