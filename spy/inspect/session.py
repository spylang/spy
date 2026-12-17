import re
import traceback
from dataclasses import dataclass, field
from typing import Literal, Optional

import py.path

from spy import ast
from spy.analyze.importing import ImportAnalyzer
from spy.backend.spy import resolve_pretty_rules
from spy.errors import SPyError
from spy.inspect.backend import MappingBackend
from spy.inspect.errors import format_error
from spy.inspect.nodes import OutputTree
from spy.parser import Parser
from spy.util import colors_coordinates
from spy.vm.vm import SPyVM

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


@dataclass
class Rendered:
    lines: list[str]
    # for each line, the 1-based number of the source line it comes from
    src_lines: list[Optional[int]]
    # the same lines with ANSI colors, if they have some (error messages)
    ansi: Optional[list[str]] = None
    # the nodes which are printed in `lines`, if we know them
    tree: Optional[OutputTree] = None

    def lines_of_src(self, src_line: int) -> list[int]:
        """
        Return the (0-based) indexes of the lines which come from the given (1-based)
        source line.
        """
        return [i for i, n in enumerate(self.src_lines) if n == src_line]


@dataclass
class Failure:
    """
    Why the module could not be compiled.

    A "compile error" is a mistake in the SPy program: `text` is the message of the
    compiler, with the ANSI colors which `spy` shows in the terminal, and `src_lines`
    tells which line of the source each line of the message points to. An "internal
    error" is a bug of the compiler or of this tool, and `text` is the Python traceback.
    """

    kind: Literal["compile error", "internal error"]
    text: str
    # for each line of `text`, the 1-based number of the source line it points to
    src_lines: dict[int, int] = field(default_factory=dict)
    # 1-based line of the source which caused the error, if known
    src_line: Optional[int] = None


class Session:
    """
    A module which was compiled and redshifted. It can be rendered many times with
    different pretty rules, without compiling it again.
    """

    def __init__(
        self,
        vm: Optional[SPyVM],
        modname: str,
        filename: str,
        failure: Optional[Failure] = None,
    ) -> None:
        self.vm = vm
        self.modname = modname
        self.filename = filename
        self.failure = failure
        # the colors of `spy colorize`: line -> [("first:last", color)]. It is None if
        # we don't have them, because the compilation failed
        self.colors: Optional[dict[int, list[tuple[str, str]]]] = None
        self.source_lines = open(filename).read().split("\n")
        # the AST of the source, as written by the user: it is None if it cannot be
        # parsed
        self.source_ast: Optional[ast.Module] = None
        try:
            self.source_ast = Parser.from_filename(filename).parse()
        except SPyError:
            pass

    @classmethod
    def from_file(cls, path: py.path.local) -> "Session":
        """
        Compile and redshift the module. This never raises: if the compilation fails,
        `failure` is set and `render()` shows the error.
        """
        modname = path.purebasename
        try:
            return cls._compile(path)
        except SPyError as e:
            e.add_traceback()
            text, src_lines = format_error(e.w_exc, str(path))
            failure = Failure("compile error", text, src_lines)
            # the primary annotation is the one which tells what is wrong
            for annotation in e.w_exc.annotations:
                if annotation.loc.filename == str(path):
                    failure.src_line = annotation.loc.line_start
                    break
            else:
                failure.src_line = next(iter(src_lines.values()), None)
        except Exception:
            failure = Failure("internal error", traceback.format_exc())
        return cls(None, modname, str(path), failure)

    @classmethod
    def _compile(cls, path: py.path.local) -> "Session":
        vm = SPyVM()
        vm.path.append(str(path.dirpath()))
        modname = path.purebasename
        importer = ImportAnalyzer(vm, modname, use_spyc=False)
        importer.astcompile_all()
        orig_mod = importer.getmod(modname)
        importer.import_all()
        vm.ast_color_map = {}
        vm.redshift(error_mode="eager")
        session = cls(vm, modname, orig_mod.filename)
        session.colors = colors_coordinates(orig_mod, vm.ast_color_map)
        return session

    def render_failure(self, failure: Failure) -> Rendered:
        ansi = failure.text.rstrip("\n").split("\n")
        lines = [ANSI_ESCAPE.sub("", l) for l in ansi]
        src_lines = [failure.src_lines.get(i) for i in range(len(lines))]
        is_colored = failure.kind == "compile error"
        return Rendered(lines, src_lines, ansi if is_colored else None)

    def render(
        self,
        rules: Optional[frozenset[str]] = None,
        overrides: Optional[dict[int, frozenset[str]]] = None,
    ) -> Rendered:
        """
        Render the module with the pretty `rules`. `overrides` maps a (1-based) source
        line to the rules to use for that line only.
        """
        if self.failure is not None:
            return self.render_failure(self.failure)
        assert self.vm is not None
        if rules is None:
            rules = resolve_pretty_rules()
        b = MappingBackend(self.vm, self.filename, rules, overrides)
        lines = b.build_lines(self.modname)
        while lines and lines[-1] == "":
            lines.pop()
        src_lines = [b.src_line_of.get(i) for i in range(len(lines))]
        return Rendered(lines, src_lines, tree=b.tree)
