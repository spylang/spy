import re
import sys
import textwrap
from io import StringIO

import pytest

from spy.errors import SPyError
from spy.tests.support import CompilerTest, only_interp
from spy.util import print_diff
from spy.vm.debugger.spdb import SPdb
from spy.vm.exc import W_Traceback
from spy.vm.registry import ModuleRegistry
from spy.vm.str import W_Str
from spy.vm.vm import SPyVM

TESTMOD = ModuleRegistry("_test")


@TESTMOD.builtin_func
def w_spdb_interact(vm: "SPyVM", w_session: W_Str) -> None:
    """
    Interact with (spdb), following the given session and checking the output.
    """
    # get the W_Traceback corresponding to the current app-level frame
    pyframe = sys._getframe().f_back.f_back  # type: ignore
    assert pyframe is not None
    w_tb = W_Traceback.from_py_frame(pyframe)
    #
    session = vm.unwrap_str(w_session)
    spdb_expect(vm, w_tb, session, post_mortem=False)


@TESTMOD.builtin_func
def w_spdb_complete(vm: "SPyVM", w_prefix: W_Str) -> W_Str:
    """
    Return the completions of `prefix` in the current app-level frame, as seen by
    SPdb, separated by spaces.
    """
    pyframe = sys._getframe().f_back.f_back  # type: ignore
    assert pyframe is not None
    w_tb = W_Traceback.from_py_frame(pyframe)
    spdb = SPdb(vm, w_tb, stdout=StringIO(), use_colors=False)
    spdb.select_frame(len(w_tb.entries) - 1)
    try:
        names = spdb.introspector().complete(vm.unwrap_str(w_prefix))
    except SPyError:
        names = []  # like in SPdb.complete, which is called by readline
    return vm.wrap(" ".join(names))  # type: ignore


@TESTMOD.builtin_func
def w_spdb_readline_complete(vm: "SPyVM", w_prefix: W_Str) -> W_Str:
    """
    Return the completions of `prefix` as seen by SPdb.complete (the readline
    completer, which also completes the `%commands`), separated by spaces.
    """
    pyframe = sys._getframe().f_back.f_back  # type: ignore
    assert pyframe is not None
    w_tb = W_Traceback.from_py_frame(pyframe)
    spdb = SPdb(vm, w_tb, stdout=StringIO(), use_colors=False)
    spdb.select_frame(len(w_tb.entries) - 1)
    prefix = vm.unwrap_str(w_prefix)
    matches = []
    state = 0
    while True:
        m = spdb.complete(prefix, state)
        if m is None:
            break
        matches.append(m)
        state += 1
    return vm.wrap(" ".join(matches))  # type: ignore


def spdb_expect(
    vm: "SPyVM", w_tb: W_Traceback, session: str, *, post_mortem: bool
) -> None:
    """
    Simulate the given session in SPdb and check that the actual result matches.
    """
    # if we call pytest --spdb, call "breakpoint" here, but change the prompt so the get
    # the same "(spdb) " that we get in tests, so we can easily copy&paste sessions
    if vm.spdb:  # type: ignore
        spdb = SPdb(vm, w_tb)
        spdb.prompt = "(spdb) "
        if post_mortem:
            spdb.post_mortem()
        else:
            spdb.interaction()
        return

    # unwrap & dedent
    session = textwrap.dedent(session).strip()

    # find all the "(spdb) COMMAND" lines and extract all the commands; commands will be
    # something like ['where', 'up', 'll', ...]
    # the continuation lines of a multi-line input start with "... " (there is
    # nothing after it for the empty line which ends a block)
    pattern = re.compile(r"^(?:\(spdb\)\s*(\S.*)|\.\.\. ?(.*))$", re.MULTILINE)
    commands = [a or b for a, b in pattern.findall(session)]

    # start a spdb session, type the given commands and get the result
    faketerm = FakeTerminal(commands)
    spdb = SPdb(vm, w_tb, stdin=faketerm, stdout=faketerm, use_colors=False)  # type: ignore[arg-type]
    spdb.prompt = "(spdb) "

    if post_mortem:
        spdb.post_mortem()
    else:
        spdb.interaction()

    out = faketerm.get_output().strip()

    # check that the final output matches the initial session (the prompt of the
    # empty line which ends a block is "... ", but editors remove trailing spaces)
    out = "\n".join(line.rstrip() for line in out.splitlines())
    session = "\n".join(line.rstrip() for line in session.splitlines())
    if session != out:
        print_diff(session, out, "expected", "got")
        pytest.fail("spdb_expect failed")


