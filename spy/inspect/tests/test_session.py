import textwrap

import py.path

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
        src = """
        def main() -> None:
            for i in range(3):
                print(i)
        """
        session = self.compile(tmpdir, src)
        out = session.render(resolve_pretty_rules(["none"]))
        # the `for` is lowered to many lines
        assert len(out.lines_of_src(3)) > 1
        assert out.lines_of_src(2) == [0]
        assert out.lines_of_src(99) == []

    def test_render_with_overrides(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            x = 1
            for i in range(3):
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
