import sys
import textwrap

import py.path
import pytest
from typer.testing import CliRunner

from spy.cli import app
from spy.inspect.app import InspectApp

if sys.platform == "emscripten":
    # see also the same skip in spy/tests/test_cli.py
    pytest.skip("Doesn't work on Emscripten", allow_module_level=True)


class TestCLI:
    def test_inspect_runs_the_app(
        self, tmpdir: py.path.local, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        f = tmpdir.join("test.spy")
        f.write(
            textwrap.dedent("""
        def main() -> None:
            print("hello")
        """)
        )
        started: list[InspectApp] = []

        async def fake_run_async(self: InspectApp) -> None:
            started.append(self)

        monkeypatch.setattr(InspectApp, "run_async", fake_run_async)
        res = CliRunner().invoke(app, ["inspect", str(f)])
        assert res.exit_code == 0
        assert len(started) == 1
        assert started[0].session.modname == "test"

    def test_inspect_compile_error(
        self, tmpdir: py.path.local, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        f = tmpdir.join("test.spy")
        f.write(
            textwrap.dedent("""
        def main() -> None:
            x: i32 = "hello"
        """)
        )
        started: list[InspectApp] = []

        async def fake_run_async(self: InspectApp) -> None:
            started.append(self)

        monkeypatch.setattr(InspectApp, "run_async", fake_run_async)
        res = CliRunner().invoke(app, ["inspect", str(f)])
        # the error is shown by the app
        assert res.exit_code == 0
        assert len(started) == 1
        failure = started[0].session.failure
        assert failure is not None and failure.kind == "compile error"

    def test_inspect_show_keys(
        self, tmpdir: py.path.local, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        f = tmpdir.join("test.spy")
        f.write("def main() -> None:\n    pass\n")
        started: list[InspectApp] = []

        async def fake_run_async(self: InspectApp) -> None:
            started.append(self)

        monkeypatch.setattr(InspectApp, "run_async", fake_run_async)
        CliRunner().invoke(app, ["inspect", str(f)])
        res = CliRunner().invoke(app, ["inspect", "--show-keys", str(f)])
        assert res.exit_code == 0
        assert [a.show_keys for a in started] == [False, True]
