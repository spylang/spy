from spy.backend.spy import (
    ALL_PRETTY_RULES,
    PRETTY_LEVELS,
    pretty_level_to_items,
    resolve_pretty_rules,
)
from spy.inspect.rules import (
    collapse,
    expand,
    level_name,
    n_levels,
    rule_description,
    rules_of_level,
    step_until_change,
)

ALL = resolve_pretty_rules()


def rules(*items: str) -> frozenset[str]:
    return resolve_pretty_rules(items)


class TestRules:
    def test_rules_of_level(self) -> None:
        assert rules_of_level(0) == frozenset()
        assert rules_of_level(1) == rules("none", "name", "assign", "poison")
        assert rules_of_level(5) == ALL
        assert rules_of_level(99) == ALL

    def test_level_name(self) -> None:
        for n in range(6):
            assert level_name(rules_of_level(n)) == f"P{n}"
        assert level_name(ALL) == "P5"
        assert level_name(rules("no-fqn")) == "custom"

    def test_expand_steps_one_level(self) -> None:
        r = ALL
        names = []
        for _ in range(5):
            r = expand(r)
            names.append(level_name(r))
        assert names == ["P4", "P3", "P2", "P1", "P0"]
        assert expand(r) == r  # nothing left to expand

    def test_collapse_steps_one_level(self) -> None:
        r = frozenset[str]()
        names = []
        for _ in range(5):
            r = collapse(r)
            names.append(level_name(r))
        assert names == ["P1", "P2", "P3", "P4", "P5"]
        assert collapse(r) == r  # nothing left to collapse

    def test_custom_rules(self) -> None:
        # `fqn` is level 2: it is the lowest level with a disabled rule
        r = rules("no-fqn")
        assert collapse(r) == ALL
        # expand disables the whole highest level which has an enabled rule (level 5)
        assert expand(r) == r - set(PRETTY_LEVELS[5])
        # collapse enables all the disabled rules of the lowest level which has one
        r2 = rules("none", "name", "metafunc")
        assert collapse(r2) == r2 | {"assign", "poison"}
        assert expand(r2) == r2 - {"metafunc"}

    def test_every_rule_has_a_description(self) -> None:
        for rule in ALL_PRETTY_RULES:
            assert rule_description(rule).strip() != ""
        assert rule_description("fqn").startswith("short names vs full FQNs")

    def test_levels_come_from_the_backend(self) -> None:
        assert n_levels() == len(PRETTY_LEVELS)
        for n in range(n_levels()):
            items = pretty_level_to_items(str(n))
            assert rules_of_level(n) == resolve_pretty_rules(items)

    def test_step_until_change(self) -> None:
        # only `fqn` (level 2) changes what is displayed
        def view(r: frozenset[str]) -> bool:
            return "fqn" in r

        r = step_until_change(expand, ALL, view)
        assert r is not None
        # it went through levels 5, 4 and 3, which have no effect, down to level 2
        assert level_name(r) == "P1"
        r2 = step_until_change(collapse, rules("none", "name"), view)
        assert r2 is not None and "fqn" in r2
        assert "inlined-call" not in r2  # it stops at the first change

    def test_step_until_change_no_effect(self) -> None:
        assert step_until_change(expand, ALL, lambda r: 42) is None
        assert step_until_change(collapse, ALL, lambda r: len(r)) is None
        assert step_until_change(expand, frozenset(), lambda r: len(r)) is None
