---
title: Inspect the compiler output
---

# Inspect the compiler output

Use this guide to inspect how the compiler transforms and lower the source code of your
program across the pipeline.

Under the hood, the compiler represents the code in AST form.  Each phase transforms the
AST into a lower-level form which is closer to the final executable: this work is called
*lowering*.

The *SPy backend* is responsible to transform the AST back into Python-like source
code. The goal of the SPy backend is not to produce something which is executable, but
to produce something which is human readable.

By default, the SPy backend emits *pretty* code. In this context "pretty" means that
some constructs are shown in their higher-level form and their low-level form is hidden,
for better readability.

There are many *pretty print rules*, which you can control by using the `--pretty`
option.  It works with the commands that print SPy code: `spy redshift` and
`spy astcompile`. The examples use `spy redshift`.

## See the output of a compiler phase

Save this program as `calc.spy`:

```py
def calc(a: i32, b: i32) -> i32:
    var x = a + b
    x = x * 2
    return x

def main() -> None:
    print(calc(1, 2))
```

Run `spy redshift` (or `spy rs`) to print the code after redshift:

```console
$ spy rs calc.spy
def calc(a: i32, b: i32) -> i32:
    x$0: i32 = a$0 + b$0
    x$0 = x$0 * 2
    return x$0

def main() -> None:
    `_print::println[i32]`(`calc::calc`(1, 2))
```

By default the output is *pretty*: it looks as much as possible like the source
code. The compiler works on a lower-level form, and the printer hides some of the
differences. For example, `a$0 + b$0` is really a call to the function
`operator::i32_add`.

## Show more detail

Use `--pretty` to turn the pretty form off for some rules. For example, `no-op` shows
the operators as calls to the functions that implement them:

```console
$ spy rs --pretty=no-op calc.spy
def calc(a: i32, b: i32) -> i32:
    x$0: i32 = `operator::i32_add`(a$0, b$0)
    x$0 = `operator::i32_mul`(x$0, 2)
    return x$0

def main() -> None:
    `_print::println[i32]`(`calc::calc`(1, 2))
```

Another example is `no-name`, which shows the AST node that the compiler uses to read a
local variable:

```console
$ spy rs --pretty=no-name calc.spy
def calc(a: i32, b: i32) -> i32:
    x$0: i32 = LocalDirect(a$0) + LocalDirect(b$0)
    x$0 = LocalDirect(x$0) * 2
    return LocalDirect(x$0)

def main() -> None:
    `_print::println[i32]`(`calc::calc`(1, 2))
```

To turn off every rule, use `-P0`. This is the same as `--pretty=none`. See [Use pretty levels](#use-pretty-levels).

## The rules

Use `spy rs --pretty=help` to print the list of rules. These are the rules at the moment:

| Rule           | Pretty form    | Raw form                          |
|----------------|----------------|-----------------------------------|
| `name`         | `x`            | `LocalDirect(x)`                  |
| `assign`       | `x = v`        | `AssignLocal(x := v)`             |
| `poison`       | the source text of the wrong expression | `PoisonExpr(...)` |
| `fqn`          | `i32`          | `` `builtins::i32` ``             |
| `op`           | `a + b`        | `` `operator::i32_add`(a, b) ``   |
| `raise`        | `raise E(...)` | a call to `` `operator::raise` `` |
| `inlined-call` | `f(x)`         | inlined body                      |
| `metafunc`     | `print(x)`     | `` `_print::println[i32]`(x) ``   |
| `for`          | `for i in X:`  | the desugared `while` loop        |
| `aug`          | `x += v`       | `x = x + v`                       |
| `list`         | `[a, b, c]`    | `__spy__::list_literal(a, b, c)`  |
| `dict`         | `{a: b}`       | `__spy__::dict_literal(a, b)`     |
| `tuple`        | `(a, b)`       | `` `tuple[...]::__make__`(a, b) `` |
| `fstring`      | `f"a {x}"`     | `__spy__::fstring(...)`           |

`--full-fqn` is a short form of `--pretty=no-fqn`.

## Combine the rules

The value of `--pretty` is a comma-separated list. The compiler applies the items from left to right. It starts with every rule turned on. These are the items:

  - `RULE`: turn the rule on.
  - `no-RULE`: turn the rule off.
  - `all`: turn every rule on.
  - `none`: turn every rule off.

Some examples:

  - `--pretty=no-fqn,no-name`: turn off `fqn` and `name`, and keep the other rules on.
  - `--pretty=none,op`: turn on only `op`.

You can also repeat the option: `--pretty=no-fqn --pretty=no-name` is the same as `--pretty=no-fqn,no-name`.

## Use pretty levels

The rules are grouped in *levels*, from the rules which are the most important for
readability to the ones which are the least important. `-P<N>` (or `--pretty-level=<N>`)
turns on only the rules of the levels up to `N`, and turns off all the others:

| Option  | Rules which are turned on                          |
|-------- |----------------------------------------------------|
| `-P0`   | none: the most raw output. Same as `--pretty=none` |
| `-P1`   | `name`, `assign`, `poison`                         |
| `-P2`   | `fqn`, `op`, `raise`                               |
| `-P3`   | `inlined-call`                                     |
| `-P4`   | `metafunc`                                         |
| `-P5`   | `for`, `aug`, `fstring`, `list`, `dict`, `tuple`   |
| `-Pall` | all the rules. This is the default                 |

A number which is higher than the last level is the same as `all`. The `--pretty` items
are applied on top of the level, so `-P1 --pretty=fqn` turns on the rules of level 1,
and then turns on `fqn`. Use `-P` with a number or `all`: a bare `-P` does not work,
because the option needs a value.
