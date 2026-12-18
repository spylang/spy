import textwrap

import pytest

from spy.textbuilder import (
    ANN_CLOSE,
    ANN_OPEN,
    ANN_SEP,
    ColorFormatter,
    TextBuilder,
    group,
)


class TestTextBuilder:
    def test_simple(self):
        b = TextBuilder()
        assert b.build() == ""
        b.write("hello")
        assert b.build() == "hello"
        b.write(" world")
        assert b.build() == "hello world"
        b.writeline(" newline")
        b.writeline("foo")
        assert b.build() == textwrap.dedent("""\
        hello world newline
        foo
        """)

    def test_indent(self):
        b = TextBuilder()
        b.wl("begin")
        with b.indent():
            b.wl("AAA")
            b.wl("BBB")
            with b.indent():
                b.wl("BBB.1")
                b.wl("BBB.2")
            b.wl("CCC")
        b.wl("end")
        s = b.build()
        assert s == textwrap.dedent("""\
        begin
            AAA
            BBB
                BBB.1
                BBB.2
            CCC
        end
        """)

    def test_use_colors(self):
        b = TextBuilder(use_colors=True)
        b.wl("hello")
        b.wl("world", color="red")
        s = b.build()
        expected = textwrap.dedent("""\
        hello
        \x1b[31;01mworld\x1b[00m
        """)
        assert s == expected

    def test_nested(self):
        outer = TextBuilder()
        outer.wl("begin")
        inner = outer.make_nested_builder()
        outer.wl("end")
        inner.wl("AAA")
        inner.wl("BBB")
        s = outer.build()
        expected = textwrap.dedent("""\
        begin
        AAA
        BBB
        end
        """)
        assert s == expected

    def test_nested_empty(self):
        outer = TextBuilder()
        outer.wl("begin")
        inner = outer.make_nested_builder()
        outer.wl("end")
        s = outer.build()
        expected = textwrap.dedent("""\
        begin
        end
        """)
        assert s == expected

    def test_nested_indent(self):
        outer = TextBuilder()
        outer.wl("begin")
        with outer.indent():
            inner = outer.make_nested_builder()
        outer.wl("end")
        inner.wl("AAA")
        inner.wl("BBB")
        s = outer.build()
        expected = textwrap.dedent("""\
        begin
            AAA
            BBB
        end
        """)
        assert s == expected

    def test_nested_error(self):
        outer = TextBuilder()
        outer.w("begin")
        with pytest.raises(
            ValueError, match="attach_nested_builder can be called only after a newline"
        ):
            inner = outer.make_nested_builder()

    def test_nested_detached(self):
        outer = TextBuilder()
        outer.wl("AAA")
        inner = outer.make_nested_builder(detached=True)
        inner.wl("CCC")
        outer.wl("BBB")
        outer.attach_nested_builder(inner)
        s = outer.build()
        expected = textwrap.dedent("""\
        AAA
        BBB
        CCC
        """)
        assert s == expected

    @pytest.mark.xfail(reason="fixme")  # see attach_nested_builder.__doc__
    def test_detached_indent(self):
        outer = TextBuilder()
        inner = outer.make_nested_builder(detached=True)
        inner.wl("AAA")
        inner.wl("BBB")
        outer.wl("begin")
        with outer.indent():
            outer.attach_nested_builder(inner)
        outer.wl("end")
        s = outer.build()
        expected = textwrap.dedent("""\
        begin
            AAA
            BBB
        end
        """)
        assert s == expected

    def test_write_with_newlines(self):
        b = TextBuilder()
        b.wl("begin")
        with b.indent():
            b.write("AAA\nBBB\nCCC")
            b.writeline()
        b.wl("end")
        s = b.build()
        expected = textwrap.dedent("""\
        begin
            AAA
            BBB
            CCC
        end
        """)
        assert s == expected

    def test_writeblock(self):
        b = TextBuilder()
        b.wl("hello")
        b.wb("""
            one
            two
            three
        """)
        b.wl("world")
        s = b.build()
        expected = textwrap.dedent("""\
        hello
        one
        two
        three
        world
        """)
        assert s == expected

    def test_lineno(self):
        b = TextBuilder()
        assert b.lineno == 1
        b.wl("one")
        assert b.lineno == 2
        b.wb("""
        two
        three
        four
        """)
        assert b.lineno == 5

    def test_max_width_none(self):
        b = TextBuilder()
        b.wl(f"f({group(['a' * 50, 'b' * 50])})")
        assert b.build() == "f(" + "a" * 50 + ", " + "b" * 50 + ")\n"

    def test_max_width_fits(self):
        b = TextBuilder(max_width=20)
        b.wl(f"f({group(['aaaa', 'bbbb'])})")
        assert b.build() == "f(aaaa, bbbb)\n"

    def test_max_width_split(self):
        b = TextBuilder(max_width=16)
        b.wl(f"x = f({group(['aaaa', 'bbbb'])}) + 1")
        expected = textwrap.dedent("""\
        x = f(
            aaaa, bbbb
        ) + 1
        """)
        assert b.build() == expected

    def test_max_width_no_group(self):
        b = TextBuilder(max_width=10)
        b.wl("aaaa + bbbb + cccc")
        assert b.build() == "aaaa + bbbb + cccc\n"

    def test_max_width_indent(self):
        b = TextBuilder(max_width=18)
        b.wl(f"foo({group(['aaaa', 'bbbb'])})")
        with b.indent():
            b.wl(f"foo({group(['aaaa', 'bbbb'])})")
        expected = textwrap.dedent("""\
        foo(aaaa, bbbb)
            foo(
                aaaa, bbbb
            )
        """)
        assert b.build() == expected

    def test_max_width_split_last_group(self):
        b = TextBuilder(max_width=20)
        f = f"f({group(['aaaa', 'bbbb'])})"
        g = f"g({group(['cccc', 'dddd'])})"
        b.wl(f"{f} + {g}")
        expected = textwrap.dedent("""\
        f(aaaa, bbbb) + g(
            cccc, dddd
        )
        """)
        assert b.build() == expected

    def test_max_width_nested_group(self):
        b = TextBuilder(max_width=24)
        inner = f"g({group(['bbbb', 'cccc'])})"
        b.wl(f"ffffff({group(['aaaa', inner])})")
        expected = textwrap.dedent("""\
        ffffff(
            aaaa, g(bbbb, cccc)
        )
        """)
        assert b.build() == expected

    def test_max_width_one_item_per_line(self):
        b = TextBuilder(max_width=12)
        b.wl(f"f({group(['aaaa', 'bbbb', 'cccc'])})")
        expected = textwrap.dedent("""\
        f(
            aaaa,
            bbbb,
            cccc
        )
        """)
        assert b.build() == expected

    def test_max_width_one_item_per_line_nested(self):
        b = TextBuilder(max_width=20)
        inner = f"g({group(['bbbb', 'cccc'])})"
        b.wl(f"f({group(['aaaa', inner, 'dddd'])})")
        expected = textwrap.dedent("""\
        f(
            aaaa,
            g(bbbb, cccc),
            dddd
        )
        """)
        assert b.build() == expected

    def test_max_width_split_item_recursively(self):
        b = TextBuilder(max_width=12)
        inner = f"g({group(['bbbb', 'cccc'])})"
        b.wl(f"f({group(['aaaa', inner, 'dddd'])})")
        expected = textwrap.dedent("""\
        f(
            aaaa,
            g(
                bbbb,
                cccc
            ),
            dddd
        )
        """)
        assert b.build() == expected

    def test_max_width_split_head(self):
        b = TextBuilder(max_width=14)
        f = f"f({group(['aaaa', 'bbbb'])})"
        g = f"g({group(['cccc', 'dddd'])})"
        b.wl(f"{f} + {g}")
        expected = textwrap.dedent("""\
        f(
            aaaa, bbbb
        ) + g(
            cccc, dddd
        )
        """)
        assert b.build() == expected

    def test_max_width_custom_sep(self):
        b = TextBuilder(max_width=12)
        b.wl(f"f({group(['aa', 'bb'], sep=';')})")
        b.wl(f"f({group(['aaaa', 'bbbb', 'cccc'], sep=';')})")
        expected = textwrap.dedent("""\
        f(aa; bb)
        f(
            aaaa;
            bbbb;
            cccc
        )
        """)
        assert b.build() == expected

    def test_max_width_counts_text_already_written(self):
        b = TextBuilder(max_width=20)
        b.w("x = ")
        b.w("yyyyyy")
        b.wl(f"f({group(['aaaa', 'bbbb'])})")
        expected = textwrap.dedent("""\
        x = yyyyyyf(
            aaaa, bbbb
        )
        """)
        assert b.build() == expected

    def test_max_width_ignores_colors(self):
        b = TextBuilder(use_colors=True, max_width=20)
        b.w("x = ", color="red")
        b.wl(f"f({group(['aaaa', 'bbbb'])})")
        assert b.build() == "\x1b[31;01mx = \x1b[00mf(aaaa, bbbb)\n"

    def test_max_width_ignores_annotations(self):
        # <ai>The annotations are not part of the final text, so they must not count.</ai>
        b = TextBuilder(max_width=20)
        b.w(f"{ANN_OPEN}1{ANN_SEP}x = {ANN_CLOSE}")
        b.wl(f"{ANN_OPEN}22{ANN_SEP}f({group(['aaaa', 'bbbb'])}){ANN_CLOSE}")
        expected = f"{ANN_OPEN}1{ANN_SEP}x = {ANN_CLOSE}"
        expected += f"{ANN_OPEN}22{ANN_SEP}f(aaaa, bbbb){ANN_CLOSE}\n"
        assert b.build() == expected


