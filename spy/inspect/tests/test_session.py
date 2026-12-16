import re
import textwrap

import py.path
import pytest

from spy.backend.spy import resolve_pretty_rules
from spy.inspect.session import Session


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
