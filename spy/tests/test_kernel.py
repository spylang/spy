import importlib.util
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

import spy.kernel
from spy.kernel.session import KernelSession
from spy.vm.vm import SPyVM

HAS_JUPYTER = (
    importlib.util.find_spec("ipykernel") is not None
    and importlib.util.find_spec("jupyter_client") is not None
)


def make_session() -> KernelSession:
    return KernelSession(SPyVM(), use_spyc=False)


class TestExecute:
    def test_plain_cells_run_in_main_scope(self):
        ks = make_session()
        assert ks.session.mode == "module"
        res = ks.execute("1 + 2")
        assert res.status == "ok"
        assert res.result == "3"
        assert ks.session.mode == "main"
        assert ks.execute("x = 3").result is None
        assert ks.execute("x * x").result == "9"

    def test_module_cells_accumulate_in_the_prelude(self):
        ks = make_session()
        res = ks.execute("%%module\ndef square(x: i32) -> i32:\n    return x * x\n")
        assert res.status == "ok"
        assert ks.session.mode == "module"  # nothing ran yet
        assert ks.execute("%%module\nimport math\n").status == "ok"
        # a plain cell switches to main scope, where the prelude is visible
        assert ks.execute("square(4)").result == "16"
        assert ks.execute("math.sqrt(16.0)").result == "4.0"

    def test_module_cell_after_main_scope_is_an_error(self):
        ks = make_session()
        ks.execute("1 + 1")
        res = ks.execute("%%module\ndef f() -> None:\n    pass\n")
        assert res.status == "error"
        assert res.error is not None
        assert "%reset" in res.error.w_exc.message

    def test_module_cell_error_leaves_the_prelude_unchanged(self):
        ks = make_session()
        res = ks.execute("%%module\nprint(1)\n")
        assert res.status == "error"
        assert res.error is not None
        assert res.error.etype == "W_ParseError"
        assert "print(1)" not in ks.session.prelude

    def test_unknown_cell_magic(self):
        ks = make_session()
        res = ks.execute("%%frobnicate\nx = 1\n")
        assert res.status == "error"
        assert res.error is not None
        assert "unknown cell magic" in res.error.w_exc.message

    def test_print_is_captured_as_stream(self):
        ks = make_session()
        res = ks.execute('print("hello", 42)')
        assert res.status == "ok"
        assert res.result is None
        assert res.stream == [("stdout", "hello 42\n")]

    def test_result_is_a_mime_bundle(self):
        ks = make_session()
        res = ks.execute("[1, 2, 3]")
        assert res.result == "[1, 2, 3]"
        assert res.data == {"text/plain": "[1, 2, 3]"}
        assert ks.execute("x = 1").data == {}

    def test_rich_display(self):
        ks = make_session()
        ks.execute(
            "%%module\n"
            "@struct\n"
            "class Point:\n"
            "    x: i32\n"
            "    y: i32\n"
            "\n"
            "    def _repr_html_(self) -> str:\n"
            '        return "<b>Point</b>"\n'
            "\n"
            "    def _repr_markdown_(self) -> str:\n"
            '        return "**Point**"\n'
        )
        res = ks.execute("Point(1, 2)")
        assert res.status == "ok"
        assert res.data["text/html"] == "<b>Point</b>"
        assert res.data["text/markdown"] == "**Point**"
        # the plain repr is always there, for the frontends which cannot render
        assert res.data["text/plain"] == res.result
        assert "text/latex" not in res.data

    def test_rich_display_ignores_wrong_signature_and_errors(self):
        ks = make_session()
        ks.execute(
            "%%module\n"
            "@struct\n"
            "class Point:\n"
            "    x: i32\n"
            "\n"
            "    def _repr_html_(self, a: i32) -> str:\n"
            '        return "<b>no</b>"\n'
            "\n"
            "    def _repr_markdown_(self) -> str:\n"
            "        return str(1 // 0)\n"
            "\n"
            "    def _repr_latex_(self) -> i32:\n"
            "        return 1\n"
        )
        res = ks.execute("Point(1)")
        assert res.status == "ok"
        assert list(res.data) == ["text/plain"]

    def test_error(self):
        ks = make_session()
        res = ks.execute("undefined_name")
        assert res.status == "error"
        assert res.error is not None
        assert res.error.etype == "W_NameError"
        assert "<repl>" in res.error.format(use_colors=False)
        # a failed cell does not kill the session
        assert ks.execute("1 + 1").result == "2"

    def test_empty_cell(self):
        ks = make_session()
        assert ks.execute("").status == "ok"
        assert ks.execute("  \n").status == "ok"

    def test_reset(self):
        ks = make_session()
        ks.execute("x = 3")
        res = ks.execute("%reset")
        assert res.status == "ok"
        assert ks.session.mode == "module"
        # `x` was forgotten: the plain cell re-enters main scope, then fails
        res = ks.execute("x")
        assert res.status == "error"
        assert res.error is not None
        assert res.error.etype == "W_NameError"

    def test_commands(self):
        ks = make_session()
        res = ks.execute("%load")
        assert res.status == "error"
        assert res.error is not None
        assert "usage" in res.error.w_exc.message
        assert ks.execute("%main").status == "ok"
        assert ks.session.mode == "main"
        # %main and %load are only available in module scope
        for cmd in ("%main", "%load foo.spy"):
            res = ks.execute(cmd)
            assert res.status == "error"
            assert res.error is not None
            assert "module scope" in res.error.w_exc.message
        res = ks.execute("%frobnicate")
        assert res.status == "error"
        assert res.error is not None
        assert "unknown command" in res.error.w_exc.message

    def test_load(self, tmp_path):
        f = tmp_path / "mymod.spy"
        f.write_text("def cube(x: i32) -> i32:\n    return x * x * x\n")
        ks = make_session()
        res = ks.execute("%load /does/not/exist.spy")
        assert res.status == "error"
        assert res.error is not None
        assert "cannot load" in res.error.w_exc.message
        assert ks.execute(f"%load {f}").status == "ok"
        # the plain cell switches to main scope, where `cube` is visible
        assert ks.execute("cube(3)").result == "27"


