title: Differences from CPython
---

/// warning
This page is incomplete.

It serves as a place where document the differences that we find and/or introduce while
we develop SPy.  The fact that something is not mentioned here does not necessarily mean
that it works the same as on CPython.
///

## `range` equality

In CPython, two `range` objects are considered equal if they represent the same sequence
of numbers. E.g.:

```
>>> range(0, 5, 2) == range(0, 6, 2)
True
```

In SPy, they are equal if their `.start`, `.stop` and `.step` fields are equal.

This is a design decision to avoid weird surprises when using `range` objects in blue
functions.  Blue functions are memoized: if we pass two objects which compare equal but
have visible differences, you could get unexpected results.  For example:

```python
@blue
def get_stop(r):
    return r.stop


def main() -> None:
    print(get_stop(range(0, 5, 2)))
    print(get_stop(range(0, 6, 2)))
```

This correctly prints `5 6`. If we used CPython-like equality, the second call would
return the cached result and it would print `5 5`, which is arguably very surprising.

Note that this problem already exists in CPython if you use e.g. `range` as a dict
key. This peculiar behavior of `range.__eq__` probably dates back to the
Python2-to-Python3 transition.

## Decimal rounding `round(x, ndigits)`

When rounding floats with `ndigits`, CPython rounds the exact value of `x`, whereas SPy
scales `x` by `10**ndigits`, rounds to the nearest integer, and scales back. The
multiplication can introduce an additional rounding error. For example,
`round(2.675, 2)` returns `2.67` in CPython because `2.675` is actually represented
as `2.67499999999999982...`. In SPy, the multiplication by 100 produces exactly
`267.5`, which is rounded to 268, giving `2.68`.

This is only a temporary difference, kept for simplicity. We will revisit it later.
