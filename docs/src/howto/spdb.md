---
title: Debugging with spdb
---

`spdb` is the debugger of SPy: a `pdb`-like interactive command loop which
works on a recorded traceback. It reuses the pieces of the REPL (see
[The SPy REPL (ispy)](ispy.md)) and is entered:

- by calling [`breakpoint()`](../reference/python_builtins.md) in SPy code;
- in post-mortem mode, on the traceback of an unhandled error, e.g. with
  `spy --spdb FILE`.

## A session example

Given `demo.spy`:

```python
def factorial(n: i32) -> i32:
    res = 1
    for i in range(1, n + 1):
        res = res * i
    breakpoint()
    return res

def main() -> None:
    print(factorial(5))
```

```console
$ spy demo.spy
--- entering applevel debugger ---
   [1] demo::factorial at demo.spy:5
    |     breakpoint()
    |     |__________|
Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
(spdb🥸) p n
type: i32
5
(spdb🥸) p res
type: i32
120
(spdb🥸) where
   [0] demo::main at demo.spy:9
    |     print(factorial(5))
    |           |__________|
*  [1] demo::factorial at demo.spy:5
    |     breakpoint()
    |     |__________|
(spdb🥸) ll
   1     def factorial(n: i32) -> i32:
   2         res = 1
   3         for i in range(1, n + 1):
   4             res = res * i
   5  ->     breakpoint()
   6         return res
(spdb🥸) continue
120
```

## Commands

| Command | Aliases | Effect |
| --- | --- | --- |
| `continue` | `c`, `cont` | leave the debugger and continue |
| `quit` | `q` | quit the debugger and abort the program |
| `where` | `w`, `bt` | print the stack trace |
| `up [COUNT]` | `u` | select an older frame |
| `down [COUNT]` | `d` | select a newer frame |
| `longlist` | `l`, `ll`, `list` | show the whole source of the function |
| `print EXPR` | `p` | evaluate an expression, never a statement |
| `help [COMMAND]` | `h` | list the commands, or describe one |

A variable wins over a command of the same name: with a local variable `c`,
typing `c` shows the variable. Every command and every alias also works with a
`%` prefix (`%list`, `%l`, `%c`), which can never be taken for a variable.

Anything else is SPy code, run in the selected frame: an expression shows its
value and type.

The output of `help`, taken from spdb itself:

```text
--8<-- "docs/generated/spdb_help.txt"
```

The output of `help COMMAND` for each command:

```text
--8<-- "docs/generated/spdb_command_help.txt"
```

## Shortcuts

| Input | Effect |
| --- | --- |
| `?name` (or `name?`) | describe a variable, a function or a module |
| `!command` | run `command` in a shell and print its output |
| Tab | complete a command, a name or an attribute chain (`math.sq` gives `math.sqrt`) |

The arrow keys navigate the history of previous inputs, saved in
`~/.spdb_history` between sessions.