class TestColorFormatter:
    def test_ColorFormatter(self):
        fmt = ColorFormatter(use_colors=False)
        assert fmt.set("red", "hello") == "hello"
        #
        fmt = ColorFormatter(use_colors=True)
        assert fmt.set("red", "hello") == "\x1b[31;01mhello\x1b[00m"
        assert fmt.set(None, "hello") == "hello"

    def test_ColorFormatter_bg(self):
        fmt = ColorFormatter(use_colors=False)
        assert fmt.set("red", "hello", bg="blue") == "hello"
        #
        fmt = ColorFormatter(use_colors=True)
        assert fmt.set("red", "hello", bg="blue") == "\x1b[31;01;104mhello\x1b[00m"
        assert fmt.set(None, "hello", bg="blue") == "\x1b[104mhello\x1b[00m"
        assert fmt.set("red", "hello", bg=None) == "\x1b[31;01mhello\x1b[00m"

    def test_TextBuilder_bg(self):
        b = TextBuilder(use_colors=True)
        b.wl("hello")
        b.wl("world", color="red", bg="blue")
        s = b.build()
        expected = textwrap.dedent("""\
        hello
        \x1b[31;01;104mworld\x1b[00m
        """)
        assert s == expected

    def test_writeblock_bg(self):
        b = TextBuilder(use_colors=True)
        b.wl("hello")
        src = """
        one
        two
        """
        b.wb(src, color="green", bg="darkred")
        s = b.build()
        expected = textwrap.dedent("""\
        hello
        \x1b[32;01;41mone\x1b[00m
        \x1b[32;01;41mtwo\x1b[00m
        """)
        assert s == expected

    def test_color_contextmanager(self):
        b = TextBuilder(use_colors=True)

        # Basic color context
        with b.color("red"):
            b.write("red text")
        b.writeline()

        # Nested color contexts with background
        with b.color("red"):
            b.write("red text ")
            with b.color(bg="green"):
                b.write("red on green ")
                b.wl("This is purple on green.", color="purple")
                with b.color("blue"):
                    b.write("blue on green")
        b.writeline()

        # Test inheritance of colors
        with b.color("yellow"):
            b.write("yellow text ")
            with b.color(bg="blue"):
                b.write("yellow on blue ")
                with b.color(None, bg="red"):
                    b.write("yellow on red")
        b.writeline()

        # Test overriding both colors
        with b.color("green", bg="black"):
            b.write("green on black ")
            with b.color("white", bg="blue"):
                b.write("white on blue")
        b.writeline()

        # Test that explicit colors override context
        with b.color("red"):
            b.write("red from context ")
            b.write("blue explicitly", color="blue")
        b.writeline()

        s = b.build()

        # Check that the text is present with appropriate ANSI codes
        assert "\x1b[31;01mred text\x1b[00m" in s
        assert "\x1b[31;01mred text \x1b[00m" in s
        assert "\x1b[31;01;102mred on green \x1b[00m" in s
        assert "\x1b[35;102mThis is purple on green.\x1b[00m" in s
        assert "\x1b[34;01;102mblue on green\x1b[00m" in s
        assert "\x1b[33;01myellow text \x1b[00m" in s
        assert "\x1b[33;01;104myellow on blue \x1b[00m" in s
        assert "\x1b[33;01;101myellow on red\x1b[00m" in s
        assert "\x1b[32;01;40mgreen on black \x1b[00m" in s
        assert "\x1b[37;01;104mwhite on blue\x1b[00m" in s
        assert "\x1b[31;01mred from context \x1b[00m" in s
        assert "\x1b[34;01mblue explicitly\x1b[00m" in s

    def test_color_contextmanager_no_colors(self):
        # Test that the contextmanager works even when colors are disabled
        b = TextBuilder(use_colors=False)

        with b.color("red"):
            b.write("red text ")
            with b.color(bg="green"):
                b.write("red on green ")
                with b.color("blue"):
                    b.write("blue on green")
        b.writeline()

        s = b.build().rstrip("\n")
        assert s == "red text red on green blue on green"
