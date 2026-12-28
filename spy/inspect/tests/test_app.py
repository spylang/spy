import sys
import textwrap
from typing import Optional, cast

import py.path
import pytest
from rich.style import Style
from textual import events
from textual.pilot import Pilot

from spy import ast
from spy.backend.spy import resolve_pretty_rules
from spy.inspect.app import GUTTER, MARK, CodePane, InspectApp, PaneTitle, StatusBar
from spy.inspect.colors import COLORIZE_BG, COLORIZE_FG
from spy.inspect.dialogs import HelpScreen, RuleChecklist, help_text
from spy.inspect.keybar import KEYS, KeyBar, KeyPress, key_bar_items, key_label
from spy.inspect.nodes import OutNode
from spy.inspect.palette import DARK, LIGHT, Palette, contrast
from spy.inspect.rules import expand, level_name, n_levels, rules_of_level
from spy.inspect.session import Session

if sys.platform == "emscripten":
    # pytest-asyncio cannot start its own event loop inside the pyodide one
    pytest.skip("Doesn't work on Emscripten", allow_module_level=True)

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

# `Dummy.repeat(n)` is a cheap iterable: using it instead of `range` avoids redshifting
# big parts of the stdlib, which takes more than one second for each compilation. The
# import is on line 1, so that the `for` is on line 3.
LOOP = """from _testing_helpers import Dummy
def main(d: Dummy) -> None:
    for i in d.repeat(3):
        print(i)
"""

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

COLORED = """
@blue
def get_T():
    return i32

def main() -> None:
    T = get_T()
    x: T = 1
"""

ALL = resolve_pretty_rules()


# how many times `press` waits for the pending messages after each key
BARRIERS = 4


async def press(pilot: Pilot[None], *keys: str) -> None:
    """
    Like `pilot.press`, but fast. `pilot.press` waits for the process to be idle after
    each key, which takes about 0.07 seconds per key. Here we wait for the widgets to
    process their pending messages, which takes a few milliseconds. A key can cause a
    message for the app, which in turn can cause a message for a widget (or open a
    dialog): we wait a few times to follow these chains. We must wait after each key,
    because the next key must go to the dialog which the previous one opened.
    """
    app = pilot.app
    assert app._driver is not None
    for key in keys:
        char = key if len(key) == 1 else None
        event = events.Key(key, char)
        event.set_sender(app)
        app._driver.send_message(event)
        for _ in range(BARRIERS):
            await pilot._wait_for_screen()


