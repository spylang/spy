"""
mkdocs hook: use MyST Markdown notebooks (Jupytext) as documentation pages.

A page is a notebook when its front matter has a `jupytext` key, as in
docs/src/howto/jupyter.md:

    ---
    jupytext:
      text_representation:
        extension: .md
        format_name: myst
    kernelspec:
      display_name: SPy
      language: spy
      name: spy
    ---

Such a file is a normal text file, versioned like any other page, and it can
also be opened as a notebook in JupyterLab (with the jupytext extension). At
build time this hook reads it with jupytext, executes it with the kernel named
in `kernelspec` and replaces the markdown of the page by:

  - the markdown cells, unchanged: all the markdown extensions of the docs
    (admonitions, tabs, snippets...) keep working in them;
  - the code cells, as fenced code blocks (class `nb-input`);
  - the outputs of each code cell, as a `text` block (class `nb-output`) just
    after it. The two classes are styled in src/assets/notebook.css, so that an
    output is not mistaken for code the reader could type.

The pages are executed on every build, so a notebook which raises an error
makes the build fail: the code shown in the docs is always code which runs.
This needs the SPy kernel to be registered (`spy self install-kernel --sys-prefix`)
and libspy to be built (`make -C spy/libspy`).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# Maximum time (in seconds) given to the execution of one cell.
CELL_TIMEOUT = 120


def _fence(text: str, info: str = "") -> str:
    """Wrap `text` in a fenced code block that `text` cannot close early."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{info}\n{text.rstrip(chr(10))}\n{ticks}\n"


def _output_text(output: Any) -> str | None:
    """The text shown for one output of a code cell."""
    if output.output_type == "stream":
        text = output.text
    elif output.output_type in ("execute_result", "display_data"):
        text = output.data.get("text/plain")
    else:
        return None
    if text is None:
        return None
    return ANSI_ESCAPE.sub("", text)


def _render(nb: Any) -> str:
    parts = []
    for cell in nb.cells:
        if cell.cell_type == "markdown":
            parts.append(cell.source + "\n")
        elif cell.cell_type == "code":
            parts.append(_fence(cell.source, "python {.nb-input}"))
            texts = [_output_text(out) for out in cell.outputs]
            output = "".join(t for t in texts if t)
            if output.strip():
                parts.append(_fence(output, "text {.nb-output}"))
    return "\n".join(parts)


def _execute(path: Path) -> Any:
    import jupytext
    from nbclient import NotebookClient

    nb = jupytext.read(path)
    # run from the directory of the notebook, so that relative paths (e.g. for
    # `%load`) behave as they would when the notebook is opened in Jupyter
    client = NotebookClient(
        nb,
        timeout=CELL_TIMEOUT,
        allow_errors=False,
        resources={"metadata": {"path": str(path.parent)}},
    )
    client.execute()
    return nb


def on_page_markdown(markdown: str, page: Any, config: Any, files: Any) -> str:
    """mkdocs hook entry point: replace a notebook by its executed rendering."""
    if "jupytext" not in page.meta:
        return markdown
    return _render(_execute(Path(page.file.abs_src_path)))
