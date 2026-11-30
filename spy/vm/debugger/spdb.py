"""
The SPy debugger ("spy pdb")
"""

import cmd
import inspect
import pdb
import sys
from pathlib import Path
from typing import IO, TYPE_CHECKING, Annotated, Any, Callable, Literal, Optional

from spy import ast
from spy.analyze.sym import Scope
from spy.astcompile import astcompile_interactive
from spy.doppler import DopplerFrame
from spy.errfmt import ErrorFormatter
from spy.errors import SPyError
from spy.location import Loc
from spy.parser import Parser
from spy.textbuilder import ColorFormatter
from spy.util import record_src_in_linecache
from spy.vm.astframe import AbstractFrame, ASTFrame
from spy.vm.b import BUILTINS, B
from spy.vm.classframe import ClassFrame
from spy.vm.debugger.interactive import FrameInputs, is_complete
from spy.vm.debugger.introspect import Introspector, is_help_request
from spy.vm.debugger.longlist import print_longlist
from spy.vm.debugger.terminal import readline_session, run_shell
from spy.vm.exc import TBEntry, W_Traceback
from spy.vm.modframe import ModFrame
from spy.vm.modules.operator import OP
from spy.vm.opspec import W_MetaArg
from spy.vm.w import W_Object

if TYPE_CHECKING:
    from spy.vm.vm import SPyVM

FILE = Optional[IO[str]]

# Default history file of `spdb`.
HISTORY_FILE = Path.home() / ".spdb_history"

CONT_PROMPT = "... "

# One-line introduction, printed when entering the debugger
INTRO = (
    "Stopped in the innermost frame (shown above): "
    "type `%help` for the list of commands, `continue` to resume."
)


def readline_line_buffer() -> str:
    try:
        import readline
    except ImportError:
        return ""
    return readline.get_line_buffer()


@BUILTINS.builtin_func
def w_breakpoint(vm: "SPyVM") -> None:
    spdb = make_spdb(vm)
    spdb.interaction()


def make_spdb(vm: "SPyVM", **kwargs: Any) -> "SPdb":
    # generate a fake traceback
    pyframe = sys._getframe().f_back.f_back  # type: ignore
    assert pyframe is not None
    w_tb = W_Traceback.from_py_frame(pyframe)
    spdb = SPdb(vm, w_tb, **kwargs)
    return spdb


def print_wam(
    vm: "SPyVM", wam_arg: W_MetaArg, *, file: FILE = None, use_colors: bool = True
) -> None:
    if file is None:
        file = sys.stdout
    w_T = vm.dynamic_type(wam_arg.w_val)
    w_static_T = wam_arg.w_static_T
    wam_s = vm.repr_wam(wam_arg, loc=Loc.here())
    s = vm.unwrap_str(wam_s.w_val)
    #
    color = ColorFormatter(use_colors=use_colors)
    T = w_T.fqn.human_name(vm)
    static_T = w_static_T.fqn.human_name(vm)
    if w_T is w_static_T:
        print(color.set("green", "type:"), T, file=file)
    else:
        print(color.set("green", "static type: "), static_T, file=file)
        print(color.set("green", "dynamic type:"), T, file=file)
    print(s, file=file)