class TestApp:
    def make_app(
        self,
        tmpdir: py.path.local,
        src: str = SRC,
        rules: Optional[frozenset[str]] = None,
        node_mode: bool = True,
    ) -> InspectApp:
        f = tmpdir.join("test.spy")
        f.write(textwrap.dedent(src))
        return InspectApp(Session.from_file(f), rules, node_mode=node_mode)

    def panes(self, app: InspectApp) -> tuple[CodePane, CodePane]:
        return app.query_one("#source", CodePane), app.query_one("#redshift", CodePane)

    async def reset(self, app: InspectApp, pilot: Pilot[None]) -> None:
        """
        Go back to the state at the start, so that many scenarios can share an app:
        global rules `-P5`, no overrides, both active lines on the first line, and the
        source pane has the focus.
        """
        src, rs = self.panes(app)
        await press(pilot, "5", "R")
        if app.focused is not rs:
            await press(pilot, "f6")
        await press(pilot, "home", "f6", "home")
        assert app.focused is src
        assert src.active == 0 and rs.active == 0

    def fg_of(self, pane: CodePane, y: int, text: str) -> object:
        col = GUTTER + pane.lines[y].index(text)
        pos = 0
        for seg in pane.render_line(y):
            if pos <= col < pos + len(seg.text):
                return seg.style.color if seg.style else None
            pos += len(seg.text)
        raise AssertionError(f"{text!r} not rendered")

    def bg_of(self, pane: CodePane, y: int) -> set[object]:
        return {seg.style.bgcolor if seg.style else None for seg in pane.render_line(y)}

    def text_of(self, pane: CodePane, y: int) -> str:
        return "".join(seg.text for seg in pane.render_line(y))

    @pytest.mark.asyncio
    async def test_panes_and_theme(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test(size=(60, 20)) as pilot:
            src, rs = self.panes(app)
            assert src.lines[1] == "def add(a: i32, b: i32) -> i32:"
            assert rs.lines[1] == "    return a$0 + b$0"
            assert app.palette is DARK
            assert src.palette is DARK and rs.palette is DARK
            # `def` is a keyword, `add` is a plain name
            assert self.fg_of(src, 1, "def") == Style.parse(DARK.keyword).color
            assert self.fg_of(src, 1, "add") == Style.parse(DARK.fg).color
            assert self.fg_of(rs, 1, "return") == Style.parse(DARK.keyword).color
            assert self.fg_of(rs, 4, "`test::add`") is not None
            assert self.bg_of(src, 0) == {Style.parse(DARK.active_focused).color}
            assert self.bg_of(src, 1) == {Style.parse(DARK.bg).color}
            # the area below the last line has the theme background too
            assert self.bg_of(rs, 15) == {Style.parse(DARK.bg).color}

            await press(pilot, "t")
            assert app.palette is LIGHT
            assert src.palette is LIGHT and rs.palette is LIGHT
            assert self.fg_of(src, 1, "def") == Style.parse(LIGHT.keyword).color
            assert self.bg_of(rs, 15) == {Style.parse(LIGHT.bg).color}

            await press(pilot, "t")
            assert app.palette is DARK
            assert self.fg_of(src, 1, "def") == Style.parse(DARK.keyword).color

            # the syntax colors and the background of the active line work together
            await press(pilot, "down")
            segs = list(src.render_line(1))
            assert any(s.style and s.style.color for s in segs)
            assert all(s.style and s.style.bgcolor for s in segs)

    @pytest.mark.asyncio
    async def test_titles_and_maximize(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            src_title = app.query_one("#source-title", PaneTitle)
            rs_title = app.query_one("#redshift-title", PaneTitle)
            assert src_title.text == "test.spy · source"
            assert rs_title.text == "test.spy · redshift"

            await press(pilot, "m")
            assert src.display and src_title.display
            assert not rs.display and not rs_title.display
            await pilot.pause()  # the layout is done when the screen is refreshed
            # 1 column is taken by the border of the box
            assert app.query_one("#source-box").size.width == app.size.width - 1
            await press(pilot, "t")
            # the source pane has the focus
            assert src_title.styles.background.hex == LIGHT.bg_title_focused.upper()
            await press(pilot, "m", "f6")
            assert src_title.styles.background.hex == LIGHT.bg_title.upper()
            assert rs_title.styles.background.hex == LIGHT.bg_title_focused.upper()

            # maximize the other pane, and restore
            await press(pilot, "m")
            assert rs.display and not src.display
            assert app.focused is rs
            await press(pilot, "m")
            assert src.display and rs.display
            await press(pilot, "f6", "m")
            assert src.display and not rs.display
            await press(pilot, "m")
            assert src.display and rs.display

    @pytest.mark.asyncio
    async def test_navigation_and_linking(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            assert app.focused is src
            assert src.active == 0
            await press(pilot, "down", "down")
            assert src.active == 2
            await press(pilot, "up")
            assert src.active == 1
            await press(pilot, "j", "j", "k")
            assert src.active == 2
            await press(pilot, "up", "up", "up", "up")
            assert src.active == 0  # clamped
            await press(pilot, "end")
            assert src.active == len(src.lines) - 1
            await press(pilot, "down")
            assert src.active == len(src.lines) - 1  # clamped
            await press(pilot, "home")
            assert src.active == 0
            await press(pilot, "pagedown")
            assert src.active > 1
            await press(pilot, "pageup")
            assert src.active == 0

            await press(pilot, "f6")
            assert app.focused is rs
            await press(pilot, "f6")
            assert app.focused is src

            # the source drives the redshift pane
            await press(pilot, "down", "down")  # src line 3: `return a + b`
            assert src.active == 2
            assert rs.active == 1
            assert rs.linked == {1}
            await press(pilot, "down")  # src line 4: blank
            assert src.active == 3
            assert rs.linked == set()
            assert not rs.show_active
            await press(pilot, "up")
            assert rs.show_active

            # the redshift pane drives the source
            await press(pilot, "f6", "up")
            assert app.focused is rs
            assert rs.active == 0
            assert src.active == 1
            await press(pilot, "down")
            assert rs.active == 1
            assert src.active == 2
            await press(pilot, "down")  # blank line in the redshift output
            assert rs.active == 2
            assert not src.show_active
            await press(pilot, "up")
            assert src.show_active

            await press(pilot, "q")
            await pilot.pause()
            assert not app.is_running

    @pytest.mark.asyncio
    async def test_one_to_many(self, tmpdir: py.path.local) -> None:
        rules = resolve_pretty_rules(["none"])
        app = self.make_app(tmpdir, LOOP, rules)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            await press(pilot, "down", "down")  # the `for`
            assert src.active == 2
            assert len(rs.linked) > 1
            assert rs.active == min(rs.linked)
            # moving inside the linked lines keeps the source line
            await press(pilot, "f6", "down")
            assert rs.active == min(rs.linked) + 1
            assert rs.active in rs.linked
            assert src.active == 2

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

    @pytest.mark.asyncio
    async def test_horizontal_scroll(self, tmpdir: py.path.local) -> None:
        long = "x" * 200
        src = f"""
        def main() -> None:
            s = "{long}"
        """
        app = self.make_app(tmpdir, src)
        async with app.run_test(size=(40, 10)) as pilot:
            pane, rs = self.panes(app)
            assert pane.scroll_offset.x == 0
            await press(pilot, "ctrl+right")
            x = pane.scroll_offset.x
            assert x > 0
            assert rs.scroll_offset.x == 0  # only the focused pane
            await press(pilot, "full_stop")
            assert pane.scroll_offset.x > x
            await press(pilot, "ctrl+left", "comma")
            assert pane.scroll_offset.x == 0

            await press(pilot, "down", "ctrl+right")
            line = "".join(s.text for s in pane.render_line(1)).rstrip()
            # the gutter does not scroll
            assert line[:GUTTER] == " " * GUTTER
            assert line[GUTTER:] == pane.lines[1][8:][: len(line) - GUTTER]

    @pytest.mark.asyncio
    async def test_expand_collapse(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            base = list(rs.lines)
            assert app.global_rules == ALL

            # a line without redshifted code
            assert src.active == 0  # blank line
            await press(pilot, "right")
            assert app.overrides == {}
            await press(pilot, "p")
            assert not isinstance(app.screen, RuleChecklist)

            # the whole module
            await press(pilot, "shift+right")
            assert level_name(app.global_rules) == "P4"
            assert rs.lines != base
            assert app.overrides == {}
            await press(pilot, "shift+left")
            assert app.global_rules == ALL
            assert rs.lines == base
            # the letters work as well
            await press(pilot, "D", "D")
            assert level_name(app.global_rules) == "P3"
            await press(pilot, "U")
            assert level_name(app.global_rules) == "P4"

            # one line, from the source pane
            await self.reset(app, pilot)
            await press(pilot, "down", "down")  # src line 3: the `for`
            assert src.active == 2
            await press(pilot, "right")
            assert app.overrides == {3: expand(ALL)}
            assert app.global_rules == ALL
            assert len(rs.lines) > len(base)  # the `for` is lowered to a `while`
            assert len(rs.linked) > 1
            assert rs.active == min(rs.linked)
            assert src.active == 2
            # the other lines are not touched
            assert rs.lines[0] == base[0]
            assert rs.lines[-1] == base[-1]
            await press(pilot, "left")
            assert app.overrides == {}  # equal to the global rules: not an override
            assert rs.lines == base
            await press(pilot, "d", "d")
            assert level_name(app.overrides[3]) == "P3"
            await press(pilot, "u")
            assert level_name(app.overrides[3]) == "P4"

            # one line, from the redshift pane
            await self.reset(app, pilot)
            await press(pilot, "f6", "down")  # the `for`
            assert src.active == 2
            await press(pilot, "right")
            assert app.overrides == {3: expand(ALL)}
            assert app.focused is rs
            assert src.active == 2
            # move inside the lowered lines: expanding again keeps the position
            await press(pilot, "down", "down")
            pos = rs.active - min(rs.linked)
            assert pos == 2
            await press(pilot, "right")
            assert level_name(app.overrides[3]) == "P3"
            assert rs.active - min(rs.linked) == pos

            # the level keys keep the overrides
            await self.reset(app, pilot)
            await press(pilot, "down", "down", "right")
            override = app.overrides[3]
            await press(pilot, "2")
            assert level_name(app.global_rules) == "P2"
            await press(pilot, "0")
            assert level_name(app.global_rules) == "P0"
            await press(pilot, "5")
            assert app.global_rules == ALL
            assert app.overrides == {3: override}

            # the level keys follow the backend
            for n in range(n_levels()):
                await press(pilot, str(n))
                assert app.global_rules == rules_of_level(n)
            assert level_name(app.global_rules) == f"P{n_levels() - 1}"
            assert f"0 .. {n_levels() - 1}" in help_text()

            # the gutter marks the overrides
            await self.reset(app, pilot)
            assert src.marks == set() and rs.marks == set()
            assert self.text_of(src, 2).startswith(" " * GUTTER)
            await press(pilot, "down", "down", "right")
            assert src.marks == {2}
            assert rs.marks == set(rs.linked)
            assert self.text_of(src, 2).startswith(MARK)
            assert self.text_of(src, 1).startswith(" " * GUTTER)
            for i in rs.marks:
                assert self.text_of(rs, i).startswith(MARK)
            await press(pilot, "r")
            assert src.marks == set() and rs.marks == set()

    @pytest.mark.asyncio
    async def test_reset_overrides(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, SRC)
        async with app.run_test() as pilot:
            await press(pilot, "down", "down", "right")  # `return a + b`
            await press(pilot, "down", "down", "down", "right")  # `x = add(1, 2)`
            assert sorted(app.overrides) == [3, 6]
            await press(pilot, "r")
            assert sorted(app.overrides) == [3]
            await press(pilot, "up", "r")
            assert sorted(app.overrides) == [3]  # no override here: nothing happens
            await press(pilot, "down", "right")
            assert sorted(app.overrides) == [3, 6]
            await press(pilot, "R")
            assert app.overrides == {}

    @pytest.mark.asyncio
    async def test_status_bar_and_help(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            bar = app.query_one(StatusBar)
            assert "global: P5" in bar.text
            assert "line 1:" in bar.text
            await press(pilot, "down", "down")
            assert "line 3: P5" in bar.text
            assert "override" not in bar.text
            await press(pilot, "right")
            assert "global: P5" in bar.text
            assert "line 3: P4 (override)" in bar.text
            await press(pilot, "f6", "down", "down", "down")
            assert "line 3: P4 (override)" in bar.text
            await press(pilot, "2")
            assert "global: P2" in bar.text
            await press(pilot, "5")
            assert "global: P5" in bar.text
            await press(pilot, "p", "space", "enter")  # a custom set of rules
            assert "line 3: custom (override)" in bar.text

            await self.reset(app, pilot)
            await press(pilot, "question_mark")
            assert isinstance(app.screen, HelpScreen)
            text = cast(HelpScreen, app.screen).text
            assert "Shift+Right" in text
            assert "F6" in text and "Tab" in text and "node names" in text
            assert "P2" in text and "fqn" in text
            # the other keys do not act on the panes
            await press(pilot, "D", "t", "m", "down")
            assert app.global_rules == ALL
            assert app.palette is DARK
            assert app.source_pane.active == 0
            assert app.source_pane.display and app.redshift_pane.display
            await press(pilot, "escape")
            assert not isinstance(app.screen, HelpScreen)
            for key in ("question_mark", "f1", "q"):
                await press(pilot, "f1", key)
                assert not isinstance(app.screen, HelpScreen)
                assert app.is_running
            # F1 opens it as well as `?`
            await press(pilot, "question_mark")
            assert isinstance(app.screen, HelpScreen)
            await press(pilot, "escape")

    @pytest.mark.asyncio
    async def test_checklists(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            # the rules of one line
            await press(pilot, "down", "down", "p")
            assert isinstance(app.screen, RuleChecklist)
            screen = cast(RuleChecklist, app.screen)
            assert set(screen.selected_rules()) == set(ALL)
            await press(pilot, "space")  # toggle the first rule: `name`
            assert "name" not in screen.selected_rules()
            await press(pilot, "enter")
            assert not isinstance(app.screen, RuleChecklist)
            assert app.overrides == {3: ALL - {"name"}}
            assert app.global_rules == ALL
            assert app.focused is src
            # selecting again the rule gives back the global rules: no override
            await press(pilot, "p", "space", "enter")
            assert app.overrides == {}

            # the rules of the whole module
            await self.reset(app, pilot)
            await press(pilot, "down", "down", "right")
            override = app.overrides[3]
            await press(pilot, "P")
            assert isinstance(app.screen, RuleChecklist)
            await press(pilot, "space", "enter")
            assert app.global_rules == ALL - {"name"}
            assert app.overrides == {3: override}

            # cancel
            await self.reset(app, pilot)
            await press(pilot, "down", "down", "p", "space", "escape")
            assert not isinstance(app.screen, RuleChecklist)
            assert app.overrides == {}
            await press(pilot, "P", "space", "escape")
            assert app.global_rules == ALL

            # the level keys select the rules of a level
            await self.reset(app, pilot)
            await press(pilot, "down", "down", "p")
            assert isinstance(app.screen, RuleChecklist)
            screen = cast(RuleChecklist, app.screen)
            for n in range(n_levels()):
                await press(pilot, str(n))
                assert set(screen.selected_rules()) == rules_of_level(n)
            await press(pilot, "2", "enter")
            assert app.overrides == {3: rules_of_level(2)}
            await press(pilot, "P", "0", "enter")
            assert app.global_rules == frozenset()

    @pytest.mark.asyncio
    async def test_dwim(self, tmpdir: py.path.local) -> None:
        src = """
        def main() -> None:
            x = 0
            x += 1
            pass
        """
        app = self.make_app(tmpdir, src)
        async with app.run_test() as pilot:
            src_pane, rs = self.panes(app)
            # the whole module
            await press(pilot, "shift+right")
            assert level_name(app.global_rules) == "P4"
            await press(pilot, "shift+right")
            assert level_name(app.global_rules) == "P1"  # P3, P2 look the same
            await press(pilot, "shift+left")
            assert level_name(app.global_rules) == "P2"
            await press(pilot, "shift+left")
            assert app.global_rules == ALL  # P3 and P4 look the same as P2

            # one line
            await self.reset(app, pilot)
            await press(pilot, "down", "down", "down")  # `x += 1`
            assert src_pane.active == 3
            # the line looks the same at P2, P3 and P4: one step goes through them
            await press(pilot, "right")
            assert level_name(app.overrides[4]) == "P4"  # `x += 1` -> `x = x + 1`
            await press(pilot, "right")
            assert level_name(app.overrides[4]) == "P1"  # skips P3 and P2
            await press(pilot, "right")
            assert level_name(app.overrides[4]) == "P0"
            before = dict(app.overrides)
            await press(pilot, "right")
            assert app.overrides == before  # nothing left to expand
            await press(pilot, "left")
            assert level_name(app.overrides[4]) == "P1"
            await press(pilot, "left")
            assert level_name(app.overrides[4]) == "P2"  # `x$0 = x$0 + 1`
            await press(pilot, "left")
            assert 4 not in app.overrides  # P5: back to the global rules

            # a line which looks the same at all levels
            await self.reset(app, pilot)
            await press(pilot, "down", "down", "down", "down")  # `pass`
            assert src_pane.active == 4
            await press(pilot, "right")
            assert app.overrides == {}
            await press(pilot, "left")
            assert app.overrides == {}

    @pytest.mark.asyncio
    async def test_compile_error(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, ERR)
        async with app.run_test(size=(120, 40)) as pilot:
            src, rs = self.panes(app)
            lines = rs.lines
            assert app.query_one("#redshift-title", PaneTitle).text == (
                "test.spy · compile error"
            )
            assert "TypeError: mismatched types" in "\n".join(lines)
            assert "compile error" in app.query_one(StatusBar).text
            # the source pane starts on the line of the error
            assert src.active == 5
            assert rs.linked == set(app.rendered.lines_of_src(6))
            assert rs.active == min(rs.linked)

            # the colors of the terminal, adapted to the theme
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

            # each part of the error is linked to the line of its own location
            await press(pilot, "up", "up", "up", "up")  # the `def add`
            assert src.active == 1
            assert len(rs.linked) == 3 and i_note in rs.linked
            assert rs.active == min(rs.linked)
            assert src.show_active and rs.show_active
            # moving in the error pane moves the source pane
            await press(pilot, "f6")
            while rs.active != i_note - 2:
                await press(pilot, "up")
            await press(pilot, "down", "down", "down")  # the blank line after the note
            assert not src.show_active
            assert rs.linked == set()
            await press(pilot, "up")
            assert src.active == 1
            assert src.show_active
            await press(pilot, "home")
            while rs.active != i_type:
                await press(pilot, "down")
            assert not src.show_active  # the message does not point to a location
            await press(pilot, "down")  # the first annotation
            assert src.active == 5
            assert src.show_active

            await press(pilot, "t")
            assert app.palette is LIGHT
            check(LIGHT)

            # the commands which change the rules do nothing
            before = list(lines)
            await press(pilot, "right", "shift+left", "3", "R", "r")
            assert app.overrides == {}
            assert rs.lines == before
            await press(pilot, "p")
            assert not isinstance(app.screen, RuleChecklist)
            await press(pilot, "P")
            assert not isinstance(app.screen, RuleChecklist)

            await press(pilot, "q")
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
            # the colors of `spy colorize` replace the syntax colors
            await press(pilot, "c")
            string = Style.parse(DARK.string).color
            assert self.fg_of(pane, 2, "first") == string
            assert self.fg_of(pane, 2, "# not") == string
            assert self.fg_of(pane, 3, "def") == string
            assert self.fg_of(pane, 3, "42") == string
            assert self.fg_of(pane, 4, "last") == string
            assert self.fg_of(pane, 4, "# a comment") == Style.parse(DARK.comment).color
            assert self.fg_of(pane, 5, "print") == Style.parse(DARK.fg).color
            # it survives the theme toggle
            await press(pilot, "t")
            assert self.fg_of(pane, 3, "def") == Style.parse(LIGHT.string).color

    def node_text(self, pane: CodePane) -> str:
        assert pane.node is not None and pane.node_span is not None
        return self.span_text(pane, pane.node_span)

    def span_text(self, pane: CodePane, span: tuple[int, int, int]) -> str:
        line, start, end = span
        return pane.lines[line][start : end if end < 10**5 else None]

    def link_texts(self, pane: CodePane) -> list[str]:
        return [self.span_text(pane, span) for span in pane.node_links]

    def bg_columns(self, pane: CodePane, y: int) -> dict[int, object]:
        colors: dict[int, object] = {}
        pos = 0
        for seg in pane.render_line(y):
            for _ in seg.text:
                colors[pos] = seg.style.bgcolor if seg.style else None
                pos += 1
        return colors

    @pytest.mark.asyncio
    async def test_node_mode_source(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, FLOW)
        async with app.run_test(size=(140, 30)) as pilot:
            src, rs = self.panes(app)
            bar = app.query_one(StatusBar)
            await pilot.pause()
            # we start in line mode
            assert src.node is None
            assert "mode: line" in bar.text

            # on a blank line Tab selects the first node after it
            assert src.active == 0
            await press(pilot, "tab")
            assert isinstance(src.node, ast.VarDef)
            assert src.active == 1
            assert "mode: node VarDef(...)" in bar.text

            # up/down go back to the line mode, and move
            await press(pilot, "down")
            assert src.node is None and src.node_span is None
            assert src.active == 2
            assert "mode: line" in bar.text

            # Tab selects the first node which starts on the line, and then walks the
            # nodes in document order, statements and expressions alike
            await press(pilot, "down", "down", "down")  # `x = 1`
            assert src.active == 5
            await press(pilot, "tab")
            assert isinstance(src.node, ast.Assign)
            assert self.node_text(src) == "x = 1"
            assert "mode: node Assign(...)" in bar.text
            await press(pilot, "tab")
            assert self.node_text(src) == "x"
            await press(pilot, "tab")
            assert self.node_text(src) == "1"
            await press(pilot, "tab")
            assert self.node_text(src) == "y = 2"
            assert src.active == 6
            await press(pilot, "shift+tab", "shift+tab")
            assert self.node_text(src) == "x"
            assert src.active == 5

            # only the node is highlighted, not the whole line
            await press(pilot, "shift+tab")
            assert self.node_text(src) == "x = 1"
            colors = self.bg_columns(src, 5)
            node_bg = Style.parse(DARK.active_node).color
            assert {colors[GUTTER + c] for c in range(8, 13)} == {node_bg}
            assert {colors[GUTTER + c] for c in (0, 4, 7)} == {
                Style.parse(DARK.bg).color
            }
            await press(pilot, "f6", "f6")

            # from the line mode Shift+Tab selects the last node of the line
            await press(pilot, "up")
            assert src.node is None
            await press(pilot, "down", "shift+tab")
            assert self.node_text(src) == "1"

            # Home/End/PgUp/PgDn also go back to the line mode
            await press(pilot, "end")
            assert src.node is None
            assert src.active == len(src.lines) - 1
            # the first and the last node
            await press(pilot, "home", "tab")
            assert self.node_text(src) == "var N = 10"
            await press(pilot, "shift+tab")
            assert self.node_text(src) == "var N = 10"
            await press(pilot, "up")
            assert src.node is None
            await press(pilot, "end", "shift+tab")
            assert self.node_text(src) == "2"  # last node of `f(1 + 2)`
            await press(pilot, "tab")
            assert self.node_text(src) == "2"

    @pytest.mark.asyncio
    async def test_node_links_and_tags(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, FLOW)
        async with app.run_test(size=(140, 30)) as pilot:
            src, rs = self.panes(app)
            bar = app.query_one(StatusBar)
            await press(pilot, "down", "down", "down", "down", "down", "tab")
            assert self.node_text(src) == "x = 1"
            # the corresponding node of the other pane is highlighted
            assert self.link_texts(rs) == ["x$0: i32 = 1"]
            assert rs.node is None
            assert rs.active == 2
            colors = self.bg_columns(rs, 2)
            assert colors[GUTTER + 10] == Style.parse(DARK.active_unfocused).color
            assert colors[GUTTER + 2] == Style.parse(DARK.bg).color
            # the name of the node is shown in both panes
            assert "Assign(...)" in self.text_of(src, 5)
            assert "AssignLocal(...)" in self.text_of(rs, 2)
            await press(pilot, "tab", "tab")
            assert self.node_text(src) == "1"
            assert self.link_texts(rs) == ["1"]
            assert "Literal(...)" in self.text_of(src, 5)
            assert "Const(...)" in self.text_of(rs, 2)
            # a node which has no counterpart: the other pane has no node links
            await press(pilot, "shift+tab")
            assert self.node_text(src) == "x"
            assert rs.node_links == []
            assert "StrLiteral(...)" in self.text_of(src, 5)
            assert "(...)" not in self.text_of(rs, 2)

            # the tag has its own color
            tag_bg = Style.parse(DARK.tag_bg).color
            assert tag_bg in set(self.bg_columns(src, 5).values())
            highlights = {
                Style.parse(c).color
                for c in (
                    DARK.active_node,
                    DARK.active_focused,
                    DARK.active_unfocused,
                    DARK.linked,
                )
            }
            assert tag_bg not in highlights

            # `n` hides the tags of both panes, but not the status bar
            await press(pilot, "shift+tab")
            await press(pilot, "n")
            assert "(...)" not in self.text_of(src, 5)
            assert "(...)" not in self.text_of(rs, 2)
            assert "mode: node Assign(...)" in bar.text
            await press(pilot, "n")
            assert "Assign(...)" in self.text_of(src, 5)
            assert "AssignLocal(...)" in self.text_of(rs, 2)

            # moving to the other pane keeps the node mode, on the corresponding node
            await press(pilot, "f6")
            assert app.focused is rs
            assert isinstance(rs.node, OutNode)
            assert self.node_text(rs) == "x$0: i32 = 1"
            assert "mode: node AssignLocal(...)" in bar.text
            assert "AssignLocal(...)" in self.text_of(rs, 2)
            assert "Assign(...)" in self.text_of(src, 5)
            await press(pilot, "f6")
            assert app.focused is src
            assert self.node_text(src) == "x = 1"
            assert "mode: node Assign(...)" in bar.text

            # if the label does not fit, it is drawn at the right edge of the pane
        app = self.make_app(tmpdir, FLOW)
        async with app.run_test(size=(60, 20)) as pilot:
            src, rs = self.panes(app)
            await press(pilot, "down", "down", "down", "down", "down", "tab")
            row = self.text_of(rs, 2)
            assert row.rstrip().endswith("AssignLocal(...)")
            assert len(row) == rs.size.width

    @pytest.mark.asyncio
    async def test_node_mode_redshift(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, FLOW)
        async with app.run_test(size=(140, 40)) as pilot:
            src, rs = self.panes(app)
            bar = app.query_one(StatusBar)
            await press(pilot, "f6", "tab")
            assert app.focused is rs
            assert self.node_text(rs) == "def f(a: i32) -> i32:"
            assert "mode: node FuncDef(...)" in bar.text
            assert self.link_texts(src) == ["def f(a: i32) -> i32:"]
            assert src.active == 3
            await press(pilot, "tab", "tab")
            assert self.node_text(rs) == "a$0 > 0"
            # the surface and the lowered form of the operator are one node
            assert "mode: node CmpOp(...)" in bar.text
            assert self.link_texts(src) == ["a > 0"]
            assert src.active == 4
            await press(pilot, "tab", "tab")
            assert self.node_text(rs) == "0"
            await press(pilot, "tab")
            assert self.node_text(rs) == "x$0: i32 = 1"
            assert self.link_texts(src) == ["x = 1"]
            assert src.active == 5

            # only the node is highlighted, in the redshift pane too
            colors = self.bg_columns(rs, rs.active)
            assert colors[GUTTER + 10] == Style.parse(DARK.active_node).color
            assert colors[GUTTER + 2] == Style.parse(DARK.bg).color

            # up/down: line mode, and the other pane follows the line
            await press(pilot, "down")
            assert rs.node is None
            assert "mode: line" in bar.text
            assert rs.active == 3  # `else:` has no source line
            assert src.node_links == []

            # Tab through all of the nodes: positions are inside the lines, and the
            # nodes come in the order of the text
            await press(pilot, "home", "tab")
            seen: list[tuple[int, int]] = []
            for _ in range(len(rs.nav.nodes) - 1):
                assert rs.node is not None and rs.node_span is not None
                line, start, end = rs.node_span
                assert 0 <= start <= min(end, len(rs.lines[line]))
                seen.append((line, start))
                await press(pilot, "tab")
            assert seen == sorted(seen)
            last = rs.node
            await press(pilot, "tab")
            assert rs.node is last  # nothing after the last node

    @pytest.mark.asyncio
    async def test_node_mode_and_rules(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, LOOP)
        async with app.run_test(size=(140, 30)) as pilot:
            src, rs = self.panes(app)
            bar = app.query_one(StatusBar)
            await press(pilot, "down", "down", "tab")
            assert isinstance(src.node, ast.For)
            node = src.node
            # `Right` works on the line of the active node
            await press(pilot, "right")
            assert list(app.overrides) == [3]
            assert "line 3: P4 (override)" in bar.text
            # the source pane keeps its node, the redshift pane has new nodes, and the
            # node is linked to the ones which come from it
            assert src.node is node
            assert rs.node is None
            assert len(rs.node_links) >= 1
            assert all(rs.lines[line][s:e].strip() for line, s, e in rs.node_links)
            assert rs.nav is app.rendered.tree
            # the new nodes can be walked
            await press(pilot, "f6", "tab")
            assert rs.node is not None
            assert "mode: node" in bar.text
            await press(pilot, "left")
            assert app.overrides == {}

    @pytest.mark.asyncio
    async def test_no_nodes(self, tmpdir: py.path.local) -> None:
        # the error pane has no nodes: Tab does nothing there
        app = self.make_app(tmpdir, ERR)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            bar = app.query_one(StatusBar)
            assert rs.nav is None and src.nav is not None
            await press(pilot, "tab")
            assert self.node_text(src) == 'print(add(1, "x"))'
            assert "compile error" in bar.text and "mode" not in bar.text
            await press(pilot, "f6")
            assert app.focused is rs
            active = rs.active
            await press(pilot, "tab", "shift+tab")
            assert app.focused is rs
            assert rs.node is None and rs.active == active

        # the source cannot be parsed: no nodes at all, and we use the lines
        src_text = "def main() -> None:\n    x = (\n"
        app = self.make_app(tmpdir, src_text)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            assert src.nav is None and rs.nav is None
            assert src.active == 1  # the line of the error
            await press(pilot, "up")
            assert src.active == 0
            await press(pilot, "tab", "shift+tab")
            assert app.focused is src
            assert src.node is None and src.active == 0

    @pytest.mark.asyncio
    async def test_colorize(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, COLORED)
        async with app.run_test(size=(100, 20)) as pilot:
            src, rs = self.panes(app)
            blue = Style.parse(COLORIZE_BG["blue"]).color
            plain = Style.parse(DARK.bg).color
            # `T = get_T()` is blue: the colors are on by default
            assert src.lines[6] == "    T = get_T()"
            colors = self.bg_columns(src, 6)
            assert {colors[GUTTER + c] for c in range(4, 15)} == {blue}
            assert {colors[GUTTER + c] for c in (0, 3, 15)} == {plain}
            # like `spy colorize`: black text on the colored background, in both themes
            black = Style.parse(COLORIZE_FG).color
            assert self.fg_of(src, 6, "get_T") == black
            assert self.fg_of(src, 6, "T") == black
            # the redshift pane has no colors
            assert set(self.bg_columns(rs, 1).values()) == {plain}

            # the highlight of the active line is under the colored code
            await press(pilot, "down", "down", "down", "down", "down", "down", "down")
            assert src.active == 7
            await press(pilot, "up")
            assert src.active == 6
            colors = self.bg_columns(src, 6)
            assert colors[GUTTER + 10] == blue
            assert colors[GUTTER + 1] == Style.parse(DARK.active_focused).color

            # the highlight of a node wins on its own span
            await press(pilot, "tab")
            assert self.node_text(src) == "T = get_T()"
            colors = self.bg_columns(src, 6)
            assert colors[GUTTER + 10] == Style.parse(DARK.active_node).color
            # and it has the syntax colors again: black would be unreadable on it
            assert self.fg_of(src, 6, "get_T") == Style.parse(DARK.fg).color
            assert self.fg_of(src, 6, "T") == Style.parse(DARK.fg).color
            # outside of the node the colors of `spy colorize` are still there
            # `c` hides them, and shows them again
            await press(pilot, "up", "up", "up")
            await press(pilot, "c")
            assert set(self.bg_columns(src, 6).values()) == {plain}
            await press(pilot, "c")
            assert blue in set(self.bg_columns(src, 6).values())

            # they are the same in the light theme
            await press(pilot, "t")
            assert blue in set(self.bg_columns(src, 6).values())
            assert self.fg_of(src, 6, "get_T") == black

            # the help explains them
            await press(pilot, "f1")
            text = cast(HelpScreen, app.screen).text
            assert "blue" in text and "red" in text and "compile time" in text

    @pytest.mark.asyncio
    async def test_colorize_without_colors(self, tmpdir: py.path.local) -> None:
        # when the compilation fails there are no colors, and `b` does nothing
        app = self.make_app(tmpdir, ERR)
        async with app.run_test() as pilot:
            src, rs = self.panes(app)
            assert src.color_spans is None
            before = [self.bg_columns(src, y) for y in range(len(src.lines))]
            await press(pilot, "c")
            assert [self.bg_columns(src, y) for y in range(len(src.lines))] == before
            assert app.is_running

    def test_key_bar_items(self) -> None:
        everything = key_bar_items(1000)
        assert everything == KEYS
        # `Help` is the first and `Quit` the last: they are the last to go
        assert KEYS[0][1] == "Help" and KEYS[-1][1] == "Quit"
        labels = [label for _, label in KEYS]
        assert (
            "Line" not in labels and "(un)pretty" in labels and "Node names" in labels
        )
        widths = []
        for width in range(10, 120):
            items = key_bar_items(width)
            assert items[0] == KEYS[0] and items[-1] == KEYS[-1]
            # the others keep their order
            assert [i for i in items if i in KEYS] == items
            widths.append(len(items))
        assert widths == sorted(widths)  # a wider window never has less
        assert len(key_bar_items(40)) < len(KEYS)

    @pytest.mark.asyncio
    async def test_key_bar(self, tmpdir: py.path.local) -> None:
        app = self.make_app(tmpdir, SRC)
        async with app.run_test(size=(120, 20)) as pilot:
            bar = app.query_one(KeyBar)
            status = app.query_one(StatusBar)
            title = app.query_one("#source-title", PaneTitle)
            # the status bar is at the top, the key bar at the bottom
            assert status.region.y == 0
            assert title.region.y == 1
            assert bar.region.y == 19
            assert "? help" not in status.text
            text = bar.render_text(120).plain
            for key, label in KEYS:
                assert f"{key} {label}" in text
            # the keys are chips with a color of their own
            segs = [(s.text, s.style) for s in bar.render_text(120).render(app.console)]
            keys = [st for t, st in segs if t.strip() == "Tab" and st is not None]
            labels = [st for t, st in segs if t.strip() == "Node" and st is not None]
            assert keys and labels and keys[0].bgcolor != labels[0].bgcolor

            # it follows the theme and the size of the window
            await press(pilot, "t")
            assert bar.palette is LIGHT
            await pilot.resize_terminal(40, 20)
            await pilot.pause()
            text = bar.render_text(40).plain
            assert text.lstrip().startswith("F1/? Help")
            assert "q Quit" in text
            assert "Theme" not in text
            # it does not change when we move around
            await press(pilot, "tab", "f6", "down")
            assert bar.render_text(40).plain == text

    @pytest.mark.asyncio
    async def test_show_keys(self, tmpdir: py.path.local) -> None:
        # off by default
        app = self.make_app(tmpdir, SRC)
        async with app.run_test() as pilot:
            await press(pilot, "down")
            assert not list(app.query(KeyPress))

        f = tmpdir.join("test.spy")
        f.write(textwrap.dedent(SRC))
        app = InspectApp(Session.from_file(f), show_keys=True)
        async with app.run_test(size=(100, 20)) as pilot:
            shown = app.query_one(KeyPress)
            assert shown.text == ""
            assert not shown.display

            async def key(name: str) -> None:
                await press(pilot, name)
                # the chip appears after a short pause
                await pilot.pause(KeyPress.FLASH * 3)

            await key("down")
            assert shown.display and shown.text == "↓"
            await key("shift+tab")
            assert shown.text == "Shift+Tab"
            await key("ctrl+right")
            assert shown.text == "Ctrl+→"
            await key("f6")
            assert shown.text == "F6"
            await key("question_mark")
            assert shown.text == "?"  # also when a window is open
            await key("escape")
            assert shown.text == "Esc"
            await key("J")
            assert shown.text == "J"
            # the keys which we don't know are shown as they are
            assert key_label("alt+x") == "Alt+X"
            assert key_label("space") == "Space"
            # it is in the bottom right corner, above the key bar
            assert shown.region.right == app.size.width - 1
            assert shown.region.y == app.size.height - 2

            # the same key again: the chip goes away for a moment, and comes back
            await key("down")
            assert shown.display
            await press(pilot, "down")
            assert not shown.display
            assert shown.text == "↓"
            await pilot.pause(KeyPress.FLASH * 3)
            assert shown.display

            # it disappears after a while
            shown.expire()
            assert not shown.display

    def test_line_highlights_are_visible(self) -> None:
        for p in (DARK, LIGHT):
            focused = contrast(p.active_focused, p.bg)
            unfocused = contrast(p.active_unfocused, p.bg)
            linked = contrast(p.linked, p.bg)
            # the active line of the other pane must be easy to see
            assert unfocused >= 1.5, p.name
            assert linked >= 1.2, p.name
            # the node is stronger than the line which contains it
            assert contrast(p.active_node, p.active_focused) >= 1.3, p.name
            # the focused one is stronger, and the linked lines are the weakest
            assert focused >= unfocused * 1.2 > unfocused > linked > 1, p.name
