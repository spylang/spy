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
