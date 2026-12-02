---
title: Install
hide:
  - navigation
---

# Install SPy

/// note | Installation status
At the moment, the only supported way to install SPy is an editable install of
a Git checkout. Installing from a wheel, for example with
`uv tool install spylang --prerelease allow`, will soon be supported.
///

This page presents how to do this editable install with
[uv](https://docs.astral.sh/uv/).

## Prerequisites

You need:

  - [uv](https://docs.astral.sh/uv/getting-started/installation/), which also
    takes care of installing Python.
  - A C compiler: `build-essential` on Debian/Ubuntu, or the Xcode command line
    tools on macOS (`xcode-select --install`).
  - The [bdw-gc](https://www.hboehm.info/gc/) garbage collector (the
    Boehm-Demers-Weiser GC), which is not installed by uv:

    === "Debian/Ubuntu"

        ```bash
        sudo apt install libgc-dev
        ```

    === "macOS"

        With [Homebrew](https://brew.sh/):

        ```bash
        brew install bdw-gc
        ```

## Install from a Git checkout

```bash
git clone https://github.com/spylang/spy
cd spy
uv sync
. .venv/bin/activate
make -C spy/libspy
```

`make -C spy/libspy` builds `libspy`, the small C runtime library that every
SPy program is linked against.

/// note
The `make -C spy/libspy` step will soon not be needed anymore.
///

## Check the installation

```console
$ spy examples/hello.spy
Hello world!
```

You are ready for the [Getting started tutorial](tutorials/getting-started.md).

For the other installation methods (pip, Pixi) and the optional build
dependencies, see the
[development setup](contributing/index.md#development-setup).

## Shell completion (optional)

`spy` can complete commands, options and file names in your shell:

```console
$ spy self completion install   # writes the completion script into your shell config
$ spy self completion show      # prints it instead, e.g. to source it manually
```

Both take an optional `--shell` (`bash`, `zsh`, `fish`, `powershell`, `pwsh`);
without it, the current shell is detected. After `install`, restart your
terminal (or source your shell config) to activate the completion.

## Install the Jupyter kernel (optional)

SPy ships a [Jupyter](https://jupyter.org/) kernel, built on the same machinery
as the [REPL](howto/ispy.md): notebooks get SPy cells, with `%%module` cells
for declarations. The kernel needs the optional `jupyter` extra, which
provides `ipykernel`. With an editable checkout:

```bash
uv sync --extra jupyter
```

Installing the `spylang` package already puts a kernelspec in
`share/jupyter/kernels/spy` of the environment, whose `argv` starts with the
bare name `python`: that is enough when Jupyter runs in the same environment
as SPy. To register a kernelspec whose `argv` holds the absolute path of the
Python which runs `spy`, so that any Jupyter finds the right environment, run:

```console
$ spy self install-kernel
Installed kernelspec `spy` in /home/me/.local/share/jupyter/kernels/spy
  argv[0] = /home/me/spy/.venv/bin/python
```

The resulting `kernel.json` is:

```json
{
  "argv": ["/home/me/spy/.venv/bin/python", "-m", "spy.kernel", "-f", "{connection_file}"],
  "display_name": "SPy",
  "language": "spy"
}
```

By default `spy self install-kernel` installs for the current user and replaces
an existing kernelspec of the same name. The options choose another place or
name (only one of `--sys-prefix`, `--prefix` and `--system` can be given).

See `spy self install-kernel --help` and the [CLI reference](reference/cli.md)
for the details.