class SPdb(cmd.Cmd):
    prompt = "(spdb🥸) "

    def __init__(
        self,
        vm: "SPyVM",
        w_tb: W_Traceback,
        *,
        stdin: FILE = None,
        stdout: FILE = None,
        use_colors: bool = True,
        history_file: Optional[Path] = HISTORY_FILE,
    ) -> None:
        super().__init__(stdin=stdin, stdout=stdout)
        if stdin is not None:
            self.use_rawinput = False
        # readline is set up by cmdloop(), see below
        self.completekey = None  # type: ignore[assignment]
        self.history_file = history_file
        # statements typed while a frame was selected, by index of frame
        self.frame_inputs: dict[int, FrameInputs] = {}
        self.use_colors = use_colors
        self.vm = vm
        self.w_tb = w_tb
        self.curindex = -1  # currently selected frame
        self.completion_matches: list[str] = []

    def interaction(self) -> None:
        print("--- entering applevel debugger ---", file=self.stdout)
        last = len(self.w_tb.entries) - 1
        self.select_frame(last)
        print(INTRO, file=self.stdout)
        self.cmdloop()

    def post_mortem(self) -> None:
        print("--- entering applevel debugger (post-mortem) ---", file=self.stdout)
        last = len(self.w_tb.entries) - 1
        self.select_frame(last)
        print(INTRO, file=self.stdout)
        try:
            self.cmdloop()
        except SPyError as e:
            if e.etype == "W_SPdbQuit":
                return
            raise

    def select_frame(self, i: int) -> None:
        assert 0 <= i < len(self.w_tb.entries)
        if self.curindex != i:
            self.curindex = i
            self.print_frame_info(i)

    def get_curframe(self) -> TBEntry:
        return self.w_tb.entries[self.curindex]

    def print_frame_info(self, i: int) -> None:
        f = self.w_tb.entries[i]
        errfmt = ErrorFormatter(use_colors=self.use_colors)
        errfmt.emit_frameinfo(f, index=i)
        print(errfmt.build(), end="", file=self.stdout)

    def error(self, msg: str) -> None:
        print("***", msg, file=self.stdout)

    def cmdloop(self, intro: Optional[str] = None) -> None:  # type: ignore[override]
        # cmd.Cmd sets up readline itself, but only for a `tab: complete` binding
        # which does not work with libedit, and it knows nothing about the history
        # file nor about restoring the readline state of whoever called us (e.g. the
        # REPL, if breakpoint() is called by code run in it).
        if not self.use_rawinput:
            return super().cmdloop(intro)
        with readline_session(self.complete, self.history_file):
            return super().cmdloop(intro)

    def default(self, line: str) -> None:
        self.run_input(line)

    def do_EOF(self, arg: str) -> bool:
        # Ctrl-D: same as `continue`. Not listed by `help`, see `command_groups`.
        print("", file=self.stdout)
        return True

    def do_continue(self, arg: str) -> bool:
        """continue

        Leave the debugger and continue the execution.
        """
        return True

    do_c = do_continue
    do_cont = do_continue

    def do_quit(self, arg: str) -> None:
        """quit

        Quit the debugger and abort the program.
        """
        raise SPyError("W_SPdbQuit", "")

    do_q = do_quit

    def do_where(self, arg: str) -> None:
        """where

        Print the stack trace (most recent frame last).
        """
        errfmt = ErrorFormatter(use_colors=self.use_colors)
        for i, f in enumerate(self.w_tb.entries):
            errfmt.emit_frameinfo(f, index=i, is_current=(i == self.curindex))
        print(errfmt.build(), end="", file=self.stdout)

    do_w = do_where
    do_bt = do_where

    def do_up(self, arg: str) -> None:
        """up [COUNT]

        Select an older frame, COUNT levels up (default: one).
        """
        if self.curindex == 0:
            self.error("Oldest frame")
            return
        try:
            count = int(arg or 1)
        except ValueError:
            self.error("Invalid frame count (%s)" % arg)
            return
        if count < 0:
            newframe = 0
        else:
            newframe = max(0, self.curindex - count)
        self.select_frame(newframe)

    do_u = do_up

    def do_down(self, arg: str) -> None:
        """down [COUNT]

        Select a newer frame, COUNT levels down (default: one).
        """
        if self.curindex + 1 == len(self.w_tb.entries):
            self.error("Newest frame")
            return
        try:
            count = int(arg or 1)
        except ValueError:
            self.error("Invalid frame count (%s)" % arg)
            return
        if count < 0:
            newframe = len(self.w_tb.entries) - 1
        else:
            newframe = min(len(self.w_tb.entries) - 1, self.curindex + count)
        self.select_frame(newframe)

    do_d = do_down

    def do_longlist(self, arg: str) -> None:
        """longlist

        Show the whole source of the selected function.
        """
        f = self.get_curframe()
        if f.kind in ("astframe", "dopplerframe"):
            spyframe = f.spyframe
            assert isinstance(spyframe, ASTFrame)
            # Get the function location and current location
            func_loc = spyframe.loc
            cur_loc = f.loc
            print_longlist(
                func_loc, cur_loc, use_colors=self.use_colors, file=self.stdout
            )
        else:
            print(f"longlist: unsupported kind: {f.kind}")

    do_list = do_longlist
    do_l = do_longlist
    do_ll = do_longlist

    def do_print(self, arg: str) -> None:
        """print EXPR

        Evaluate EXPR in the selected frame, show its value and type.

        Unlike a bare expression, it never runs statements.
        """
        self.run_input(arg, only_expr=True)

    do_p = do_print

    # === help and `%command` ===
    #
    # `help` is generated from the `do_*` methods: all the names bound to the same
    # function are aliases of one command (`do_l = do_longlist`), and each command
    # is also available with a `%` prefix (`%list`), which can never be mistaken for
    # a variable.

    def command_groups(self) -> list[tuple[str, list[str], Callable[..., Any]]]:
        """
        The commands as (canonical name, aliases, function), in definition order.
        The aliases are sorted from the shortest to the longest.
        """
        by_func: dict[Callable[..., Any], list[str]] = {}
        for attr in self.get_names():
            if attr.startswith("do_") and attr != "do_EOF":
                func = getattr(type(self), attr)
                by_func.setdefault(func, []).append(attr[3:])
        groups = []
        for func, names in by_func.items():
            canonical = func.__name__[3:]
            aliases = sorted(
                (n for n in names if n != canonical), key=lambda n: (len(n), n)
            )
            groups.append((canonical, aliases, func))
        groups.sort(key=lambda g: g[2].__code__.co_firstlineno)
        return groups

    @staticmethod
    def doc_parts(func: Callable[..., Any]) -> tuple[str, str, str]:
        """
        Split the docstring of a command in (usage, summary, whole description).
        """
        doc = inspect.cleandoc(func.__doc__ or "")
        usage, _, description = doc.partition("\n\n")
        summary = description.strip().split("\n")[0] if description else ""
        return usage.strip(), summary, description.strip()

    def find_command(
        self, name: str
    ) -> Optional[tuple[str, list[str], Callable[..., Any]]]:
        name = name.lstrip("%")
        for group in self.command_groups():
            if name == group[0] or name in group[1]:
                return group
        return None

    def do_help(self, arg: str) -> None:
        """help [COMMAND]

        List the commands, or describe COMMAND.
        """
        arg = arg.strip()
        if arg:
            self.print_command_help(arg)
            return
        out = self.stdout
        print("Commands (each one also works with a % prefix, e.g. %list):", file=out)
        print("", file=out)
        rows = []
        for canonical, aliases, func in self.command_groups():
            usage, summary, _ = self.doc_parts(func)
            args = (
                usage[len(canonical) :].strip() if usage.startswith(canonical) else ""
            )
            label = ", ".join([*aliases, canonical])
            rows.append((f"{label} {args}".strip(), summary))
        width = max(len(label) for label, _ in rows)
        for label, summary in rows:
            print(f"  {label:<{width}}  {summary}", file=out)
        print(
            """
Anything else is SPy code, run in the selected frame: an expression shows its
value; statements (also several lines, ended by an empty line) can assign local
variables. A variable hides a command of the same name (`c`, `d`...): type
`c` to read the variable, and `%c` to run the command.

  ?NAME, NAME?   describe a variable, a function or a module
  !COMMAND       run COMMAND in a shell
  Tab            complete a command, a name or an attribute (math.sq)
  Ctrl-D         same as continue

Type `help COMMAND` for the details of one command.""",
            file=out,
        )

    do_h = do_help

    def print_command_help(self, name: str) -> None:
        group = self.find_command(name)
        if group is None:
            self.error(
                f"No command `{name.lstrip('%')}`. Type `help` for the list of "
                f"commands, or `?{name.lstrip('%')}` to describe a variable."
            )
            return
        canonical, aliases, func = group
        usage, _, description = self.doc_parts(func)
        out = self.stdout
        print(usage, file=out)
        if aliases:
            print(f"Aliases: {', '.join(aliases)}", file=out)
        prefixed = ", ".join(f"%{n}" for n in [canonical, *aliases])
        print(f"With prefix: {prefixed}", file=out)
        print("", file=out)
        print(description, file=out)

    def run_command(self, text: str) -> bool:
        """
        Run a command typed with the % prefix (`text` is what follows the %).
        """
        name, _, arg = text.strip().partition(" ")
        func = getattr(type(self), "do_" + name, None) if name.isidentifier() else None
        if func is None or name == "EOF":
            self.error(
                f"Unknown command `%{name}`. Type `help` for the list of commands."
            )
            return False
        return bool(func(self, arg.strip()))

    # === evaluating expressions and running statements ===

    def read_continuation(self) -> Optional[str]:
        """
        Read one more line of a multi-line input. Return None at EOF.
        """
        if self.use_rawinput:
            return input(CONT_PROMPT)
        assert self.stdin is not None
        self.stdout.write(CONT_PROMPT)
        self.stdout.flush()
        line = self.stdin.readline()
        if not line:
            return None
        return line.rstrip("\r\n")

    def read_input(self, first_line: str) -> str:
        """
        Complete `first_line` with the following lines, like the REPL does: a block
        ends with an empty line.
        """
        buf = [first_line]
        src = first_line
        while not is_complete(src):
            try:
                line = self.read_continuation()
            except EOFError:
                line = None
            if line is None:
                break
            buf.append(line)
            src = "\n".join(buf)
        return src

    def parse_single_expr(self, src: str) -> Optional[ast.Expr]:
        """
        The expression, if `src` is a single expression statement.
        """
        try:
            filename = record_src_in_linecache(src, name="spdb-eval")
            stmt = Parser(src, filename).parse_single_stmt()
        except SPyError:
            return None  # several statements, or a syntax error reported later
        if isinstance(stmt, ast.StmtExpr):
            return stmt.value
        return None

    def get_frame_inputs(self) -> FrameInputs:
        f = self.get_curframe()
        spyframe = f.spyframe
        if f.kind != "astframe" or not isinstance(spyframe, ASTFrame):
            raise SPyError(
                "W_WIP",
                f"spdb: cannot run statements in a frame of kind `{f.kind}`",
            )
        if self.curindex not in self.frame_inputs:
            self.frame_inputs[self.curindex] = FrameInputs(spyframe, f.fqn.modname)
        return self.frame_inputs[self.curindex]

    def run_input(
        self, src: str, *, only_expr: bool = False, hidden_command: str = ""
    ) -> None:
        """
        Evaluate an expression and print its value, or run statements in the
        selected frame. `print` (`p`) only accepts an expression.

        `hidden_command` is the name of a command hidden by a variable: if `src`
        fails, we remind the user how to run the command.
        """
        try:
            self._run_input(src, only_expr=only_expr)
        except SPyError as e:
            etype = e.etype[2:]
            message = e.w_exc.message
            self.error(f"{etype}: {message}")
            if hidden_command:
                print(
                    f"    `{hidden_command}` is also a command, hidden by the "
                    f"variable of the same name: use `%{hidden_command}` to run it",
                    file=self.stdout,
                )
        except KeyboardInterrupt:
            print("\nKeyboardInterrupt", file=self.stdout)

    def _run_input(self, src: str, *, only_expr: bool) -> None:
        f = self.get_curframe()
        expr = self.parse_single_expr(src)
        if only_expr and expr is None:
            raise SPyError.simple(
                "W_WIP",
                "`print` only evaluates expressions",
                "this is not an expression",
                Loc.here(),
            )
        inputs = self.frame_inputs.get(self.curindex)
        if expr is not None and (inputs is None or not inputs.inputs):
            # no statement was typed in this frame: no need to compile again
            # the function, we can evaluate the expression in the existing frame
            # (the parser produces a "parsed"-stage expression, but the frame can
            # only evaluate astcompiled nodes: run the astcompile pass on the fly,
            # resolving names against the scope which is/was active in the frame)
            expr = astcompile_interactive(expr, f.scope)
            wam = f.spyframe.eval_expr(expr)
            print_wam(self.vm, wam, file=self.stdout, use_colors=self.use_colors)
            return

        if expr is None:
            src = self.read_input(src)
            if not src.strip():
                return
        inputs = self.get_frame_inputs()
        res = inputs.run(src, commit=expr is None)
        if expr is not None:
            assert res is not None
            print_wam(self.vm, res, file=self.stdout, use_colors=self.use_colors)
        elif res is not None and res.w_val is not B.w_None:
            print_wam(self.vm, res, file=self.stdout, use_colors=self.use_colors)

    # === tab completion and ? help ===
    #
    # Same behavior as in the REPL (see spy.vm.debugger.introspect), but on the
    # currently selected frame.

    def introspector(self) -> Introspector:
        f = self.get_curframe()
        return Introspector(self.vm, f.spyframe, f.fqn.modname)

    def onecmd(self, line: str) -> bool:
        # `?name` and `name?` must be intercepted before cmd.Cmd, which would turn
        # `?` into `help`. We don't define a `do_inspect` command, so that it does not
        # hide a variable called `inspect`.
        stripped = line.strip()
        if stripped.startswith("%"):
            return self.run_command(stripped[1:])
        if stripped.startswith("!"):
            # same reason as for `?`: no `do_shell`, which would hide a variable
            self.run_shell(stripped)
            return False
        if stripped.startswith("?") or is_help_request(stripped):
            name = stripped.lstrip("?").rstrip("?").strip()
            self.print_help(name)
            return False
        # a variable wins over a command with the same name (`c`, `d`, `p`...): the
        # command is still available with the % prefix
        cmd_name = self.parseline(line)[0]
        if (
            cmd_name
            and hasattr(type(self), "do_" + cmd_name)
            and self.is_variable(cmd_name)
        ):
            self.run_input(line, hidden_command=cmd_name)
            return False
        return super().onecmd(line)

    def is_variable(self, name: str) -> bool:
        try:
            return self.introspector().is_variable(name)
        except Exception:
            # e.g. a frame in which we cannot run code: commands only
            return False

    def run_shell(self, line: str) -> None:
        try:
            run_shell(line, out=self.stdout)
        except KeyboardInterrupt:
            print("\nKeyboardInterrupt", file=self.stdout)

    def print_help(self, name: str) -> None:
        if not name:
            print("usage: ?NAME or NAME?", file=self.stdout)
            return
        try:
            print(self.introspector().inspect(name), file=self.stdout)
        except SPyError as e:
            self.error(f"{e.etype[2:]}: {e.w_exc.message}")

    def complete_commands(self, text: str) -> list[str]:
        """
        Complete a `%command`: all the command names (canonical and aliases)
        with the `%` prefix, e.g. `%c` -> %c, %cont, %continue.
        """
        return sorted(
            f"%{name}"
            for canonical, aliases, _ in self.command_groups()
            for name in (canonical, *aliases)
            if f"%{name}".startswith(text)
        )

    def complete(self, text: str, state: int) -> Optional[str]:  # type: ignore[override]
        """
        Called by readline: complete the commands (at the beginning of the line) and
        the names visible in the current frame.
        """
        if state == 0:
            try:
                if text.startswith("%"):
                    names = self.complete_commands(text)
                else:
                    names = self.introspector().complete(text)
                    line = readline_line_buffer()
                    if line.lstrip() in (text, "%" + text):  # completing the first word
                        cmds = {
                            n[3:]
                            for n in self.get_names()
                            if n.startswith("do_") and n != "do_EOF"
                        }
                        names = sorted(
                            set(names) | {c for c in cmds if c.startswith(text)}
                        )
            except Exception:
                # readline must never die because of a completion error
                names = []
            self.completion_matches = names
        if 0 <= state < len(self.completion_matches):
            return self.completion_matches[state]
        return None
