---
title: Loop unrolling
---

# Loop unrolling

Unrolling a loop means that the loop runs at compile time: the body is copied once per
iteration, and each copy is specialized for its own item.  This enable powerful
metaprogramming patterns.

This page describes how `unroll` works, and the protocol that a type implements to
support it.

/// note | Loop unrolling as a compiler optimization
*Loop unrolling* is also a well known technique used by compilers, which is
transparent to the user and used "only" to speed up code. In this document we focus
on *explicit* loop unrolling, which is part of the language semantics.
///

## The `for x in unroll(seq)` syntax

This syntax is specially recognized by the parser, and it's the only way to do
unrolling:

```python
for x in unroll(seq):
    ...
```

We can inspect the result of unrolling by looking at the output of `spy redshift`. For
example, this program:

```python
def main() -> None:
    for i in unroll(range(3)):
        print(i)
```

Redshifts to:
```python
def main() -> None:
    if True:  # unrolled #0
        `_print::println[str]`('0')
    if True:  # unrolled #1
        `_print::println[str]`('1')
    if True:  # unrolled #2
        `_print::println[str]`('2')
```

There are a few things worth noting:

  - the `for` loop is not present in the output;

  - each copy of the body is wrapped inside an `if True:` block. This is necessary to
    ensure that variables declared inside the body are visible only in that block and
    are not hoisted into the function scope;

  - `range(3)` is blue. If you unroll a blue sequence, each copy of the body will get a
    blue item. In this particular case, `print(i)` runs `str(i)` internally, but since
    `i` is blue, `str(i)` is evaluated eagerly. This is why you see calls to
    `println[str]`.

## Tuple unrolling

In SPy tuples are heterogeneous and thus don't support "normal" iteration, because we
wouldn't know how to type the target variable. E.g.:

```python
TUP = 1, 2.5, "hello"

def main() -> None:
    # this is an error: else, what would be the STATIC_TYPE of i?
    for i in TUP:
        STATIC_TYPE(i)
```

However, we can *unroll* a tuple: each copy of the body contains its own locally-scoped
`i` variable, each of a different type. The three copies call `print` on an `i32`, a
`f64` and a `str`, so each call is statically typed.

```python
TUP = 1, 2.5, "hello"

def main() -> None:
    for i in unroll(TUP):
        print(i, STATIC_TYPE(i))
```

This prints:
```
1 <spy type 'i32'>
2.5 <spy type 'f64'>
hello <spy type 'str'>
```


## A simple metaprogramming example

This is extracted and adapted from `examples/2_metaprogramming/unroll_example.spy`:

```python
from operator import OpSpec


@struct
class Point:
    x: int
    y: int

def dump[T](obj: T) -> None:
    print(f"{T.__name__}:")
    for fname in unroll(T.__fields__):
        # thanks to unroll fname is blue, so we can freely use to call `getattr`
        fval = getattr(obj, fname)
        print(f"    {fname} = {fval}")

def main() -> None:
    a = Point(1, 2)
    dump[Point](a)
```

`unroll` makes it possible to write a generic "dumper", which prints all the fields of a
struct. It is redshifted more or less to this:

```python
def _dump(obj: Point) -> None:
    print("Point:")
    if True:  # unrolled #0
        fval = obj.x
        print(f"    x = {fval}")
    if True:  # unrolled #1
        fval = obj.y
        print(f"    y = {fval}")
```

Note that actual output of redshift is much less readable because the logic to build the
f-string is inlined in the output.




## The unroll protocol

### unroll_iterator

`unroll(seq)` is a blue function which returns an `unroll_iterator` (defined in the
`__spy__` module). An `unroll_iterator` is a list of **getters**: for each item, there
is a function `getter(seq)` which extracts it.

The semantics is more or less this:
```python
for i in unroll(seq):
    body

# ==> is more or less equivalent to:

_iter = unroll(seq)  # this is an unroll_iterator
for getter in _iter.getters:
    i = getter(seq)
```

The loop is expanded to:

```python
_$iter = seq
if True:  # unrolled #0
    x = getter_0(_$iter)
    body
if True:  # unrolled #1
    x = getter_1(_$iter)
    body
...
```

An `unroll_iterator` exists only at compile time: it is always blue and it never
appears in the generated code. Outside of a `for` header, `unroll(seq)` just returns
the iterator, but you cannot iterate over it with a plain `for`:

```python
x = unroll(range(3))
for i in x:        # error: `unroll_iterator` does not support plain iteration
    ...            # hint: use `for i in unroll(seq)`
```

You can create an `unroll_iterator` in two ways:

`unroll_iterator(getters)`
:   `getters` is an iterable of functions, each of them taking `seq` as the only
    argument. For now, use `interp_tuple(get_a, get_b)`.

`unroll_iterator.from_items(S, items)`
:   `S` is the type of the sequence and `items` an iterable of values. It builds one
    getter per item, which returns that value and ignores `seq`. It is meant for types
    whose items are known at compile time, i.e. blue values.

### `__unroll__` and `__class_unroll__`

By default you can `unroll()` any blue object which supports the iteration
protocol. This is e.g. the case of `unroll(range(5))`.

It is possible to customize the behavior by defining **one** of these two blue
methods. Defining both is an error. Both must return an `unroll_iterator`.

`__unroll__(self)`
:   An instance method. It must be `@blue` and can only called only if `seq` is blue. Use
    it for types whose items depend on the *value* of `seq`.

`__class_unroll__()`
:   A `@staticmethod` or `@classmethod`.  It is used when unrolling depends on the
    *type*, but not necessarily on the value of the sequence.  This is the case of
    e.g. tuples. Note that `__class_unroll__` makes it possible to unroll a *red* value.

This is a complete example:

```python
from __spy__ import (
    force_inline, interp_tuple, unchecked_pure_trust_me, unroll_iterator
)

@struct
class Point:
    x: i32
    y: f64

    @staticmethod
    @blue
    def __class_unroll__():
        @force_inline
        @unchecked_pure_trust_me
        def get_x(self: Point) -> i32:
            return self.x

        @force_inline
        @unchecked_pure_trust_me
        def get_y(self: Point) -> f64:
            return self.y

        return unroll_iterator(interp_tuple(get_x, get_y))

def show(x: i32, y: f64) -> None:
    for v in unroll(Point(x, y)):    # `Point(x, y)` is red
        print(v)
```

Roughly, after redshifting `show` is (each copy has its own, renamed, `self` and `v`):

```python
def show(x: i32, y: f64) -> None:
    _$iter = Point(x, y)
    if True:  # unrolled #0
        self = _$iter
        v: i32 = Point::__get_x__(self)
        print(v)
    if True:  # unrolled #1
        self = _$iter
        v: f64 = Point::__get_y__(self)
        print(v)
```
