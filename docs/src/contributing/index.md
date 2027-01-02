---
title: Contributing
---

# Contributing to SPy

Thanks for helping improve SPy! There are many ways to contribute: trying SPy
and reporting issues, improving the documentation, adding tests or examples,
and working on the compiler itself.

## Talk to us

  - [Discord server](https://discord.gg/wRb29FGZpP)
  - Monthly community call, on the first Wednesday of the month at 17:30 CET
    ([Google calendar](https://calendar.app.google/5qMsCibGVH8kAkcs7)).
  - [Issues and pull requests](https://github.com/spylang/spy) on GitHub.
  - The [roadmap](https://github.com/spylang/spy/blob/main/ROADMAP.md) lists
    what we plan to work on.

## Contributing code

The contribution workflow (fork, branch, pre-commit hooks, pull request) is
described in
[CONTRIBUTING.md](https://github.com/spylang/spy/blob/main/CONTRIBUTING.md).

### Development setup

SPy needs Python dependencies (managed by pip, uv or Pixi) and a native
library, [bdw-gc](https://www.hboehm.info/gc/). The most up-to-date
requirements are in the
[tests workflow](https://github.com/spylang/spy/blob/main/.github/workflows/tests.yml).
Run all the commands below from the root of the repository, without an active
virtual environment.

To install bdw-gc yourself (the uv and pip methods):

  - Debian/Ubuntu: `sudo apt install libgc-dev`
  - macOS, with [Homebrew](https://brew.sh/): `brew install bdw-gc`

=== "uv"
    Prerequisite: bdw-gc (see above).

    ```bash
    uv sync
    . .venv/bin/activate
    ```
=== "pip"
    Prerequisites: Python >=3.13, pip >= 25.1 (for PEP 735 dependency groups) and
    bdw-gc (see above).

    ```bash
    python3 -m venv .venv
    . .venv/bin/activate
    pip install -e . --group dev
    ```
=== "Pixi"
    No prerequisite: [Pixi](https://pixi.sh) also installs bdw-gc.

    ```bash
    pixi run make-libspy
    pixi shell
    ```

    Other useful commands: `pixi run ruff-format`, `pixi run ruff-check`,
    `pixi run doc-serve`, `pixi run test-xdist`.

### Keeping your checkout up to date

After updating the code (`git pull`, `git switch`, ...), run:

```bash
uv sync
```

It updates the venv and rebuilds what is out of date in `libspy`. This is the
only command that most contributors need.

The two steps can also be done separately:

| To                                        | Run                                           |
|-------------------------------------------|-----------------------------------------------|
| update the venv and `libspy`              | `uv sync`                                     |
| update the venv, without building `libspy` | `SPY_SKIP_LIBSPY_BUILD=1 uv sync`            |
| build `libspy`, without updating the venv | `uv run --no-sync python -m spy.libspy.builder` |
| delete all the builds of `libspy`         | `uv run --no-sync python -m spy.libspy.builder --clean` |

Note that `uv run` syncs the venv first, and therefore also builds `libspy`,
unless `--no-sync` or `SPY_SKIP_LIBSPY_BUILD=1` is used. Skipping the build
leaves the existing builds of `libspy` untouched, even if they are out of date.

In an activated venv, `python -m spy.libspy.builder` can be run directly. It
accepts options to build only some variants, see `--help`.
`make -C spy/libspy` is just a shortcut for this command.

With pip, the equivalent of `uv sync` is `pip install -e . --group dev`. With
Pixi, use `pixi run make-libspy` to build `libspy`.

### Optional build dependencies

`spy build` compiles the generated C code to a native or WebAssembly binary.
Depending on the target:

  - **Native** (`--target native`): a system C compiler such as `gcc` or
    `clang` (`build-essential` on Debian/Ubuntu).
  - **Emscripten** (`--target emscripten`): the
    [Emscripten SDK](https://github.com/emscripten-core/emsdk), with the
    `latest` toolchain activated so that `emcc` is on your `PATH`.
  - **WASI** (`--target wasi`): uses [Zig](https://ziglang.org/), which is
    installed automatically with SPy.

The interpreter and `redshift` work without any of these.

### Running the tests

```bash
pytest
pytest -n auto -v -x
```

To understand how the compiler is organized, read
[The compilation pipeline](../explanation/compilation-pipeline.md).

## Contributing to the documentation

See [Contributing to the documentation](docs.md).
