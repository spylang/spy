from typing import Callable, ClassVar, Optional

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.screen import ModalScreen
from textual.widgets import Static

from spy.backend.spy import PRETTY_LEVELS, pretty_level_to_items, resolve_pretty_rules

DESCRIPTIONS = {
    "name": "x vs LocalDirect(x)",
    "assign": "x = v vs AssignLocal(x := v)",
    "poison": "source text vs PoisonExpr(...)",
    "fqn": "i32 vs builtins::i32",
    "op": "a + b vs operator::i32_add(a, b)",
    "raise": "raise E(...) vs operator::raise",
    "for": "for loop vs lowered while",
    "aug": "x += v vs x = x + v",
    "inline": "inline call vs inlined body",
}


def current_level(rules: frozenset[str]) -> str:
    """
    <ai>Name of the pretty level which matches `rules`, or "custom".</ai>
    """
    for n in range(len(PRETTY_LEVELS)):
        if resolve_pretty_rules(pretty_level_to_items(str(n))) == rules:
            return f"P{n}"
    if resolve_pretty_rules(["all"]) == rules:
        return "Pall"
    return "custom"


def step_level(rules: frozenset[str], delta: int) -> Optional[frozenset[str]]:
    """
    <ai>Return the next pretty level above (delta > 0) or below (delta < 0) `rules`,
    or None if there is none. The levels contain each other (P0 < P1 < P2 < P3), so
    this works also if `rules` is custom: we pick the nearest level which is a
    superset or a subset of it.</ai>
    """
    levels = [
        resolve_pretty_rules(pretty_level_to_items(str(n)))
        for n in range(len(PRETTY_LEVELS))
    ]
    if delta > 0:
        return next((l for l in levels if l > rules), None)
    return next((l for l in reversed(levels) if l < rules), None)


class PrettyScreen(ModalScreen[None]):
    """
    <ai>A small dialog to toggle pretty rules one by one, or by level. The main
    screen stays visible and it is updated at each change.</ai>
    """

    DEFAULT_CSS = """
    PrettyScreen {
        align: left bottom;
        background: transparent;
    }
    #dialog {
        width: 52;
        height: auto;
        background: #1f2335;
        border: round #7a83a8;
        border-title-color: #e6e9f5;
        border-title-style: bold;
        padding: 0 1;
    }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape,f5,q", "close", "Close"),
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("space,enter", "toggle_rule", show=False),
        Binding("a", "preset('all')", show=False),
        Binding("n", "preset('none')", show=False),
        Binding("r", "reset", show=False),
        Binding("0", "preset('0')", show=False),
        Binding("1", "preset('1')", show=False),
        Binding("2", "preset('2')", show=False),
        Binding("3", "preset('3')", show=False),
    ]

    def __init__(
        self,
        rules: frozenset[str],
        on_change: Callable[[frozenset[str]], None],
        *,
        title: str = "Pretty rules",
        on_reset: Optional[Callable[[], frozenset[str]]] = None,
    ) -> None:
        super().__init__()
        self.rules = rules
        self.on_change = on_change
        self.title = title
        # <ai>Only for per-line dialogs: drop the override, return the global rules.</ai>
        self.on_reset = on_reset
        self.all_rules = [r for level in PRETTY_LEVELS for r in level]
        self.cursor = 0

    def compose(self) -> ComposeResult:
        yield Static("", id="dialog")

    def on_mount(self) -> None:
        self.query_one("#dialog").border_title = self.title
        self.redraw()

    def redraw(self) -> None:
        out = Text(no_wrap=True)
        i = 0
        for n, level in enumerate(PRETTY_LEVELS):
            if not level:
                continue  # level 0 has no rules: it is just the "none" preset
            out.append(f"level {n}\n", style="bold #e0af68")
            for rule in level:
                on = rule in self.rules
                line = Text()
                line.append(
                    f" [{'x' if on else ' '}] ", style="#9ece6a" if on else "#8089b3"
                )
                line.append(f"{rule:8}", style="#c0caf5")
                line.append(DESCRIPTIONS.get(rule, ""), style="#8089b3")
                if i == self.cursor:
                    line.pad_right(48 - line.cell_len)
                    line.stylize_before("on #2f3549", 0, len(line))
                out.append_text(line)
                out.append("\n")
                i += 1
        out.append(f"\ncurrent: {current_level(self.rules)}\n", style="#c0caf5")
        help = "space toggle  0-3 level  a all  n none\n"
        if self.on_reset:
            help += "r reset to global  "
        out.append(help + "esc close", style="#8089b3")
        self.query_one("#dialog", Static).update(out)

    def set_rules(self, rules: frozenset[str]) -> None:
        self.rules = rules
        self.redraw()
        self.on_change(rules)

    def action_reset(self) -> None:
        if self.on_reset:
            self.rules = self.on_reset()
            self.redraw()

    def action_close(self) -> None:
        self.dismiss(None)

    def action_move(self, delta: int) -> None:
        self.cursor = (self.cursor + delta) % len(self.all_rules)
        self.redraw()

    def action_toggle_rule(self) -> None:
        rule = self.all_rules[self.cursor]
        self.set_rules(self.rules ^ {rule})

    def action_preset(self, name: str) -> None:
        self.set_rules(resolve_pretty_rules(pretty_level_to_items(name)))
