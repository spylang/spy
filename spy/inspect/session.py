from dataclasses import dataclass
from typing import Optional

import py.path

from spy.analyze.importing import ImportAnalyzer
from spy.backend.spy import resolve_pretty_rules
from spy.inspect.backend import MappingBackend
from spy.vm.vm import SPyVM


@dataclass
class Rendered:
    lines: list[str]
    # for each line, the 1-based number of the source line it comes from
    src_lines: list[Optional[int]]

    def lines_of_src(self, src_line: int) -> list[int]:
        """
        Return the (0-based) indexes of the lines which come from the given (1-based)
        source line.
        """
        return [i for i, n in enumerate(self.src_lines) if n == src_line]


class Session:
    """
    A module which was compiled and redshifted. It can be rendered many times with
    different pretty rules, without compiling it again.
    """

    def __init__(self, vm: SPyVM, modname: str, filename: str) -> None:
        self.vm = vm
        self.modname = modname
        self.filename = filename
        self.source_lines = open(filename).read().split("\n")

    @classmethod
    def from_file(cls, path: py.path.local) -> "Session":
        vm = SPyVM()
        vm.path.append(str(path.dirpath()))
        modname = path.purebasename
        importer = ImportAnalyzer(vm, modname, use_spyc=False)
        importer.astcompile_all()
        filename = importer.getmod(modname).filename
        importer.import_all()
        vm.ast_color_map = {}
        vm.redshift(error_mode="eager")
        return cls(vm, modname, filename)

    def render(
        self,
        rules: Optional[frozenset[str]] = None,
        overrides: Optional[dict[int, frozenset[str]]] = None,
    ) -> Rendered:
        """
        Render the module with the pretty `rules`. `overrides` maps a (1-based) source
        line to the rules to use for that line only.
        """
        if rules is None:
            rules = resolve_pretty_rules()
        b = MappingBackend(self.vm, self.filename, rules, overrides)
        lines = b.build_lines(self.modname)
        while lines and lines[-1] == "":
            lines.pop()
        src_lines = [b.src_line_of.get(i) for i in range(len(lines))]
        return Rendered(lines, src_lines)
