import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

from spy.textbuilder import Color


@dataclass(frozen=True)
class TokenRegex:
    regex: re.Pattern[str]
    colors: list[str]  # colors[i] is the color of the i-th pattern


def compile_patterns(*patterns: tuple[str, str]) -> TokenRegex:
    """
    Compile a list of (regex_pattern, color_name) tuples into a single regex, so
    that we scan the text once, from left to right: at each position the first pattern
    which matches wins, and the scan goes on after the end of the token. In this way the
    text inside a comment or a string is never looked at, e.g. a triple quote inside a
    comment does not start a string.
    """
    regex = "|".join(f"(?P<p{i}>{pattern})" for i, (pattern, _) in enumerate(patterns))
    return TokenRegex(re.compile(regex, re.MULTILINE), [color for _, color in patterns])


# Token patterns for SPy code (Python-like syntax with FQN support). Order matters for
# precedence. Color names must match ColorFormatter attributes
SPY_RE = compile_patterns(
    # Comments
    (r"#[^\n]*", "teal"),
    # Strings (triple-quoted first, then single/double)
    (r'"""(?:[^\\"]|\\.|"(?!""))*"""', "green"),
    (r"'''(?:[^\\']|\\.|'(?!''))*'''", "green"),
    (r'"(?:[^\\"\n]|\\.)*"', "green"),
    (r"'(?:[^\\'\n]|\\.)*'", "green"),
    # Fully qualified names in backticks
    (r"`[^`]+`", "fuchsia"),
    # Keywords
    (
        r"\b(?:def|class|if|elif|else|for|while|return|import|from|as|"
        r"pass|break|continue|try|except|finally|raise|with|assert|"
        r"lambda|yield|global|nonlocal|True|False|None|and|or|not|in|is)\b",
        "blue",
    ),
    # Built-in types
    (
        r"\b(?:int|str|float|bool|list|dict|tuple|set|i32|i64|f64|dynamic|void)\b",
        "fuchsia",
    ),
    # Numbers
    (r"\b\d+\.?\d*(?:[eE][+-]?\d+)?\b", "yellow"),
    # Function/method calls (identifier followed by parenthesis)
    (r"\b([a-zA-Z_]\w*)(?=\s*\()", "default"),
)


# Token patterns for C code. Order matters for precedence. Color names must match
# ColorFormatter attributes
C_RE = compile_patterns(
    # Comments (single-line and multi-line)
    (r"//[^\n]*", "teal"),
    (r"/\*(?:[^*]|\*(?!/))*\*/", "teal"),
    # Strings
    (r'"(?:[^\\"\n]|\\.)*"', "green"),
    (r"'(?:[^\\'\n]|\\.)*'", "green"),
    # Preprocessor directives
    (
        r"^\s*#\s*(?:include|define|ifdef|ifndef|endif|if|else|elif|pragma|undef)\b[^\n]*",
        "turquoise",
    ),
    # Keywords
    (
        r"\b(?:auto|break|case|char|const|continue|default|do|double|else|enum|extern|"
        r"float|for|goto|if|inline|int|long|register|restrict|return|short|signed|"
        r"sizeof|static|struct|switch|typedef|union|unsigned|void|volatile|while|"
        r"_Bool|_Complex|_Imaginary)\b",
        "blue",
    ),
    # Built-in types and common type names
    (
        r"\b(?:int8_t|int16_t|int32_t|int64_t|uint8_t|uint16_t|uint32_t|uint64_t|"
        r"size_t|ssize_t|ptrdiff_t|intptr_t|uintptr_t|FILE|bool|true|false|NULL)\b",
        "fuchsia",
    ),
    # Numbers (hex, octal, decimal, float)
    (r"\b0[xX][0-9a-fA-F]+[uUlL]*\b", "yellow"),
    (r"\b0[0-7]+[uUlL]*\b", "yellow"),
    (r"\b\d+\.?\d*(?:[eE][+-]?\d+)?[fFlL]*\b", "yellow"),
    # Function calls
    (r"\b([a-zA-Z_]\w*)(?=\s*\()", "default"),
)


def highlight_src(lang: Literal["C", "spy"], code: str) -> str:
    """
    Simple regexp-based syntax highlighter for C and SPy code.
    Returns the code with ANSI color codes applied.
    """
    if lang == "spy":
        return _highlight_text(code, SPY_RE)
    else:
        return _highlight_text(code, C_RE)


def _highlight_text(code: str, token_re: TokenRegex) -> str:
    """
    Apply syntax highlighting to `code` according to `token_re`

    Each line of the result is self-contained: a token which spans many lines gets
    its color closed at the end of each line and opened again on the next one. This
    makes it possible to do `result.split("\n")` and print each line individually.
    """
    result = []
    pos = 0
    for match in token_re.regex.finditer(code):
        assert match.lastgroup is not None
        color = token_re.colors[int(match.lastgroup[1:])]
        result.append(code[pos : match.start()])
        result.append(_color_lines(color, match.group()))
        pos = match.end()
    result.append(code[pos:])
    return "".join(result)


def _color_lines(color: str, text: str) -> str:
    """
    Color `text`, one line at a time. Empty lines are left alone.
    """
    return "\n".join(
        Color.set(color, line) if line else line for line in text.split("\n")
    )


def detect_language(filename: str) -> Literal["C", "spy"]:
    """
    Auto-detect language from file extension.
    """
    path = Path(filename)
    ext = path.suffix.lower()
    if ext in [".c", ".h"]:
        return "C"
    else:
        return "spy"


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Simple syntax highlighter for C and SPy code"
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Source file to highlight (reads from stdin if not provided)",
    )
    parser.add_argument(
        "-l",
        "--lang",
        choices=["C", "spy"],
        help="Language to use for highlighting (auto-detected from file extension if not provided)",
    )

    args = parser.parse_args()

    # Determine language
    if args.lang:
        lang = args.lang
    elif args.file:
        lang = detect_language(args.file)
    else:
        # Default to spy for stdin
        lang = "spy"

    # Read input
    if args.file:
        with open(args.file) as f:
            code = f.read()
    else:
        code = sys.stdin.read()

    # Highlight and print
    print(highlight_src(lang, code), end="")
