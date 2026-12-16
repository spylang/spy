import re
import textwrap
from typing import Optional

from spy.highlight import highlight_src
from spy.textbuilder import ANSI_ESCAPE, ColorFormatter, decolorize


def ansi_to_readable(
    s: str, color_map: Optional[dict[str, Optional[str]]] = None
) -> str:
    """
    Replace the ANSI sequences with a readable tag: `Color.set("green", "x")` becomes
    "[green]x[/]". The sequences which we don't know are removed.

    `color_map` renames the tags or hides them: `{"bg_red": "R", "black": None}` turns
    `[bg_red]` into `[R]` and removes `[black]`. The reset is called "/".
    """
    renames: dict[str, Optional[str]] = color_map or {}

    def repl(match: re.Match[str]) -> str:
        name = ANSI_NAMES.get(match.group(0))
        if name is None:
            return ""
        name = renames.get(name, name)
        return "" if name is None else f"[{name}]"

    return ANSI_ESCAPE.sub(repl, s)


def _ansi_names() -> dict[str, str]:
    names = {}
    for name, code in vars(ColorFormatter).items():
        # "default" has the same code of the reset: let the reset win
        if isinstance(code, str) and not name.startswith("_") and name != "default":
            names[f"\x1b[{code}m"] = name
    names["\x1b[00m"] = "/"
    # the colors of `spy colorize`
    names["\x1b[48;5;174m"] = "bg_red"  # 256-color: light pink
    names["\x1b[48;5;110m"] = "bg_blue"  # 256-color: light steel blue
    names["\x1b[0m"] = "/"
    return names


# The name of the ANSI sequences which `ansi_to_readable` knows: the ones of
# `ColorFormatter` and the ones of `spy colorize`
ANSI_NAMES = _ansi_names()


def hl(lang: str, code: str) -> str:
    out = highlight_src(lang, code)  # type: ignore[arg-type]
    return ansi_to_readable(out)


def dedent(s: str) -> str:
    return textwrap.dedent(s).strip("\n")


class TestHighlight:
    def test_single_line(self) -> None:
        assert (
            hl("spy", "return 42  # hi")
            == "[blue]return[/] [yellow]42[/]  [teal]# hi[/]"
        )

    def test_multiline_string(self) -> None:
        code = 'x = """abc # c\n    def y 42\n"""\nz = 1'
        expected = """
        x = [green]\"\"\"abc # c[/]
        [green]    def y 42[/]
        [green]\"\"\"[/]
        z = [yellow]1[/]
        """
        assert hl("spy", code) == dedent(expected)

    def test_code_after_the_closing_quotes(self) -> None:
        code = 's = """a\nb""".strip()  # real comment'
        expected = """
        s = [green]\"\"\"a[/]
        [green]b\"\"\"[/].[/]strip[/]()  [teal]# real comment[/]
        """
        assert hl("spy", code) == dedent(expected)

    def test_blank_line_inside_a_string(self) -> None:
        code = '"""a\n\nb"""'
        expected = """
        [green]\"\"\"a[/]

        [green]b\"\"\"[/]
        """
        assert hl("spy", code) == dedent(expected)

    def test_triple_quote_inside_a_comment_and_fstring(self) -> None:
        code = '# not """ a string\nx = f"""{a}\ndef"""'
        expected = """
        [teal]# not \"\"\" a string[/]
        x = f[green]\"\"\"{a}[/]
        [green]def\"\"\"[/]
        """
        assert hl("spy", code) == dedent(expected)

    def test_unterminated_string(self) -> None:
        code = 'x = """abc\ndef y'
        assert decolorize(highlight_src("spy", code)) == code

    def test_multiline_c_comment(self) -> None:
        code = "/* if 42\n   while */ int x;"
        expected = """
        [teal]/* if 42[/]
        [teal]   while */[/] [blue]int[/] x;
        """
        assert hl("C", code) == dedent(expected)

    def test_lines_are_independent(self) -> None:
        code = 'a = 1\ns = """x\ny"""\n\nb = 2\n'
        out = highlight_src("spy", code)
        assert len(out.split("\n")) == len(code.split("\n"))
        assert decolorize(out) == code
