import textwrap
from typing import Optional, cast

import py.path
import pytest
from rich.style import Style

from spy.backend.spy import resolve_pretty_rules
from spy.inspect.app import GUTTER, MARK, CodePane, InspectApp, PaneTitle, StatusBar
from spy.inspect.dialogs import HelpScreen, RuleChecklist, help_text
from spy.inspect.palette import DARK, LIGHT, Palette, contrast
from spy.inspect.rules import expand, level_name, n_levels, rules_of_level
from spy.inspect.session import Session

SRC = """
def add(a: i32, b: i32) -> i32:
    return a + b

def main() -> None:
    x = add(1, 2)
    print(x)
"""

ERR = """
def add(a: i32, b: i32) -> i32:
    return a + b

def main() -> None:
    print(add(1, "x"))
"""

AUG = """
def main() -> None:
    x = 0
    x += 1
    print(x)
"""

# `Dummy.repeat(n)` is a cheap iterable: using it instead of `range` avoids redshifting
# big parts of the stdlib, which takes more than one second for each compilation. The
# import is on line 1, so that the `for` is on line 3.
LOOP = """from _testing_helpers import Dummy
def main(d: Dummy) -> None:
    for i in d.repeat(3):
        print(i)
"""

ALL = resolve_pretty_rules()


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
                assert bg == {Style.parse(DARK.bg).color}

    def fg_of(self, pane: CodePane, y: int, text: str) -> object:
        col = GUTTER + pane.lines[y].index(text)
        pos = 0
        for seg in pane.render_line(y):
            if pos <= col < pos + len(seg.text):
                return seg.style.color if seg.style else None
            pos += len(seg.text)
        raise AssertionError(f"{text!r} not rendered")

    @pytest.mark.asyncio
    async def test_syntax_highlighting(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test():
            src, rs = self.panes(app)
            # `def` is a keyword, `add` is a plain name
            assert self.fg_of(src, 1, "def") is not None
            assert self.fg_of(src, 1, "add") == Style.parse(DARK.fg).color
            assert self.fg_of(rs, 1, "return") is not None
            assert self.fg_of(rs, 4, "`test::add`") is not None

    @pytest.mark.asyncio
    async def test_highlighting_keeps_active_line_background(
        self, tmpdir: py.path.local
    ) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            src, _ = self.panes(app)
            await pilot.press("down")
            segs = list(src.render_line(1))
            assert any(s.style and s.style.color for s in segs)
            assert all(s.style and s.style.bgcolor for s in segs)

    @pytest.mark.asyncio
    async def test_highlighting_with_horizontal_scroll(
        self, tmpdir: py.path.local
    ) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test(size=(40, 10)) as pilot:
            src, _ = self.panes(app)
            await pilot.press("down", "ctrl+right")
            line = "".join(s.text for s in src.render_line(1)).rstrip()
            # the gutter does not scroll
            assert line[:GUTTER] == " " * GUTTER
            assert line[GUTTER:] == src.lines[1][8:][: len(line) - GUTTER]

    def bg_of(self, pane: CodePane, y: int) -> set[object]:
        return {seg.style.bgcolor if seg.style else None for seg in pane.render_line(y)}

    @pytest.mark.asyncio
    async def test_theme_toggle(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test(size=(60, 20)) as pilot:
            src, rs = self.panes(app)
            assert app.palette is DARK
            assert src.palette is DARK and rs.palette is DARK
            assert self.fg_of(src, 1, "def") == Style.parse(DARK.keyword).color
            assert self.fg_of(src, 1, "add") == Style.parse(DARK.fg).color
            assert self.bg_of(src, 0) == {Style.parse(DARK.active_focused).color}
            assert self.bg_of(src, 1) == {Style.parse(DARK.bg).color}
            # the area below the last line has the theme background too
            assert self.bg_of(rs, 15) == {Style.parse(DARK.bg).color}

            await pilot.press("t")
            assert app.palette is LIGHT
            assert src.palette is LIGHT and rs.palette is LIGHT
            assert self.fg_of(src, 1, "def") == Style.parse(LIGHT.keyword).color
            assert self.bg_of(rs, 15) == {Style.parse(LIGHT.bg).color}

            await pilot.press("t")
            assert app.palette is DARK
            assert self.fg_of(src, 1, "def") == Style.parse(DARK.keyword).color

    @pytest.mark.asyncio
    async def test_titles(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            src = app.query_one("#source-title", PaneTitle)
            rs = app.query_one("#redshift-title", PaneTitle)
            assert src.text == "test.spy · source"
            assert rs.text == "test.spy · redshift"
            await pilot.press("m")
            assert src.display
            assert not rs.display
            # 1 column is taken by the border of the box
            assert app.query_one("#source-box").size.width == app.size.width - 1
            await pilot.press("t")
            # the source pane has the focus
            assert src.styles.background.hex == LIGHT.bg_title_focused.upper()
            await pilot.press("m", "tab")
            assert src.styles.background.hex == LIGHT.bg_title.upper()
            assert rs.styles.background.hex == LIGHT.bg_title_focused.upper()

    def text_of(self, pane: CodePane, y: int) -> str:
        return "".join(seg.text for seg in pane.render_line(y))

    @pytest.mark.asyncio
    async def test_global_expand_collapse(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            base = list(rs.lines)
            assert app.global_rules == ALL
            await pilot.press("shift+right")
            assert level_name(app.global_rules) == "P4"
            assert rs.lines != base
            assert app.overrides == {}
            await pilot.press("shift+left")
            assert app.global_rules == ALL
            assert rs.lines == base
            # the letters work as well
            await pilot.press("E", "E")
            assert level_name(app.global_rules) == "P3"
            await pilot.press("C")
            assert level_name(app.global_rules) == "P4"

    @pytest.mark.asyncio
    async def test_expand_collapse_line_from_source(
        self, tmpdir: py.path.local
    ) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            base = list(rs.lines)
            await pilot.press("down", "down")  # src line 3: the `for`
            assert src.active == 2
            await pilot.press("right")
            assert app.overrides == {3: expand(ALL)}
            assert app.global_rules == ALL
            assert len(rs.lines) > len(base)  # the `for` is lowered to a `while`
            assert len(rs.linked) > 1
            assert rs.active == min(rs.linked)
            assert src.active == 2
            # the other lines are not touched
            assert rs.lines[0] == base[0]
            assert rs.lines[-1] == base[-1]
            await pilot.press("left")
            assert app.overrides == {}  # equal to the global rules: not an override
            assert rs.lines == base
            await pilot.press("e", "e")
            assert level_name(app.overrides[3]) == "P3"
            await pilot.press("c")
            assert level_name(app.overrides[3]) == "P4"

    @pytest.mark.asyncio
    async def test_expand_line_from_redshift(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            await pilot.press("tab", "down")  # the `for`
            assert src.active == 2
            await pilot.press("right")
            assert app.overrides == {3: expand(ALL)}
            assert app.focused is rs
            assert src.active == 2
            # move inside the lowered lines: expanding again keeps the position
            await pilot.press("down", "down")
            pos = rs.active - min(rs.linked)
            assert pos == 2
            await pilot.press("right")
            assert level_name(app.overrides[3]) == "P3"
            assert rs.active - min(rs.linked) == pos

    @pytest.mark.asyncio
    async def test_line_without_redshifted_code(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            assert src.active == 0  # blank line
            await pilot.press("right")
            assert app.overrides == {}

    @pytest.mark.asyncio
    async def test_level_keys(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            await pilot.press("down", "down", "right")
            override = app.overrides[3]
            await pilot.press("2")
            assert level_name(app.global_rules) == "P2"
            await pilot.press("0")
            assert level_name(app.global_rules) == "P0"
            await pilot.press("5")
            assert app.global_rules == ALL
            assert app.overrides == {3: override}  # overrides are kept

    @pytest.mark.asyncio
    async def test_reset_overrides(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, SRC)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            await pilot.press("down", "down", "right")  # `return a + b`
            await pilot.press("down", "down", "down", "right")  # `x = add(1, 2)`
            assert sorted(app.overrides) == [3, 6]
            await pilot.press("r")
            assert sorted(app.overrides) == [3]
            await pilot.press("up", "r")
            assert sorted(app.overrides) == [3]  # no override here: nothing happens
            await pilot.press("down", "right")
            assert sorted(app.overrides) == [3, 6]
            await pilot.press("R")
            assert app.overrides == {}

    @pytest.mark.asyncio
    async def test_gutter(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            assert src.marks == set() and rs.marks == set()
            assert self.text_of(src, 2).startswith(" " * GUTTER)
            await pilot.press("down", "down", "right")
            assert src.marks == {2}
            assert rs.marks == set(rs.linked)
            assert self.text_of(src, 2).startswith(MARK)
            assert self.text_of(src, 1).startswith(" " * GUTTER)
            for i in rs.marks:
                assert self.text_of(rs, i).startswith(MARK)
            await pilot.press("r")
            assert src.marks == set() and rs.marks == set()

    @pytest.mark.asyncio
    async def test_status_bar(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            bar = app.query_one(StatusBar)
            assert "global: P5" in bar.text
            assert "line 1:" in bar.text
            await pilot.press("down", "down")
            assert "line 3: P5" in bar.text
            assert "override" not in bar.text
            await pilot.press("right")
            assert "global: P5" in bar.text
            assert "line 3: P4 (override)" in bar.text
            await pilot.press("tab", "down", "down", "down")
            assert "line 3: P4 (override)" in bar.text
            await pilot.press("2")
            assert "global: P2" in bar.text
            await pilot.press("5")
            assert "global: P5" in bar.text
            await pilot.press("p", "space", "enter")  # a custom set of rules
            assert "line 3: custom (override)" in bar.text

    @pytest.mark.asyncio
    async def test_line_checklist(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            await pilot.press("down", "down", "p")
            assert isinstance(app.screen, RuleChecklist)
            screen = cast(RuleChecklist, app.screen)
            assert set(screen.selected_rules()) == set(ALL)
            await pilot.press("space")  # toggle the first rule: `name`
            assert "name" not in screen.selected_rules()
            await pilot.press("enter")
            assert not isinstance(app.screen, RuleChecklist)
            assert app.overrides == {3: ALL - {"name"}}
            assert app.global_rules == ALL
            assert app.focused is src
            # selecting again the rule gives back the global rules: no override
            await pilot.press("p", "space", "enter")
            assert app.overrides == {}

    @pytest.mark.asyncio
    async def test_global_checklist(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            await pilot.press("down", "down", "right")
            override = app.overrides[3]
            await pilot.press("P")
            assert isinstance(app.screen, RuleChecklist)
            await pilot.press("space", "enter")
            assert app.global_rules == ALL - {"name"}
            assert app.overrides == {3: override}

    @pytest.mark.asyncio
    async def test_checklist_cancel(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            await pilot.press("down", "down", "p", "space", "escape")
            assert not isinstance(app.screen, RuleChecklist)
            assert app.overrides == {}
            await pilot.press("P", "space", "escape")
            assert app.global_rules == ALL

    @pytest.mark.asyncio
    async def test_checklist_on_line_without_code(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            await pilot.press("p")
            assert not isinstance(app.screen, RuleChecklist)

    @pytest.mark.asyncio
    async def test_help(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            await pilot.press("question_mark")
            assert isinstance(app.screen, HelpScreen)
            text = cast(HelpScreen, app.screen).text
            assert "Shift+Right" in text
            assert "P2" in text and "fqn" in text
            # the other keys do not act on the panes
            await pilot.press("E", "t", "m", "down")
            assert app.global_rules == ALL
            assert app.palette is DARK
            assert app.source_pane.active == 0
            assert app.source_pane.display and app.redshift_pane.display
            await pilot.press("escape")
            assert not isinstance(app.screen, HelpScreen)
            for key in ("question_mark", "q"):
                await pilot.press("question_mark", key)
                assert not isinstance(app.screen, HelpScreen)
                assert app.is_running

    @pytest.mark.asyncio
    async def test_dwim_local(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, AUG)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            await pilot.press("down", "down", "down")  # `x += 1`
            assert src.active == 3
            # the line looks the same at P2, P3 and P4: one step goes through them
            await pilot.press("right")
            assert level_name(app.overrides[4]) == "P4"  # `x += 1` -> `x = x + 1`
            await pilot.press("right")
            assert level_name(app.overrides[4]) == "P1"  # skips P3 and P2
            await pilot.press("right")
            assert level_name(app.overrides[4]) == "P0"
            before = dict(app.overrides)
            await pilot.press("right")
            assert app.overrides == before  # nothing left to expand
            await pilot.press("left")
            assert level_name(app.overrides[4]) == "P1"
            await pilot.press("left")
            assert level_name(app.overrides[4]) == "P2"  # `x$0 = x$0 + 1`
            await pilot.press("left")
            assert 4 not in app.overrides  # P5: back to the global rules

    @pytest.mark.asyncio
    async def test_dwim_global(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            x = 0
            x += 1
        """
        app = self.make_app(tmpdir, src)
        async with app.run_test() as pilot:
            await pilot.press("shift+right")
            assert level_name(app.global_rules) == "P4"
            await pilot.press("shift+right")
            assert level_name(app.global_rules) == "P1"  # P3, P2 look the same
            await pilot.press("shift+left")
            assert level_name(app.global_rules) == "P2"
            await pilot.press("shift+left")
            assert app.global_rules == ALL  # P3 and P4 look the same as P2

    @pytest.mark.asyncio
    async def test_dwim_nothing_to_do(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            pass
        """
        app = self.make_app(tmpdir, src)
        async with app.run_test() as pilot:
            await pilot.press("down", "down")  # `pass`: it looks the same at all levels
            await pilot.press("right")
            assert app.overrides == {}
            await pilot.press("left")
            assert app.overrides == {}

    @pytest.mark.asyncio
    async def test_checklist_level_keys(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            await pilot.press("down", "down", "p")
            assert isinstance(app.screen, RuleChecklist)
            screen = cast(RuleChecklist, app.screen)
            for n in range(n_levels()):
                await pilot.press(str(n))
                assert set(screen.selected_rules()) == rules_of_level(n)
            await pilot.press("2", "enter")
            assert app.overrides == {3: rules_of_level(2)}
            await pilot.press("P", "0", "enter")
            assert app.global_rules == frozenset()

    @pytest.mark.asyncio
    async def test_level_keys_follow_the_backend(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            for n in range(n_levels()):
                await pilot.press(str(n))
                assert app.global_rules == rules_of_level(n)
            assert level_name(app.global_rules) == f"P{n_levels() - 1}"
            assert f"0 .. {n_levels() - 1}" in help_text()

    @pytest.mark.asyncio
    async def test_compile_error(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            x: i32 = "hello"
            print(x)
        """
        app = self.make_app(tmpdir, src)
        async with app.run_test(size=(120, 30)) as pilot:
            srcpane, rs = self.panes(app)
            assert app.query_one("#redshift-title", PaneTitle).text == (
                "test.spy · compile error"
            )
            assert "TypeError: mismatched types" in "\n".join(rs.lines)
            # the source pane starts on the line of the error
            assert srcpane.active == 2
            assert rs.linked == set(rs.linked) and len(rs.linked) > 1
            assert "compile error" in app.query_one(StatusBar).text
            # the commands which change the rules do nothing
            before = list(rs.lines)
            await pilot.press("right", "shift+left", "3", "R", "r")
            assert app.overrides == {}
            assert rs.lines == before
            await pilot.press("p")
            assert not isinstance(app.screen, RuleChecklist)
            await pilot.press("P")
            assert not isinstance(app.screen, RuleChecklist)
            # the rest works
            await pilot.press("tab", "down", "t", "m")
            assert app.palette is LIGHT
            await pilot.press("q")
            await pilot.pause()
            assert not app.is_running

    @pytest.mark.asyncio
    async def test_internal_error(
        self, tmpdir: py.path.local, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(self: object, *args: object, **kwargs: object) -> None:
            raise RuntimeError("bug in the compiler")

        monkeypatch.setattr("spy.vm.vm.SPyVM.redshift", boom)
        app = self.make_app(tmpdir, SRC)
        async with app.run_test():
            assert app.query_one("#redshift-title", PaneTitle).text == (
                "test.spy · internal error"
            )
            assert "internal error" in app.query_one(StatusBar).text
            assert "RuntimeError: bug in the compiler" in "\n".join(
                app.redshift_pane.lines
            )
            assert app.source_pane.active == 0

    @pytest.mark.asyncio
    async def test_error_colors(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, ERR)
        async with app.run_test(size=(120, 40)) as pilot:
            src, rs = self.panes(app)
            lines = rs.lines
            i_static = lines.index("Static error during redshift:")
            i_type = next(i for i, l in enumerate(lines) if l.startswith("TypeError"))
            i_frame = next(i for i, l in enumerate(lines) if "[redshift]" in l)
            i_note = next(
                i for i, l in enumerate(lines) if "function defined here" in l
            )
            i_plain = lines.index("Traceback (most recent call last):")

            def check(p: Palette) -> None:
                assert self.fg_of(rs, i_static, "Static") == Style.parse(p.error).color
                assert self.fg_of(rs, i_type, "TypeError") == Style.parse(p.error).color
                assert self.fg_of(rs, i_type, "mismatched") == Style.parse(p.fg).color
                assert (
                    self.fg_of(rs, i_frame, "[redshift]") == Style.parse(p.frame).color
                )
                assert self.fg_of(rs, i_note, "function") == Style.parse(p.note).color
                assert self.fg_of(rs, i_plain, "Traceback") == Style.parse(p.fg).color

            check(DARK)
            await pilot.press("t")
            check(LIGHT)

    @pytest.mark.asyncio
    async def test_error_locations_are_linked(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, ERR)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            lines = rs.lines
            # the source pane starts on the line of the error
            assert src.active == 5
            assert rs.linked == set(app.rendered.lines_of_src(6))
            assert rs.active == min(rs.linked)
            # a note which points somewhere else
            i_note = next(
                i for i, l in enumerate(lines) if "function defined here" in l
            )
            await pilot.press("up", "up", "up", "up")  # the `def add`
            assert src.active == 1
            assert len(rs.linked) == 3 and i_note in rs.linked
            assert rs.active == min(rs.linked)
            assert src.show_active and rs.show_active
            # moving in the error pane moves the source pane
            await pilot.press("tab")
            while rs.active != i_note - 2:
                await pilot.press("up")
            await pilot.press("down", "down", "down")  # the blank line after the note
            assert not src.show_active
            assert rs.linked == set()
            await pilot.press("up")
            assert src.active == 1
            assert src.show_active
            i_type = next(i for i, l in enumerate(lines) if l.startswith("TypeError"))
            await pilot.press("home")
            while rs.active != i_type:
                await pilot.press("down")
            assert not src.show_active  # the message does not point to a location
            await pilot.press("down")  # the first annotation
            assert src.active == 5
            assert src.show_active

    @pytest.mark.asyncio
    async def test_multiline_string_highlighting(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            s = \"\"\"first # not a comment
            def in the middle 42
            last\"\"\"  # a comment
            print(s)
        """
        app = self.make_app(tmpdir, src)
        async with app.run_test() as pilot:
            pane, rs = self.panes(app)
            string = Style.parse(DARK.string).color
            assert self.fg_of(pane, 2, "first") == string
            assert self.fg_of(pane, 2, "# not") == string
            assert self.fg_of(pane, 3, "def") == string
            assert self.fg_of(pane, 3, "42") == string
            assert self.fg_of(pane, 4, "last") == string
            assert self.fg_of(pane, 4, "# a comment") == Style.parse(DARK.comment).color
            assert self.fg_of(pane, 5, "print") == Style.parse(DARK.fg).color
            # it survives the theme toggle
            await pilot.press("t")
            assert self.fg_of(pane, 3, "def") == Style.parse(LIGHT.string).color

    def test_line_highlights_are_visible(self) -> None:
        for p in (DARK, LIGHT):
            focused = contrast(p.active_focused, p.bg)
            unfocused = contrast(p.active_unfocused, p.bg)
            linked = contrast(p.linked, p.bg)
            # the active line of the other pane must be easy to see
            assert unfocused >= 1.5, p.name
            assert linked >= 1.2, p.name
            # the focused one is stronger, and the linked lines are the weakest
            assert focused >= unfocused * 1.2 > unfocused > linked > 1, p.name
