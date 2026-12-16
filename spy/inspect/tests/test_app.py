import textwrap

import py.path
import pytest

from spy.inspect.app import CodePane, InspectApp
from spy.inspect.session import Session

SRC = """
def add(a: i32, b: i32) -> i32:
    return a + b

def main() -> None:
    x = add(1, 2)
    print(x)
"""


class TestApp:
    def make_app(self, tmpdir: py.path.local) -> InspectApp:
        f = tmpdir.join("test.spy")
        f.write(textwrap.dedent(SRC))
        return InspectApp(Session.from_file(f))

    @pytest.mark.asyncio
    async def test_two_panes(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test():
            src = app.query_one("#source", CodePane)
            rs = app.query_one("#redshift", CodePane)
            assert src.lines[1] == "def add(a: i32, b: i32) -> i32:"
            assert rs.lines[1] == "    return a$0 + b$0"
