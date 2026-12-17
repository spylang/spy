"""
The modal windows of `spy inspect`: the help and the checklist of the pretty rules.
"""

from typing import Optional

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import SelectionList, Static
from textual.widgets.selection_list import Selection

from spy.backend.spy import PRETTY_LEVELS
from spy.inspect.palette import Palette
from spy.inspect.rules import n_levels, rule_description, rules_of_level

# the `app.palette` is used to color the windows: the theme of Textual would clash
# with the one of the panes
CSS = """
HelpScreen, RuleChecklist { align: center middle; }
HelpScreen > Vertical, RuleChecklist > Vertical { width: 90%; max-width: 100; height: auto; max-height: 90%;
                    border: round $primary; padding: 0 1; }
HelpScreen .hint, RuleChecklist .hint { height: 1; margin-top: 1; }
RuleChecklist SelectionList { height: auto; max-height: 100%; background: transparent; }
HelpScreen #help-text { height: auto; }
"""

KEYBINDINGS = [
    ("Navigation", None),
    ("Up / Down, k / j", "move the active line"),
    ("PgUp / PgDn, Home / End", "move faster"),
    ("Ctrl+Left / Ctrl+Right, , / .", "scroll horizontally"),
    ("F6, Ctrl+X O", "switch the focused pane"),
    ("Tab / Shift+Tab", "enter the node mode / next / previous node"),
    ("Up / Down", "(in node mode) go back to the line mode"),
    ("m", "maximize / restore the focused pane"),
    ("Pretty rules", None),
    ("Right / Left, d / u", "expand / collapse the active line"),
    ("Shift+Right / Shift+Left, D / U", "expand / collapse the whole module"),
    (f"0 .. {n_levels() - 1}", "set the global level, like -P<N>"),
    ("p / P", "choose the rules of the active line / of the module"),
    ("r / R", "remove the override of the active line / of all the lines"),
    ("Rule checklist", None),
    ("Space", "toggle the rule"),
    (f"0 .. {n_levels() - 1}", "select exactly the rules of a level"),
    ("Enter / Esc", "apply / cancel"),
    ("Other", None),
    ("n", "show / hide the node names after the active line"),
    ("c", "show / hide the blue / red colors of the source pane"),
    ("t", "toggle the dark / light theme"),
    ("F1, ?", "show / hide this help"),
    ("q", "quit"),
]


def help_text() -> str:
    lines = []
    for key, descr in KEYBINDINGS:
        if descr is None:
            lines.append("")
            lines.append(key)
        else:
            lines.append(f"  {key:<34}{descr}")
    lines.append("")
    lines.append("Levels (expand removes the highest one, collapse adds the lowest)")
    for n, rules in enumerate(PRETTY_LEVELS):
        if rules:
            lines.append(f"  P{n:<4}{' '.join(rules)}")
    lines.append("")
    lines.append("A ● in the gutter marks a line which has its own rules.")
    lines.append(
        "Colors of the source pane: blue = known at compile time (redshift), "
        "red = evaluated at run time."
    )
    return "\n".join(lines).strip("\n")


def apply_dialog_palette(screen: ModalScreen) -> None:
    palette: Palette = getattr(screen.app, "palette")
    box = screen.query_one(Vertical)
    box.styles.background = palette.bg_title
    box.styles.color = palette.fg
    for hint in screen.query(".hint"):
        hint.styles.color = palette.fg_title


class HelpScreen(ModalScreen[None]):
    DEFAULT_CSS = CSS
    BINDINGS = [
        Binding("escape,question_mark,f1,q", "close", "Close"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.text = help_text()

    def on_mount(self) -> None:
        apply_dialog_palette(self)

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(Content(self.text), id="help-text")
            yield Static("Esc: close", classes="hint")

    def action_close(self) -> None:
        self.dismiss(None)


class RuleList(SelectionList[str]):
    BINDINGS = [Binding("enter", "apply", "Apply", show=False)]

    def action_apply(self) -> None:
        self.screen.action_apply()  # type: ignore[attr-defined]


class RuleChecklist(ModalScreen[Optional[frozenset[str]]]):
    """
    A window to toggle the pretty rules one by one. The result is the new set of rules,
    or None if the user cancels.
    """

    DEFAULT_CSS = CSS
    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        *[Binding(str(n), f"level({n})", show=False) for n in range(n_levels())],
    ]

    def __init__(self, title: str, rules: frozenset[str]) -> None:
        super().__init__()
        self.title_text = title
        self.rules = rules

    def compose(self) -> ComposeResult:
        items = []
        for n, level in enumerate(PRETTY_LEVELS):
            for rule in level:
                label = f"P{n}  {rule:<13} {rule_description(rule)}"
                items.append(Selection(Content(label), rule, rule in self.rules))
        with Vertical():
            yield Static(Content(self.title_text), classes="title")
            yield RuleList(*items)
            hint = f"Space: toggle   0-{n_levels() - 1}: level   Enter: apply   Esc: cancel"
            yield Static(hint, classes="hint")

    def on_mount(self) -> None:
        apply_dialog_palette(self)
        self.query_one(RuleList).focus()

    def selected_rules(self) -> list[str]:
        return list(self.query_one(RuleList).selected)

    def action_level(self, n: int) -> None:
        rule_list = self.query_one(RuleList)
        rule_list.deselect_all()
        for rule in rules_of_level(n):
            rule_list.select(rule)

    def action_apply(self) -> None:
        self.dismiss(frozenset(self.selected_rules()))

    def action_cancel(self) -> None:
        self.dismiss(None)