class TestIsComplete:
    def test_is_complete(self):
        ks = make_session()
        assert ks.is_complete("x = 1") == ("complete", "")
        assert ks.is_complete("for i in range(3):\n    print(i)\n") == ("complete", "")
        assert ks.is_complete("for i in range(3):") == ("incomplete", "    ")
        # not valid Python: "complete", so that execute reports the real error
        assert ks.is_complete("x = = 1") == ("complete", "")
        # cell magics are checked on their body, commands are single-line
        assert ks.is_complete("%%module\ndef f(x: i32) -> i32:") == (
            "incomplete",
            "    ",
        )
        assert ks.is_complete("%%module\ndef f(x: i32) -> i32:\n    return x\n") == (
            "complete",
            "",
        )
        assert ks.is_complete("%reset") == ("complete", "")


class TestCompleteAndInspect:
    def test_complete(self):
        ks = make_session()
        ks.execute(
            "%%module\nimport math\n\ndef square(x: i32) -> i32:\n    return x * x\n"
        )
        ks.execute("%main")
        assert ks.complete("squ", 3) == (["square"], 0, 3)
        assert ks.complete("math.sq", 7) == (["math.sqrt"], 0, 7)
        # the cursor can be in the middle of the cell
        assert ks.complete("square(4) + sq", 14) == (["square"], 12, 14)
        # locals of the main scope are visible
        ks.execute("x = 3")
        assert ks.complete("x", 1) == (["x"], 0, 1)

    def test_inspect(self):
        ks = make_session()
        ks.execute("%%module\ndef square(x: i32) -> i32:\n    return x * x\n")
        ks.execute("%main")
        out = ks.inspect("square", 6)
        assert out is not None
        assert "def square(i32) -> i32" in out
        assert ks.inspect("nosuch", 6) is None
        assert ks.inspect("1 + 1", 5) is None  # the cursor is not on a name


