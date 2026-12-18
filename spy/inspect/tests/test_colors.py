from spy.inspect.colors import COLORIZE_BG, COLORIZE_FG, color_runs
from spy.inspect.palette import contrast


class TestColors:
    def test_color_runs(self) -> None:
        #         0123456789
        line = "    T = get_T()"
        # the ranges of `colors_coordinates` include the last column
        assert color_runs(line, [("4:14", "blue")]) == [(4, 15, "blue")]
        # the later span wins, and runs of the same color are merged
        spans = [("0:9", "blue"), ("4:6", "red"), ("7:9", "blue")]
        assert color_runs("0123456789", spans) == [
            (0, 4, "blue"),
            (4, 7, "red"),
            (7, 10, "blue"),
        ]
        # a span can go past the end of the line
        assert color_runs("abc", [("1:20", "red")]) == [(1, 3, "red")]
        assert color_runs("abc", []) == []

    def test_colors_of_spy_colorize(self) -> None:
        # 256-color palette entries 174 and 110, which `spy colorize` uses
        assert COLORIZE_BG == {"red": "#d78787", "blue": "#87afd7"}
        for bg in COLORIZE_BG.values():
            assert contrast(COLORIZE_FG, bg) >= 7
