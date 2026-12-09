---
title: Contributing to the documentation
---

# Contributing to the documentation

This documentation follows the [Diátaxis](https://diataxis.fr/) framework, which
splits documentation into four kinds of pages. Before writing a page, decide
which one it is:

| Kind | Directory | Purpose |
|------|-----------|---------|
| Tutorial | `docs/src/tutorials/` | A lesson that takes a beginner by the hand and ends with something that works. |
| How-to guide | `docs/src/howto/` | Steps to solve a specific problem, for someone who already knows the basics. |
| Reference | `docs/src/reference/` | Accurate, complete, neutral description of the language and tools. |
| Explanation | `docs/src/explanation/` | Background, design rationale and discussion. |

AI-generated pages are allowed but must start with the "AI-generated document"
admonition (see `docs/src/explanation/llwasm.md`) and be reviewed by a human
before being committed.

The example pages under `examples/` are generated from the `.spy` files in the
`examples/` directory at the root of the repository: edit those files, not the
generated pages.

Some texts and snippets are generated from the code at build time, to avoid
copy/pasting them (the help strings of `ispy` and `spdb`, the default prelude of
`ispy`...). They are written into `docs/generated/` by
[`docs/gen_doc_snippets.py`](https://github.com/spylang/spy/blob/main/docs/gen_doc_snippets.py)
and included in the pages with `--8<-- "docs/generated/NAME"`. To add one, write
a function returning its text and register it in `SNIPPETS` in that script.

## Setup and workflow

To set up your machine to build and contribute to SPy, see [Contributing to SPy](index.md).

/// note | Cloning the Repo
The first two steps below (forking and cloning the repo) are the same as for the steps for contributing to SPy's source code. You do not need a separate fork and clone for documentation.
///

First, fork [the  SPy repo](https://github.com/spylang/spy), go to the project repo page and use the Fork button. This will create a copy of the repo, under your username (e.,g. `https://github.com/yourghname/spy`). (For more details on how to fork a repository see [this guide](https://help.github.com/articles/fork-a-repo/).

Next, clone the repo to your machine:

  ```bash
  git clone git@github.com:your-user-name/spy.git
  cd spy
  ```

Create a virtual environment for your project, and install SPy and the docs-specific
dependencies. Any package installer and virtual environment will work, but `uv` is
preferred as it's the one tested in CI. Here are a couple of options:

=== "uv"
    ```bash
    uv sync --group docs --locked
    uv run make -C spy/libspy
    # the SPy kernel must be registered
    uv run spy self install-kernel --sys-prefix
    ```
=== "pip"
    ```bash
    python -m venv .venv
    source ./.venv/bin/activate # or similar for your flavor of shell
    python -m pip install pip --update
    python -m pip install . --group docs
    make -C spy/libspy
    spy self install-kernel --sys-prefix
    ```

Build a copy of the docs locally, and start a live server to view the current state of the docs:

=== "uv"
    ```bash
    uv run mkdocs serve
    # open http://localhost:8000/mylocalcopy in a browser
    ```
=== "pip"
    ```bash
    # with the virtual environment active
    mkdocs serve
    # open http://localhost:8000/mylocalcopy in a browser
    ```

/// tip | Updating Docs
Some changes - like adding or moving files, or changes to configuration in `mkdocs.yml`, will not be visible immediately in the server preview. To see them, stop the server (ctl/cmd + c) and restart the live server using the commands above.
///

Create a new git branch to make changes on:

  ```bash
  git checkout -b feature/your-change
  ```

At this point, you're ready to start writing and editing your contributions!

/// note | Documentation Tools
SPy uses [mkdocs](https://www.mkdocs.org/) as its documentation builder with the [material for mkdocs theme](https://squidfunk.github.io/mkdocs-material/), and [mike](https://github.com/jimporter/mike) to manage docs versioning. See their pages for additional information on formatting and options.

mkdocs' liveserver is more fully-featured than mike's, and is recommended for document previews. To view the versioned documents as they will be deployed, run `mike deploy testdocs && mike serve`, then load localhost:8000/testdocs.
///

Once you're happy with your changes, add them to your git branch and push them to GitHub.

```bash
  git add -A
  git commit -m "Describe your change"
  git push origin feature/your-change
```

Finally, open a Pull Request on the [SPy GitHub page](https://github.com/spylang/spy).

Once the pull request is open, a preview build of the documentation site with your changes will be generated automatically. Click on the generated link that appears in a comment on your PR, and give your documentation one final review to ensure everything still looks correct after it's been built in CI.

## Pages written as notebooks

Some pages, like [SPy in Jupyter notebooks](../howto/jupyter.md), are
[MyST Markdown notebooks](https://jupytext.readthedocs.io/en/latest/formats-markdown.html#myst-markdown):
plain `.md` files, versioned like any other page, whose code cells are executed
when the docs are built. The page then shows the code and its real output, and
a cell which raises an error makes the build fail.

A page is a notebook when its front matter has a `jupytext` key and the
`kernelspec` to run it with: copy the front matter of `howto/jupyter.md`. Cells
are written as `{code-cell}` blocks:

````markdown
```{code-cell}
%%module
def square(x: i32) -> i32:
    return x * x
```
````

The markdown between the cells is ordinary page markdown, so admonitions, tabs
and the other extensions work there. With the jupytext extension, JupyterLab
can open the same file as a notebook.

The pages are rendered by [`docs/notebook_pages.py`](https://github.com/spylang/spy/blob/main/docs/notebook_pages.py).
