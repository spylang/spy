import importlib.util
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import spy.kernel
from spy.cli import app

HAS_JUPYTER = (
    importlib.util.find_spec("ipykernel") is not None
    and importlib.util.find_spec("jupyter_client") is not None
)


@pytest.mark.skipif(
    importlib.util.find_spec("jupyter_client") is None,
    reason="needs jupyter_client",
)
class TestInstallKernel:
    """
    `spy self install-kernel`: register the "spy" kernelspec.
    """

    def test_install_in_prefix(self, tmp_path):
        res = CliRunner().invoke(
            app, ["self", "install-kernel", "--prefix", str(tmp_path)]
        )
        assert res.exit_code == 0, res.output
        spec = json.loads(
            (tmp_path / "share/jupyter/kernels/spy/kernel.json").read_text()
        )
        # unlike the spec shipped in the wheel, argv holds the absolute path of
        # the interpreter which runs `spy`
        assert spec["argv"][0] == sys.executable
        assert spec["display_name"] == "SPy"

    def test_options_are_exclusive(self, tmp_path):
        res = CliRunner().invoke(
            app, ["self", "install-kernel", "--system", "--prefix", str(tmp_path)]
        )
        assert res.exit_code != 0
        assert "mutually exclusive" in res.output


@pytest.mark.skipif(
    not HAS_JUPYTER, reason="ipykernel/jupyter_client are not installed"
)
class TestJupyterKernel:
    """
    End-to-end test of spy/kernel/kernel.py, which maps the Jupyter protocol onto
    KernelSession (tested in test_session.py): start a real kernel process and
    talk to it with jupyter_client. jupyterlab is NOT needed.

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

    def test_protocol(self, kc):
        # a kernel takes seconds to start: one test for the whole protocol
        content, msgs = self.run_cell(
            kc, "%%module\ndef square(x: i32) -> i32:\n    return x * x\n"
        )
        assert content["status"] == "ok"

        # execute_result and stream
        content, msgs = self.run_cell(kc, 'print("hello")\nsquare(3)')
        assert content["status"] == "ok"
        streams = [m["content"] for m in msgs if m["msg_type"] == "stream"]
        assert streams == [{"name": "stdout", "text": "hello\n"}]
        results = [m for m in msgs if m["msg_type"] == "execute_result"]
        assert results[0]["content"]["data"]["text/plain"] == "9"

        # an error raised by SPy code has a traceback...
        content, msgs = self.run_cell(kc, "nosuchname")
        assert content["status"] == "error"
        assert content["ename"] == "NameError"
        errors = [m for m in msgs if m["msg_type"] == "error"]
        assert "<repl>" in "\n".join(errors[0]["content"]["traceback"])
        # ... one created by the kernel itself doesn't
        content, _ = self.run_cell(kc, "%%module\nx = 1\n")
        assert content["status"] == "error"
        assert "%reset" in content["evalue"]

        rep = self.shell_reply(
            kc, "is_complete_request", {"code": "for i in range(3):"}
        )
        assert rep["status"] == "incomplete"
        assert rep["indent"] == "    "

        rep = self.shell_reply(
            kc, "complete_request", {"code": "squa", "cursor_pos": 4}
        )
        assert rep["matches"] == ["square"]
        assert (rep["cursor_start"], rep["cursor_end"]) == (0, 4)

        request = {"cursor_pos": 6, "detail_level": 0}
        rep = self.shell_reply(kc, "inspect_request", {"code": "square", **request})
        assert rep["found"] is True
        assert "def square(i32) -> i32" in rep["data"]["text/plain"]
        rep = self.shell_reply(kc, "inspect_request", {"code": "nosuch", **request})
        assert rep["found"] is False