@pytest.mark.skipif(
    not HAS_JUPYTER, reason="ipykernel/jupyter_client are not installed"
)
class TestJupyterKernel:
    """
    End-to-end tests: start a real kernel process and talk to it with
    jupyter_client. jupyterlab is NOT needed: jupyter_client drives the
    kernel over ZMQ, in-process.

    The "spy" kernelspec shipped in spy/kernel/kernelspec is installed into a
    tmp dir (with sys.executable instead of "python", so that the test does
    not depend on PATH): this works also with an editable install of spylang,
    which does not install data-files.
    """

    @pytest.fixture
    def kc(self, tmp_path):
        from jupyter_client.kernelspec import KernelSpecManager
        from jupyter_client.manager import KernelManager

        src = Path(spy.kernel.__file__).parent / "kernelspec"
        dest = tmp_path / "kernels" / "spy"
        shutil.copytree(src, dest)
        spec = json.loads((dest / "kernel.json").read_text())
        spec["argv"][0] = sys.executable
        (dest / "kernel.json").write_text(json.dumps(spec))
        ksm = KernelSpecManager()
        ksm.kernel_dirs.insert(0, str(tmp_path / "kernels"))
        km = KernelManager(kernel_name="spy", kernel_spec_manager=ksm)
        km.start_kernel()
        client = km.client()
        client.start_channels()
        try:
            client.wait_for_ready(timeout=60)
            yield client
        finally:
            client.stop_channels()
            km.shutdown_kernel(now=True)

    def run_cell(
        self, kc: Any, code: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        msgs: list[dict[str, Any]] = []
        reply: dict[str, Any] = kc.execute_interactive(
            code, timeout=60, output_hook=msgs.append
        )
        return reply["content"], msgs

    def shell_reply(
        self, kc: Any, msg_type: str, content: dict[str, Any]
    ) -> dict[str, Any]:
        msg = kc.session.msg(msg_type, content)
        kc.shell_channel.send(msg)
        reply: dict[str, Any] = kc._recv_reply(msg["header"]["msg_id"], timeout=60)
        return reply["content"]

    def test_kernelspec(self):
        # the spec shipped with spylang: pip install puts it into
        # <prefix>/share/jupyter/kernels/spy (see [tool.setuptools.data-files]
        # in pyproject.toml), so that `jupyter kernelspec list` shows "SPy"
        spec = json.loads(
            (
                Path(spy.kernel.__file__).parent / "kernelspec" / "kernel.json"
            ).read_text()
        )
        assert spec["display_name"] == "SPy"
        assert spec["argv"] == ["python", "-m", "spy.kernel", "-f", "{connection_file}"]

    def test_execute_result(self, kc):
        content, msgs = self.run_cell(kc, "1 + 2")
        assert content["status"] == "ok"
        results = [m for m in msgs if m["msg_type"] == "execute_result"]
        assert len(results) == 1
        assert results[0]["content"]["data"]["text/plain"] == "3"

    def test_module_cell_then_main_cell(self, kc):
        content, _ = self.run_cell(
            kc, "%%module\ndef square(x: i32) -> i32:\n    return x * x\n"
        )
        assert content["status"] == "ok"
        content, msgs = self.run_cell(kc, "x = 3\nsquare(x) + 1")
        assert content["status"] == "ok"
        result = [m for m in msgs if m["msg_type"] == "execute_result"][0]
        assert result["content"]["data"]["text/plain"] == "10"

    def test_print_goes_to_the_stream(self, kc):
        content, msgs = self.run_cell(kc, 'print("hello")')
        assert content["status"] == "ok"
        streams = [m for m in msgs if m["msg_type"] == "stream"]
        assert [m["content"] for m in streams] == [
            {"name": "stdout", "text": "hello\n"}
        ]

    def test_error(self, kc):
        content, msgs = self.run_cell(kc, "nosuchname")
        assert content["status"] == "error"
        assert content["ename"] == "NameError"
        errors = [m for m in msgs if m["msg_type"] == "error"]
        assert errors
        assert "<repl>" in "\n".join(errors[0]["content"]["traceback"])

    def test_module_cell_after_main_scope(self, kc):
        self.run_cell(kc, "1 + 1")
        content, _ = self.run_cell(kc, "%%module\nx = 1\n")
        assert content["status"] == "error"
        assert "%reset" in content["evalue"]

    def test_reset(self, kc):
        self.run_cell(kc, "x = 3")
        content, _ = self.run_cell(kc, "%reset")
        assert content["status"] == "ok"
        content, _ = self.run_cell(kc, "x")
        assert content["status"] == "error"
        assert content["ename"] == "NameError"

    def test_is_complete(self, kc):
        rep = self.shell_reply(
            kc, "is_complete_request", {"code": "for i in range(3):"}
        )
        assert rep["status"] == "incomplete"
        assert rep["indent"] == "    "
        rep = self.shell_reply(kc, "is_complete_request", {"code": "x = 1"})
        assert rep["status"] == "complete"

    def test_complete(self, kc):
        self.run_cell(kc, "%%module\nimport math\n")
        self.run_cell(kc, "%main")
        rep = self.shell_reply(
            kc, "complete_request", {"code": "math.sq", "cursor_pos": 7}
        )
        assert rep["matches"] == ["math.sqrt"]
        assert rep["cursor_start"] == 0
        assert rep["cursor_end"] == 7

    def test_inspect(self, kc):
        self.run_cell(kc, "%%module\ndef square(x: i32) -> i32:\n    return x * x\n")
        self.run_cell(kc, "%main")
        rep = self.shell_reply(
            kc,
            "inspect_request",
            {"code": "square", "cursor_pos": 6, "detail_level": 0},
        )
        assert rep["found"] is True
        assert "def square(i32) -> i32" in rep["data"]["text/plain"]
        rep = self.shell_reply(
            kc,
            "inspect_request",
            {"code": "nosuch", "cursor_pos": 6, "detail_level": 0},
        )
        assert rep["found"] is False


@pytest.mark.skipif(not HAS_JUPYTER, reason="needs jupyter_client")
class TestInstallKernel:
    def test_install_in_prefix(self, tmp_path):
        from typer.testing import CliRunner

        from spy.cli import app

        res = CliRunner().invoke(app, ["install-kernel", "--prefix", str(tmp_path)])
        assert res.exit_code == 0, res.output
        spec = json.loads(
            (tmp_path / "share/jupyter/kernels/spy/kernel.json").read_text()
        )
        # unlike the spec shipped in the wheel, argv holds the absolute path of
        # the interpreter which runs `spy`
        assert spec["argv"] == [
            sys.executable,
            "-m",
            "spy.kernel",
            "-f",
            "{connection_file}",
        ]
        assert spec["display_name"] == "SPy"
        assert spec["language"] == "spy"

    def test_options_are_exclusive(self, tmp_path):
        from typer.testing import CliRunner

        from spy.cli import app

        res = CliRunner().invoke(
            app, ["install-kernel", "--system", "--prefix", str(tmp_path)]
        )
        assert res.exit_code != 0
        assert "mutually exclusive" in res.output