class FakeTerminal:
    """
    Simulate a terminal for SPdb tests.
    This is just enough to work with cmd.Cmd, which SPdb inherits from.

    It maintains a list of commands to "type", which are returned one by one when cmd
    calls .readline(), and it records the output.
    """

    def __init__(self, input_lines: list[str]) -> None:
        self.input_lines = input_lines
        self.input_iter = iter(input_lines)
        self.buf = StringIO()

    def readline(self) -> str:
        line = next(self.input_iter, None)
        if line is None:
            # we reached EOF. This should never happen in tests
            raise Exception(
                "EOF when reading from FakeTerminal. Maybe you forgot '(spdb) continue'?"
            )
        # simulate the user typing 'line' to the terminal
        self.buf.write(line + "\n")
        return line + "\n"

    def write(self, s: str) -> None:
        self.buf.write(s)

    def flush(self) -> None:
        pass

    def get_output(self) -> str:
        return self.buf.getvalue()


@only_interp
@pytest.mark.usefixtures("initspdb")
class TestSPdb(CompilerTest):
    SKIP_SPY_BACKEND_SANITY_CHECK = True

    @pytest.fixture
    def initspdb(self, request):
        self.vm.make_module(TESTMOD)
        self.vm.spdb = request.config.option.spdb  # type: ignore

    @property
    def filename(self) -> str:
        return str(self.tmpdir.join("test.spy"))

    def test_simple(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> int:
            spdb_interact(session)
            return 42
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:5
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) continue
        """
        mod = self.compile(src)
        res = mod.foo(session)
        assert res == 42

    def test_where_up_down(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> None:
            bar(session)

        def bar(session: str) -> None:
            baz(session)

        def baz(session: str) -> None:
            spdb_interact(session)
        """
        session = f"""
        --- entering applevel debugger ---
           [2] test::baz at {self.filename}:11
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) where
           [0] test::foo at {self.filename}:5
            |     bar(session)
            |     |__________|
           [1] test::bar at {self.filename}:8
            |     baz(session)
            |     |__________|
        *  [2] test::baz at {self.filename}:11
            |     spdb_interact(session)
            |     |____________________|
        (spdb) up
           [1] test::bar at {self.filename}:8
            |     baz(session)
            |     |__________|
        (spdb) where
           [0] test::foo at {self.filename}:5
            |     bar(session)
            |     |__________|
        *  [1] test::bar at {self.filename}:8
            |     baz(session)
            |     |__________|
           [2] test::baz at {self.filename}:11
            |     spdb_interact(session)
            |     |____________________|
        (spdb) up
           [0] test::foo at {self.filename}:5
            |     bar(session)
            |     |__________|
        (spdb) up
        *** Oldest frame
        (spdb) down
           [1] test::bar at {self.filename}:8
            |     baz(session)
            |     |__________|
        (spdb) down
           [2] test::baz at {self.filename}:11
            |     spdb_interact(session)
            |     |____________________|
        (spdb) down
        *** Newest frame
        (spdb) continue
        """
        mod = self.compile(src)
        mod.foo(session)

    def test_longlist(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> int:
            return bar(session)

        def bar(session: str) -> int:
            spdb_interact(session)
            return 42
        """
        session = f"""
        --- entering applevel debugger ---
           [1] test::bar at {self.filename}:8
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) l
           7     def bar(session: str) -> int:
           8  ->     spdb_interact(session)
           9         return 42
        (spdb) up
           [0] test::foo at {self.filename}:5
            |     return bar(session)
            |            |__________|
        (spdb) l
           4     def foo(session: str) -> int:
           5  ->     return bar(session)
        (spdb) continue
        """
        mod = self.compile(src)
        res = mod.foo(session)
        assert res == 42

    def test_print(self):
        src = """
        from _test import spdb_interact

        def foo(x: int, session: str) -> int:
            y = x + 1
            spdb_interact(session)
            return y
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:6
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) print x
        type: i32
        41
        (spdb) y
        type: i32
        42
        (spdb) y * 2
        type: i32
        84
        (spdb) continue
        """
        mod = self.compile(src)
        res = mod.foo(41, session)
        assert res == 42

    def test_help(self):
        src = """
        from _test import spdb_interact
        import math

        def square(x: int) -> int:
            return x * x

        def foo(x: int, session: str) -> int:
            spdb_interact(session)
            return x
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:9
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) ?x
        type: i32
        (spdb) x?
        type: i32
        (spdb) ?math
        module math
        (spdb) square?
        def square(i32) -> i32
        test::square
        (spdb) ?nosuch
        *** NameError: name `nosuch` is not defined
        (spdb) ?
        usage: ?NAME or NAME?
        (spdb) continue
        """
        mod = self.compile(src)
        mod.foo(42, session)

    def test_command_help(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> int:
            spdb_interact(session)
            return 42
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:5
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) help
        Commands (each one also works with a % prefix, e.g. %list):

          c, cont, continue      Leave the debugger and continue the execution.
          q, quit                Quit the debugger and abort the program.
          w, bt, where           Print the stack trace (most recent frame last).
          u, up [COUNT]          Select an older frame, COUNT levels up (default: one).
          d, down [COUNT]        Select a newer frame, COUNT levels down (default: one).
          l, ll, list, longlist  Show the whole source of the selected function.
          p, print EXPR          Evaluate EXPR in the selected frame, show its value and type.
          h, help [COMMAND]      List the commands, or describe COMMAND.

        Anything else is SPy code, run in the selected frame: an expression shows its
        value; statements (also several lines, ended by an empty line) can assign local
        variables. A variable hides a command of the same name (`c`, `d`...): type
        `c` to read the variable, and `%c` to run the command.

          ?NAME, NAME?   describe a variable, a function or a module
          !COMMAND       run COMMAND in a shell
          Tab            complete a command, a name or an attribute (math.sq)
          Ctrl-D         same as continue

        Type `help COMMAND` for the details of one command.
        (spdb) help longlist
        longlist
        Aliases: l, ll, list
        With prefix: %longlist, %l, %ll, %list

        Show the whole source of the selected function.
        (spdb) %help ll
        longlist
        Aliases: l, ll, list
        With prefix: %longlist, %l, %ll, %list

        Show the whole source of the selected function.
        (spdb) help up
        up [COUNT]
        Aliases: u
        With prefix: %up, %u

        Select an older frame, COUNT levels up (default: one).
        (spdb) help quit
        quit
        Aliases: q
        With prefix: %quit, %q

        Quit the debugger and abort the program.
        (spdb) help nosuch
        *** No command `nosuch`. Type `help` for the list of commands, or `?nosuch` to describe a variable.
        (spdb) continue
        """
        mod = self.compile(src)
        mod.foo(session)

    def test_percent_prefix(self):
        src = """
        from _test import spdb_interact

        def foo(c: i32, session: str) -> i32:
            spdb_interact(session)
            return c
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:5
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) %where
        *  [0] test::foo at {self.filename}:5
            |     spdb_interact(session)
            |     |____________________|
        (spdb) %up
        *** Oldest frame
        (spdb) %nosuch
        *** Unknown command `%nosuch`. Type `help` for the list of commands.
        (spdb) p c
        type: i32
        7
        (spdb) %c
        """
        mod = self.compile(src)
        assert mod.foo(7, session) == 7

    def test_variable_wins_over_command(self):
        src = """
        from _test import spdb_interact

        def foo(c: i32, d: i32, session: str) -> i32:
            spdb_interact(session)
            return c + d
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:5
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) c
        type: i32
        7
        (spdb) c = 100
        (spdb) c
        type: i32
        100
        (spdb) d 2
        *** ParseError: invalid syntax
            `d` is also a command, hidden by the variable of the same name: use `%d` to run it
        (spdb) %d
        *** Newest frame
        (spdb) p c
        type: i32
        100
        (spdb) %c
        """
        mod = self.compile(src)
        # `c = 100` was typed in spdb, and `%c` (continue) resumes the function
        assert mod.foo(7, 3, session) == 103

    def test_complete(self):
        src = """
        from _test import spdb_complete
        import math

        def square(x: int) -> int:
            return x * x

        def foo(abc: int, abd: int) -> str:
            res = spdb_complete("ab")
            res += "|" + spdb_complete("math.sq")
            res += "|" + spdb_complete("squa")
            res += "|" + spdb_complete("nosuch.")
            return res
        """
        mod = self.compile(src)
        assert mod.foo(1, 2) == "abc abd|math.sqrt|square|"

    def test_complete_percent_commands(self):
        src = """
        from _test import spdb_readline_complete

        def foo() -> None:
            assert spdb_readline_complete("%c") == "%c %cont %continue"
            assert spdb_readline_complete("%h") == "%h %help"
            assert spdb_readline_complete("%l") == "%l %list %ll %longlist"
            assert spdb_readline_complete("%w") == "%w %where"
            assert "%bt" in spdb_readline_complete("%b").split()
            assert spdb_readline_complete("%nosuch") == ""
            # plain names are still completed as before
            assert "print" in spdb_readline_complete("pri").split()
        """
        mod = self.compile(src)
        mod.foo()

    def test_name_lookup(self):
        src = """
        from _test import spdb_interact

        def foo(x: int, session: str) -> None:
            spdb_interact(session)
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:5
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) x
        type: i32
        42
        (spdb) y
        *** NameError: name `y` is not defined
        (spdb) continue
        """
        mod = self.compile(src)
        mod.foo(42, session)

    def test_outer_and_builtin_lookup(self):
        src = """
        from _test import spdb_interact

        X = 10
        var Y = 20

        def foo(x: int, session: str) -> None:
            spdb_interact(session)
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:8
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) X    # outer direct
        type: i32
        10
        (spdb) Y    # outer cell
        type: i32
        20
        (spdb) Z    # not found
        *** NameError: name `Z` is not defined
        (spdb) str  # builtin
        type: type
        <spy type 'str'>
        (spdb) continue
        """
        mod = self.compile(src)
        mod.foo(42, session)

    def test_shadowing(self):
        # `x` points to two different locals: `x$0` inside the `if`, `x$1` outside.
        src = """
        from _test import spdb_interact

        def foo(session1: str, session2: str) -> None:
            if True:
                x: int = 20
                spdb_interact(session1)
            x: int = 10
            spdb_interact(session2)
        """
        session1 = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:7
            |         spdb_interact(session1)
            |         |_____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) x
        type: i32
        20
        (spdb) continue
        """
        session2 = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:9
            |     spdb_interact(session2)
            |     |_____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) x
        type: i32
        10
        (spdb) continue
        """
        mod = self.compile(src)
        mod.foo(session1, session2)

    def test_ParseError(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> int:
            spdb_interact(session)
            return 42
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:5
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) .xxx
        *** ParseError: invalid syntax
        (spdb) continue
        """
        mod = self.compile(src)
        res = mod.foo(session)
        assert res == 42

    def test_post_mortem(self):
        src = """
        def foo() -> None:
            x = 1
            raise ValueError("hello")
        """
        session = f"""
        --- entering applevel debugger (post-mortem) ---
           [0] test::foo at {self.filename}:4
            |     raise ValueError("hello")
            |     |_______________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) longlist
           2     def foo() -> None:
           3         x = 1
           4  ->     raise ValueError("hello")
        (spdb) x
        type: i32
        1
        (spdb) continue
        """
        mod = self.compile(src)
        try:
            mod.foo()
        except SPyError as e:
            w_tb = e.add_traceback()
            spdb_expect(self.vm, w_tb, session, post_mortem=True)

    def test_post_mortem_doppler_longlist(self):
        self.backend = "doppler"
        src = """
        @blue
        def inc(i: int) -> int:
            return i + 1

        def foo() -> None:
            x = inc("hello")
        """
        session = f"""
        --- entering applevel debugger (post-mortem) ---
           [0] [redshift] test::foo at {self.filename}:7
            |     x = inc("hello")
            |         |__________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) longlist
           6     def foo() -> None:
           7  ->     x = inc("hello")
        (spdb) continue
        """
        try:
            mod = self.compile(src)
        except SPyError as e:
            w_tb = e.add_traceback()
            spdb_expect(self.vm, w_tb, session, post_mortem=True)

    def test_post_mortem_shadowing(self):
        src = """
        def foo() -> None:
            const x = "outer"  # x$0
            if True:
                const x = "inner"  # x$1
                raise ValueError("hello")
        """
        session = f"""
        --- entering applevel debugger (post-mortem) ---
           [0] test::foo at {self.filename}:6
            |         raise ValueError("hello")
            |         |_______________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) x
        type: str
        'inner'
        (spdb) continue
        """
        mod = self.compile(src)
        try:
            mod.foo()
        except SPyError as e:
            w_tb = e.add_traceback()
            spdb_expect(self.vm, w_tb, session, post_mortem=True)

    def test_unroll(self):
        self.backend = "doppler"
        src = """
        from __spy__ import interp_tuple
        from _test import spdb_interact

        TUP = interp_tuple(1, 2)

        def foo(n: int, session: str) -> None:
            for i in unroll(TUP):
                k: int = n
                spdb_interact(session)
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:10
            |         spdb_interact(session)
            |         |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) k
        type: i32
        42
        (spdb) continue
        """
        mod = self.compile(src)
        mod.foo(42, session)

    def test_shell_escape(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> None:
            spdb_interact(session)
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:5
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) !echo hello
        hello
        (spdb) !
        usage: !CMD
        (spdb) continue
        """
        mod = self.compile(src)
        mod.foo(session)

    def test_assign(self):
        src = """
        from _test import spdb_interact

        def foo(x: int, session: str) -> int:
            y = x + 1
            spdb_interact(session)
            return y
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:6
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) y = 100
        (spdb) y
        type: i32
        100
        (spdb) z = y + x
        (spdb) z
        type: i32
        141
        (spdb) z + 1
        type: i32
        142
        (spdb) continue
        """
        mod = self.compile(src)
        # the assignment is visible to the function once we continue
        assert mod.foo(41, session) == 100

    def test_multiline(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> int:
            n = 5
            spdb_interact(session)
            return n
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:6
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) total = 0
        (spdb) for i in range(4):
        ...     total = total + i
        ...
        (spdb) total
        type: i32
        6
        (spdb) n = total + 10
        (spdb) continue
        """
        mod = self.compile(src)
        assert mod.foo(session) == 16

    def test_statement_error_is_atomic(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> int:
            n = 5
            spdb_interact(session)
            return n
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:6
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) n = 6
        (spdb) n = unknown_name
        *** NameError: name `unknown_name` is not defined
        (spdb) n
        type: i32
        6
        (spdb) continue
        """
        mod = self.compile(src)
        assert mod.foo(session) == 6

    def test_assign_in_selected_frame(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> int:
            a = 1
            return bar(a, session)

        def bar(a: int, session: str) -> int:
            b = 2
            spdb_interact(session)
            return a + b
        """
        session = f"""
        --- entering applevel debugger ---
           [1] test::bar at {self.filename}:10
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) b = 20
        (spdb) up
           [0] test::foo at {self.filename}:6
            |     return bar(a, session)
            |            |_____________|
        (spdb) a = 10
        (spdb) a
        type: i32
        10
        (spdb) down
           [1] test::bar at {self.filename}:10
            |     spdb_interact(session)
            |     |____________________|
        (spdb) b
        type: i32
        20
        (spdb) continue
        """
        mod = self.compile(src)
        # `a` was passed by value: only the frame of `bar` continues to run
        assert mod.foo(session) == 21

    def test_print_rejects_statements(self):
        src = """
        from _test import spdb_interact

        def foo(session: str) -> None:
            spdb_interact(session)
        """
        session = f"""
        --- entering applevel debugger ---
           [0] test::foo at {self.filename}:5
            |     spdb_interact(session)
            |     |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) print x = 3
        *** WIP: `print` only evaluates expressions
        (spdb) continue
        """
        mod = self.compile(src)
        mod.foo(session)

    def test_method_frame(self):
        src = """
        from _test import spdb_interact

        @struct
        class Point:
            x: i32
            y: i32

            def shifted(self: Point, dx: i32, session: str) -> i32:
                spdb_interact(session)
                return self.x + dx

        def foo(session: str) -> i32:
            p = Point(1, 2)
            return p.shifted(10, session)
        """
        session = f"""
        --- entering applevel debugger ---
           [1] test::Point::shifted at {self.filename}:10
            |         spdb_interact(session)
            |         |____________________|
        Stopped in the innermost frame (shown above): type `%help` for the list of commands, `continue` to resume.
        (spdb) dx = dx + 100
        (spdb) dx
        type: i32
        110
        (spdb) continue
        """
        mod = self.compile(src)
        assert mod.foo(session) == 111
