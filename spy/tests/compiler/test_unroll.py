from spy.errors import SPyError
from spy.tests.support import CompilerTest, expect_errors


class TestUnroll(CompilerTest):
    def test_simple(self):
        src = """
        from __spy__ import interp_tuple

        TUP = interp_tuple(1, 2, 3)

        def foo() -> i32:
            total = 0
            for i in unroll(TUP):
                y = i * 2
                total = total + y
            return total
        """
        mod = self.compile(src)
        assert mod.foo() == 12

    def test_target_is_blue(self):
        src = """
        from __spy__ import COLOR, interp_tuple

        TUP = interp_tuple(1, 2, 3)

        def foo() -> i32:
            n = 0
            for i in unroll(TUP):
                if COLOR(i) == "blue":
                    n = n + 1
            return n
        """
        mod = self.compile(src)
        assert mod.foo() == 3

    def test_must_have_blue_iterable(self):
        src = """
        def foo() -> i32:
            return bar(10)

        def bar(n: i32) -> i32:
            total = 0
            for i in unroll(range(n)):
                total = total + i
            return total
        """
        errors = expect_errors(
            "unroll() requires a blue iterable",
            ("this is red", "range(n)"),
        )
        self.compile_raises(src, "foo", errors)

    def test_unroll_range(self):
        src = """
        def foo() -> i32:
            total = 0
            for i in unroll(range(5)):
                total = total + i
            return total
        """
        mod = self.compile(src)
        assert mod.foo() == 10

    def test_body_locals_change_type(self):
        src = """
        from __spy__ import interp_tuple

        TUP = interp_tuple(1, 2.5, "hello")

        def foo() -> i32:
            n = 0
            for i in unroll(TUP):
                item = i
                n = n + 1
            return n
        """
        mod = self.compile(src)
        assert mod.foo() == 3

    def test_unroll_inner_loop(self):
        src = """
        from __spy__ import interp_tuple

        TUP = interp_tuple(1, 2)

        def foo() -> i32:
            total = 0
            for x in range(3):
                for i in unroll(TUP):
                    y = x + i
                    total = total + y
            return total
        """
        mod = self.compile(src)
        assert mod.foo() == 15

    def test_nested_unroll(self):
        src = """
        from __spy__ import interp_tuple

        A = interp_tuple(1, 2)
        B = interp_tuple(10, 20)

        def foo() -> i32:
            total = 0
            for i in unroll(A):
                x = i * 100
                for j in unroll(B):
                    y = x + j
                    total = total + y
            return total
        """
        mod = self.compile(src)
        assert mod.foo() == 660

    def test_two_unrolls_same_target_name(self):
        src = """
        from __spy__ import interp_tuple

        A = interp_tuple(1, 2)
        B = interp_tuple(10, 20)

        def foo() -> i32:
            total = 0
            for i in unroll(A):
                x = i
                total = total + x
            for i in unroll(B):
                x = i
                total = total + x
            return total
        """
        mod = self.compile(src)
        assert mod.foo() == 33

    def test_break_continue_in_inner_loop(self):
        src = """
        from __spy__ import interp_tuple

        TUP = interp_tuple(1, 2)

        def foo() -> i32:
            total = 0
            for i in unroll(TUP):
                n = 0
                while True:
                    n = n + 1
                    if n == 3:
                        break
                    continue
                total = total + i * 100 + n
            return total
        """
        mod = self.compile(src)
        assert mod.foo() == 306

    def test_unroll_must_be_the_builtin(self):
        src = """
        from __spy__ import interp_tuple

        def unroll(x: dynamic) -> dynamic:
            return x

        TUP = interp_tuple(1, 2)

        def foo() -> None:
            for i in unroll(TUP):
                pass
        """
        errors = expect_errors(
            "invalid `unroll` function",
            ("this is not `builtins::unroll`", "unroll"),
            ("`unroll` defined here", "def unroll(x: dynamic) -> dynamic"),
        )
        self.compile_raises(src, "foo", errors)

    def test_custom_unroll(self):
        src = """
        from __spy__ import unroll_iterator

        @struct
        class MyRange:
            n: i32

            @blue
            def __unroll__(self):
                items: list[object] = []
                for i in range(self.n):
                    items.append(i)
                return unroll_iterator.from_items(MyRange, items)

        def foo() -> list[i32]:
            res: list[i32] = []
            for i in unroll(MyRange(5)):
                res.append(i)
            return res
        """
        mod = self.compile(src)
        assert mod.foo() == [0, 1, 2, 3, 4]

    def test_custom_unroll_wrong_result(self):
        src = """
        @struct
        class MyRange:
            n: i32

            @blue
            def __unroll__(self):
                return 42

        def foo() -> None:
            for i in unroll(MyRange(5)):
                pass
        """
        errors = expect_errors(
            "`__unroll__` must return an `unroll_iterator`",
            ("got `i32`", "MyRange(5)"),
        )
        self.compile_raises(src, "foo", errors)

    def test_iter_is_evaluated_once(self):
        src = """
        var COUNT: i32 = 0

        def g() -> tuple[i32, i32]:
            global COUNT
            COUNT = COUNT + 1
            return 1, 2

        def foo() -> i32:
            for i in unroll(range(len(g()))):
                pass
            return COUNT
        """
        mod = self.compile(src)
        assert mod.foo() == 1

    def test_class_unroll(self):
        src = """
        from __spy__ import (
            force_inline, interp_tuple, unchecked_pure_trust_me, unroll_iterator, COLOR
        )

        @struct
        class Point:
            x: i32
            y: i32

            @staticmethod
            @blue
            def __class_unroll__():
                @force_inline
                @unchecked_pure_trust_me
                def get_x(self: Point) -> i32:
                    return self.x

                @force_inline
                @unchecked_pure_trust_me
                def get_y(self: Point) -> i32:
                    return self.y

                return unroll_iterator(interp_tuple(get_x, get_y))

        P = Point(3, 4)

        def unroll_blue_point() -> i32:
            total = 0
            for v in unroll(P):
                assert COLOR(v) == "blue"
                total = total + v
            return total

        def unroll_red_Point(x: i32, y: i32) -> i32:
            total = 0
            for v in unroll(Point(x, y)):
                assert COLOR(v) == "red"
                total = total + v
            return total
        """
        mod = self.compile(src)
        assert mod.unroll_blue_point() == 7
        assert mod.unroll_red_Point(3, 4) == 7

    def test_class_unroll_classmethod(self):
        src = """
        from __spy__ import (
            force_inline, interp_tuple, unchecked_pure_trust_me, unroll_iterator
        )

        @struct
        class Point:
            x: i32
            y: i32

            @classmethod
            @blue
            def __class_unroll__(cls):
                assert cls is Point

                @force_inline
                @unchecked_pure_trust_me
                def get_x(self: Point) -> i32:
                    return self.x

                @force_inline
                @unchecked_pure_trust_me
                def get_y(self: Point) -> i32:
                    return self.y

                return unroll_iterator(interp_tuple(get_x, get_y))

        def foo(x: i32, y: i32) -> i32:
            total = 0
            for v in unroll(Point(x, y)):
                total = total + v
            return total
        """
        mod = self.compile(src)
        assert mod.foo(3, 4) == 7

    def test_unroll_iterator_wrong_args(self):
        src = """
        from __spy__ import interp_tuple, unroll_iterator

        @blue
        def make():
            return unroll_iterator(interp_tuple(1, 2))

        def foo() -> None:
            make()
        """
        errors = expect_errors("`unroll_iterator` expects an iterable of functions")
        self.compile_raises(src, "foo", errors)

    def test_unroll_must_be_called_inside_for(self):
        src = """
        def foo() -> None:
            x = unroll(range(3))
            for i in x:
                pass
        """
        errors = expect_errors(
            "`unroll_iterator` does not support plain iteration",
            ("this is an `unroll_iterator`", "x"),
            ("hint: use `for i in unroll(seq)`", "x"),
        )
        self.compile_raises(src, "foo", errors)

    def test_custom_unroll_errors(self):
        src = """
        @struct
        class RedUnroll:
            n: i32

            def __unroll__(self) -> i32:
                return 42

        @struct
        class RedClassUnroll:
            n: i32

            @staticmethod
            def __class_unroll__() -> i32:
                return 42

        @struct
        class PlainClassUnroll:
            n: i32

            @blue
            def __class_unroll__():
                return 42

        @struct
        class WrongClassResult:
            n: i32

            @staticmethod
            @blue
            def __class_unroll__():
                return 42

        @struct
        class BothHooks:
            # it's an error to define both __unroll__ and __class_unroll__
            n: i32

            @blue
            def __unroll__(self):
                return 42

            @staticmethod
            @blue
            def __class_unroll__():
                return 42

        def red_unroll() -> None:
            for i in unroll(RedUnroll(1)):
                pass

        def red_class_unroll() -> None:
            for i in unroll(RedClassUnroll(1)):
                pass

        def plain_class_unroll() -> None:
            for i in unroll(PlainClassUnroll(1)):
                pass

        def wrong_class_result() -> None:
            for i in unroll(WrongClassResult(1)):
                pass

        def both_hooks() -> None:
            for i in unroll(BothHooks(1)):
                pass
        """
        mod = self.compile(src, error_mode="lazy")

        msg = "`__unroll__` must be a blue method"
        with SPyError.raises("W_TypeError", match=msg):
            mod.red_unroll()

        msg = "`__class_unroll__` must be a blue classmethod or staticmethod"
        with SPyError.raises("W_TypeError", match=msg):
            mod.red_class_unroll()
        with SPyError.raises("W_TypeError", match=msg):
            mod.plain_class_unroll()

        msg = "`__class_unroll__` must return an `unroll_iterator`"
        with SPyError.raises("W_TypeError", match=msg):
            mod.wrong_class_result()

        msg = "cannot define both `__unroll__` and `__class_unroll__`"
        with SPyError.raises("W_TypeError", match=msg):
            mod.both_hooks()
