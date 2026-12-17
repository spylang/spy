"""
The blue / red colors of `spy colorize`.
"""

from spy.util import build_char_color_map

# The colors of `spy colorize` (see `colorize_sourcecode`): the 256-color palette
# entries 174 and 110 as the background, with black text. They are the same in both
# themes, so that the colors mean the same everywhere.
COLORIZE_BG = {"red": "#d78787", "blue": "#87afd7"}
COLORIZE_FG = "#000000"

# (first column, end column excluded, color)
Run = tuple[int, int, str]


def color_runs(line: str, spans: list[tuple[str, str]]) -> list[Run]:
    """
    Convert the `("first:last", color)` spans of `spy.util.colors_coordinates` (the last
    column is included) into the runs of the line which have a color. If spans overlap
    the later one wins, and adjacent runs of the same color are merged.
    """
    parsed = []
    for col_range, span_color in spans:
        first, last = col_range.split(":")
        parsed.append((int(first), int(last) + 1, span_color))
    chars = build_char_color_map(line, parsed)
    runs: list[Run] = []
    i = 0
    while i < len(chars):
        color = chars[i]
        if color is None:
            i += 1
            continue
        j = i + 1
        while j < len(chars) and chars[j] == color:
            j += 1
        runs.append((i, j, color))
        i = j
    return runs
