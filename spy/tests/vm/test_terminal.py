import readline

from spy.vm.debugger.terminal import readline_session


class TestReadlineSession:
    def test_restores_the_state_of_the_caller(self, tmp_path):
        # e.g. `breakpoint()` called by code run in the REPL
        def outer(text: str, state: int) -> None:
            return None

        def inner(text: str, state: int) -> None:
            return None

        hf = tmp_path / "history"
        readline.clear_history()
        readline.add_history("outer")
        readline.set_completer(outer)

        with readline_session(inner, hf):
            assert readline.get_completer() is inner
            assert readline.get_current_history_length() == 0
            readline.add_history("inner")

        assert readline.get_completer() is outer
        assert readline.get_current_history_length() == 1
        assert readline.get_history_item(1) == "outer"
        assert "inner" in hf.read_text()
