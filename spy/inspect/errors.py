from spy.errfmt import Annotation, ErrorFormatter
from spy.vm.exc import TBEntry, W_Exception


class MappingErrorFormatter(ErrorFormatter):
    """
    An ErrorFormatter which remembers, for each output line, the line of `filename`
    which it points to: each frame of the traceback and each annotation has a Loc.

    The lines which do not point to a location of `filename` are not in `src_line_of`.
    """

    def __init__(self, filename: str) -> None:
        super().__init__(use_colors=True)
        self.filename = filename
        self.src_line_of: dict[int, int] = {}

    def _current_index(self) -> int:
        # the last element of `out.lines` is the line which is being written
        return len(self.out.lines) - 1

    def _tag(self, start: int, end: int, filename: str, line: int) -> None:
        if filename == self.filename:
            for i in range(start, end):
                self.src_line_of[i] = line

    def emit_frameinfo(
        self, f: TBEntry, *, index: int | None = None, is_current: bool = False
    ) -> None:
        start = self._current_index()
        super().emit_frameinfo(f, index=index, is_current=is_current)
        self._tag(start, self._current_index(), f.loc.filename, f.loc.line_start)

    def emit_annotation(self, ann: Annotation) -> None:
        start = self._current_index()
        super().emit_annotation(ann)
        # the last line is the blank one which separates two annotations
        end = self._current_index() - 1
        self._tag(start, end, ann.loc.filename, ann.loc.line_start)


def format_error(w_exc: W_Exception, filename: str) -> tuple[str, dict[int, int]]:
    """
    Format `w_exc` like `spy` does in the terminal, with ANSI colors. Return the text
    and the mapping from the (0-based) lines of the text to the (1-based) lines of
    `filename`.
    """
    fmt = MappingErrorFormatter(filename)
    fmt.emit_exception(w_exc)
    return fmt.build(), fmt.src_line_of
