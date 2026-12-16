"""
Helpers to play with the set of pretty rules: see `spy --pretty=help`.
"""

import re
from typing import Callable, Hashable, Optional

from spy.backend.spy import (
    PRETTY_HELP,
    PRETTY_LEVELS,
    pretty_level_to_items,
    resolve_pretty_rules,
)

Step = Callable[[frozenset[str]], frozenset[str]]


def n_levels() -> int:
    return len(PRETTY_LEVELS)


def rules_of_level(n: int) -> frozenset[str]:
    """
    The rules enabled by `-P<N>`.
    """
    return resolve_pretty_rules(pretty_level_to_items(str(n)))


def level_name(rules: frozenset[str]) -> str:
    """
    Return "P<N>" if `rules` is exactly what `-P<N>` enables, else "custom".
    """
    for n in range(n_levels()):
        if rules == rules_of_level(n):
            return f"P{n}"
    return "custom"


def expand(rules: frozenset[str]) -> frozenset[str]:
    """
    Show a more lowered version: disable all the enabled rules of the highest level
    which has an enabled rule.
    """
    for level in reversed(PRETTY_LEVELS):
        if rules & set(level):
            return rules - set(level)
    return rules


def collapse(rules: frozenset[str]) -> frozenset[str]:
    """
    Show a prettier version: enable all the disabled rules of the lowest level which
    has a disabled rule.
    """
    for level in PRETTY_LEVELS:
        if set(level) - rules:
            return rules | set(level)
    return rules


def rule_description(rule: str) -> str:
    """
    The one-line description of `rule`, taken from `spy --pretty=help`.
    """
    m = re.search(rf"^  {re.escape(rule)} +(\S.*)$", PRETTY_HELP, re.MULTILINE)
    assert m is not None, f"no description for the rule `{rule}`"
    return m.group(1)


def step_until_change(
    step: Step,
    rules: frozenset[str],
    view: Callable[[frozenset[str]], Hashable],
) -> Optional[frozenset[str]]:
    """
    Apply `step` (`expand` or `collapse`) to `rules` until `view` of the result is
    different from `view(rules)`, and return that result. `view` tells what the rules
    make us see, e.g. the rendered text.

    Return None if `step` reaches its end without changing the view.
    """
    before = view(rules)
    while True:
        new = step(rules)
        if new == rules:
            return None
        if view(new) != before:
            return new
        rules = new
