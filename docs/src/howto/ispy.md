---
title: The SPy REPL (ispy)
---

`ispy` is the SPy REPL (read-eval-print loop): an interactive session where you
type SPy code and see the result immediately. The same command is also
available as `spy repl`.

The SPy REPL is different from the Python or IPython REPL because a SPy module
is not a sequence of statements executed in a single global namespace: its top
level only accepts declarations (imports, `def`, `class` and global
assignments), its imports are resolved before anything runs, a module cannot
be redefined, and module globals are `const` by default. For this reason, a session has two
scopes: a *module scope*, where you type declarations, and a *main scope*,
where statements run immediately as locals of a hidden function.

## Starting a session

| Command | Starts in | Prelude at start |
| --- | --- | --- |
| `ispy` | module scope | the default prelude |
| `ispy FILE` | main scope | the default prelude, then `FILE`, frozen |
| `ispy -m FILE` (`--module-scope`) | module scope | the default prelude, then `FILE` |
| `ispy -x FILE [ARGS...]` | main scope | like `ispy FILE`, after running `main` |
| `spy -i FILE [ARGS...]` | main scope | same as `ispy -x FILE [ARGS...]` |

With `-x`, the function `main` of `FILE` runs first and the session starts in
its live frame: the local variables of `main` are available at the prompt, as
in a debugger after a post-mortem (see [Debugging with spdb](spdb.md)). If
`main` raises, the error is printed and the session still starts in its
frame. Everything after `FILE` is passed to `main`, as for `spy FILE`.

## Module scope and main scope

A session starts in module scope and moves to main scope once. There is no way
back, except `%reset`.

| Mode | Prompt | What you can type | What happens |
| --- | --- | --- | --- |
| module scope | `module>>>` | imports, `def`, `class`, globals | the input is checked, then appended to the prelude |
| main scope | `>>>` | statements and expressions | the input runs in the live frame of the repl main |

The *prelude* is the module-scope source code of the session: it is imported
once, as a normal module, and then frozen by `%main`. In module scope nothing
runs: each input is parsed and scope-analyzed together with the prelude.

In main scope, the REPL creates an empty function, the *repl main*, and keeps
its frame alive for the whole session: what you type is the body of that
function, so `x = 3` creates a local variable of the repl main which stays
alive.

Example session:

```console
$ ispy
Module scope (`module>>>`): declarations only, nothing runs yet. `%main` switches to main scope, `%help` for more.
module>>> from math import sqrt
module>>> def square(x: i32) -> i32:
...     return x * x
...
module>>> %main
>>> x = 3
>>> square(x) + 1
10
>>> ?square
def square(i32) -> i32
repl::square
>>> exit
```

In main scope, a `def` defines a closure, exactly as a `def` inside a
function.

## Commands and shortcuts

Lines starting with `%` are commands of the REPL, not SPy code:

| Command | Where | Effect |
| --- | --- | --- |
| `%main` | module scope | freeze the prelude and switch to main scope |
| `%load FILE` | module scope | check `FILE` and append its content to the prelude |
| `%reset` | any | forget everything and restart in module scope with the default prelude |

Three other shortcuts work in both scopes:

| Input | Effect |
| --- | --- |
| `?name` (or `name?`) | print help about `name` (signature, type, docstring) |
| `!command` | run `command` in a shell and print its output |
| Tab | complete a name or an attribute chain (`math.sq` gives `math.sqrt`) |

Completion and `?` help never have side effects: only plain names and
attribute chains are evaluated, never calls. The arrow keys navigate the
history of previous inputs, saved in `~/.ispy_history` between sessions.
`exit`, `quit` (or Ctrl-D) leave the REPL.

The output of `%help`, taken from the REPL itself:

```text
--8<-- "docs/generated/ispy_help.txt"
```

The output of `%help COMMAND` for each command:

```text
--8<-- "docs/generated/ispy_command_help.txt"
```

## The default prelude

Every session starts with a few imports that SPy code commonly needs:

```python
from __spy__ import COLOR, as_red, interp_list, interp_dict, interp_tuple
```

## SPy in Jupyter

SPy also ships a Jupyter kernel built on the same session machinery, with
cells instead of prompts: see
[Install the Jupyter kernel](../install.md#install-the-jupyter-kernel-optional)
and [SPy in Jupyter notebooks](jupyter.md).
