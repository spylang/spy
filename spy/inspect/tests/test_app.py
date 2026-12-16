import textwrap
from typing import Optional

import py.path
import pytest

from spy.backend.spy import resolve_pretty_rules
from spy.inspect.app import CodePane, InspectApp
from spy.inspect.session import Session

SRC = """
def add(a: i32, b: i32) -> i32:
    return a + b

def main() -> None:
    x = add(1, 2)
    print(x)
"""

LOOP = """
def main() -> None:
    for i in range(3):
        print(i)
"""


class TestApp:
    def make_app(
        self,
        tmpdir: py.path.local,
        src: str = SRC,
        rules: Optional[frozenset[str]] = None,
    ) -> InspectApp:
        f = tmpdir.join("test.spy")
        f.write(textwrap.dedent(src))
        return InspectApp(Session.from_file(f), rules)

    def panes(self, app: InspectApp) -> tuple[CodePane, CodePane]:
        return app.query_one("#source", CodePane), app.query_one("#redshift", CodePane)

    @pytest.mark.asyncio
    async def test_two_panes(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test():
            src, rs = self.panes(app)
            assert src.lines[1] == "def add(a: i32, b: i32) -> i32:"
            assert rs.lines[1] == "    return a$0 + b$0"

    @pytest.mark.asyncio
    async def test_up_down(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            assert app.focused is src
            assert src.active == 0
            await pilot.press("down", "down")
            assert src.active == 2
            await pilot.press("up")
            assert src.active == 1
            await pilot.press("j", "j", "k")
            assert src.active == 2
            await pilot.press("up", "up", "up", "up")
            assert src.active == 0  # clamped
            await pilot.press("end")
            assert src.active == len(src.lines) - 1
            await pilot.press("down")
            assert src.active == len(src.lines) - 1  # clamped
            await pilot.press("home")
            assert src.active == 0
            await pilot.press("pagedown")
            assert src.active > 1
            await pilot.press("pageup")
            assert src.active == 0

    @pytest.mark.asyncio
    async def test_tab_switches_focus(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            assert app.focused is src
            await pilot.press("tab")
            assert app.focused is rs
            await pilot.press("tab")
            assert app.focused is src

    @pytest.mark.asyncio
    async def test_source_drives_redshift(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            await pilot.press("down", "down")  # src line 3: `return a + b`
            assert src.active == 2
            assert rs.active == 1
            assert rs.linked == {1}
            await pilot.press("down")  # src line 4: blank
            assert src.active == 3
            assert rs.linked == set()
            assert not rs.show_active
            await pilot.press("up")
            assert rs.show_active

    @pytest.mark.asyncio
    async def test_redshift_drives_source(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            await pilot.press("tab")
            await pilot.press("down")
            assert rs.active == 1
            assert src.active == 2
            await pilot.press("down")  # blank line in the redshift output
            assert rs.active == 2
            assert not src.show_active
            await pilot.press("up")
            assert src.show_active

    @pytest.mark.asyncio
    async def test_one_to_many(self, tmpdir: py.path.local) -> None:
        rules = resolve_pretty_rules(["none"])
        app = self.make_app(tmpdir, LOOP, rules)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            await pilot.press("down", "down")  # the `for`
            assert src.active == 2
            assert len(rs.linked) > 1
            assert rs.active == min(rs.linked)
            # moving inside the linked lines keeps the source line
            await pilot.press("tab", "down")
            assert rs.active == min(rs.linked) + 1
            assert rs.active in rs.linked
            assert src.active == 2

    @pytest.mark.asyncio
    async def test_maximize(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            await pilot.press("m")
            assert src.display
            assert not rs.display
            await pilot.press("m")
            assert src.display and rs.display
            await pilot.press("tab", "m")
            assert not src.display
            assert rs.display
            assert app.focused is rs
            await pilot.press("m")
            assert src.display and rs.display

    @pytest.mark.asyncio
    async def test_horizontal_scroll(self, tmpdir: py.path.local) -> None:
        long = "x" * 200
        src = f"""
        def main() -> None:
            s = "{long}"
        """
        app = self.make_app(tmpdir, src)
        async with app.run_test() as pilot:
            pane, rs = self.panes(app)
            assert pane.scroll_offset.x == 0
            await pilot.press("ctrl+right")
            x = pane.scroll_offset.x
            assert x > 0
            assert rs.scroll_offset.x == 0  # only the focused pane
            await pilot.press("full_stop")
            assert pane.scroll_offset.x > x
            await pilot.press("ctrl+left", "comma")
            assert pane.scroll_offset.x == 0

    @pytest.mark.asyncio
    async def test_quit(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            await pilot.press("q")
            await pilot.pause()
            assert not app.is_running

    @pytest.mark.asyncio
    async def test_no_correspondence_at_start(self, tmpdir: py.path.local) -> None:
        src = """
        var N = 10

        def main() -> None:
            print(N)
        """
        app = self.make_app(tmpdir, src)
        async with app.run_test():
            pane, rs = self.panes(app)
            assert pane.active == 0
            assert not rs.show_active
            assert rs.linked == set()
            assert rs.render_line(0).text.strip() != ""
            for y in range(len(rs.lines)):
                bg = {seg.style.bgcolor for seg in rs.render_line(y) if seg.style}
                assert bg <= {None}
