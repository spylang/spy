---
jupytext:
  text_representation:
    extension: .md
    format_name: myst
kernelspec:
  display_name: SPy
  language: spy
  name: spy
title: SPy in Jupyter notebooks
---

# SPy in Jupyter notebooks

This page is itself a notebook: its code cells are executed when the docs are
built, and the outputs below are the real ones. Before you start,
[install the Jupyter kernel](../install.md#install-the-jupyter-kernel-optional).

A notebook has the same two scopes as the [SPy REPL](ispy.md): a *module scope*
for declarations (imports, `def`, `class`, globals) and a *main scope* for
statements. Cells starting with `%%module` go to the module scope; every other
cell runs in the main scope.

## Declare functions with `%%module`

A `%%module` cell is checked and appended to the module, but nothing runs yet:

```{code-cell}
%%module
def square(x: i32) -> i32:
    return x * x
```

Consecutive `%%module` cells accumulate, so you can build the module step by
step:

```{code-cell}
%%module
def cube(x: i32) -> i32:
    return x * square(x)
```

## Run code in the main scope

The first cell which is not a `%%module` cell freezes the module and switches
to the main scope. What you type there runs immediately, as the body of a
hidden function, so variables stay alive from one cell to the next:

```{code-cell}
x = 3
print(square(x), cube(x))
```

The value of the last expression of a cell is displayed, as in Python:

```{code-cell}
x + 1
```

## Start over with `%reset`

Once the module is frozen, a `%%module` cell is an error. To declare something
else, for example to show a second example in the same notebook, run `%reset`:
it forgets everything and restarts in the module scope.

```{code-cell}
%reset
```

```{code-cell}
%%module
def greet(name: str) -> None:
    print("Hello", name)
```

```{code-cell}
greet("SPy")
```

The other commands of the REPL, such as `%load FILE`, are described in
[The SPy REPL](ispy.md#commands-and-shortcuts).
