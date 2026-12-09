"""
mkdocs hook: generate texts and code snippets of the docs at build time.

The pages include them with pymdownx.snippets, e.g.:

    ```text
    --8<-- "docs/generated/ispy_help.txt"
    ```

so that the documentation always shows the real values, taken
programmatically from the code (the help strings of ispy and spdb, the default
prelude of ispy...), instead of a copy which could drift out of sync.

To add a snippet: write a function returning its text, and add it to SNIPPETS.

The files are written into docs/generated/ (gitignored, outside docs_dir so
they are not built as pages) on every build, before the pages are read:

  - ispy_help.txt:           the output of `%help`
  - ispy_command_help.txt:   the output of `%help COMMAND` for each command
  - ispy_prelude.spy:        the default prelude of ispy (`DEFAULT_PRELUDE`)
  - spdb_help.txt:           the output of `help`
  - spdb_command_help.txt:   the output of `help COMMAND` for each command
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Callable

DOCS_DIR = Path(__file__).resolve().parent  # .../docs
REPO_ROOT = DOCS_DIR.parent  # .../
GENERATED_DIR = DOCS_DIR / "generated"

# The sources of the snippets: watch them in `mkdocs serve`, so that
# editing them rebuilds the docs even though they live outside docs_dir.
WATCHED_SOURCES = [
    REPO_ROOT / "spy" / "repl.py",
    REPO_ROOT / "spy" / "vm" / "debugger" / "spdb.py",
]


def ispy_help() -> str:
    """The output of `%help` in the REPL."""
    from spy.repl import run_repl_help

    out = io.StringIO()
    run_repl_help("", out=out)
    return out.getvalue()


def ispy_command_help() -> str:
    """The output of `%help COMMAND` for each REPL command."""
    from spy.repl import REPL_COMMANDS, run_repl_help

    parts = []
    for name, _, _ in REPL_COMMANDS:
        out = io.StringIO()
        run_repl_help(name.lstrip("%"), out=out)
        parts.append(out.getvalue().rstrip("\n"))
    return "\n\n".join(parts) + "\n"


def ispy_prelude() -> str:
    """The default prelude of ispy: the module-scope source of a new session."""
    from spy.repl import DEFAULT_PRELUDE

    return DEFAULT_PRELUDE


def _bare_spdb() -> Any:
    # do_help/print_command_help only use `stdout` and the class itself:
    # bypass __init__, which would require a vm and a traceback
    from spy.vm.debugger.spdb import SPdb

    return SPdb.__new__(SPdb)


def spdb_help() -> str:
    """The output of `help` (the list of commands) in spdb."""
    spdb = _bare_spdb()
    out = io.StringIO()
    spdb.stdout = out
    spdb.do_help("")
    return out.getvalue()


def spdb_command_help() -> str:
    """The output of `help COMMAND` for each spdb command."""
    spdb = _bare_spdb()
    parts = []
    for canonical, _, _ in spdb.command_groups():
        out = io.StringIO()
        spdb.stdout = out
        spdb.print_command_help(canonical)
        parts.append(out.getvalue().rstrip("\n"))
    return "\n\n".join(parts) + "\n"


# file name in docs/generated/ -> function returning its content
SNIPPETS: dict[str, Callable[[], str]] = {
    "ispy_help.txt": ispy_help,
    "ispy_command_help.txt": ispy_command_help,
    "ispy_prelude.spy": ispy_prelude,
    "spdb_help.txt": spdb_help,
    "spdb_command_help.txt": spdb_command_help,
}


def _generate() -> None:
    GENERATED_DIR.mkdir(exist_ok=True)
    for name, func in SNIPPETS.items():
        (GENERATED_DIR / name).write_text(func())


def on_config(config, **kwargs):
    """Make the snippets path independent of the current directory.

    `pymdownx.snippets` resolves a relative `base_path` from the current
    working directory, not from mkdocs.yml: `['..']` only worked when mkdocs
    was run from docs/, and from the repo root (as in the CI) the snippets
    silently came out empty.
    """
    snippets = config["mdx_configs"].setdefault("pymdownx.snippets", {})
    snippets["base_path"] = [str(REPO_ROOT)]
    return config


def on_pre_build(config, **kwargs):
    """mkdocs hook entry point: regenerate the snippets before each build."""
    _generate()


def on_serve(server, config, builder, **kwargs):
    for path in WATCHED_SOURCES:
        server.watch(str(path), builder)
    return server


if __name__ == "__main__":
    # Handy for manual testing: `python docs/gen_doc_snippets.py`.
    _generate()
    for path in sorted(GENERATED_DIR.glob("*")):
        print(f"wrote {path}")
