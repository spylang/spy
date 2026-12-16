from rich.segment import Segment
from rich.style import Style
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.geometry import Size
from textual.scroll_view import ScrollView
from textual.strip import Strip

from spy.inspect.session import Session


class CodePane(ScrollView):
    """
    A read-only, scrollable view of some lines of text.
    """

    def __init__(self, lines: list[str], *, id: str) -> None:
        super().__init__(id=id)
        self.lines = lines
        width = max((len(line) for line in lines), default=0)
        self.virtual_size = Size(width, len(lines))

    def render_line(self, y: int) -> Strip:
        _, scroll_y = self.scroll_offset
        idx = y + scroll_y
        if idx >= len(self.lines):
            return Strip.blank(self.size.width)
        strip = Strip([Segment(self.lines[idx], Style())])
        scroll_x, _ = self.scroll_offset
        return strip.crop(scroll_x, scroll_x + self.size.width).extend_cell_length(
            self.size.width
        )


class InspectApp(App[None]):
    CSS = """
    CodePane { width: 1fr; height: 100%; }
    #source { border-right: solid $primary; }
    """

    def __init__(self, session: Session) -> None:
        super().__init__()
        self.session = session

    def compose(self) -> ComposeResult:
        rendered = self.session.render()
        with Horizontal():
            yield CodePane(self.session.source_lines, id="source")
            yield CodePane(rendered.lines, id="redshift")
