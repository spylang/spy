import os
import re
import select
import subprocess
import sys
import time
from pathlib import Path

import pytest

from spy.vm.debugger.lineedit import PlainEditor

UP = "\x1bOA"  # pyrepl puts the terminal in application mode


def test_read_block():
    lines = iter(["for i in x:", "    y", "", "z"])
    prompts = []

    def read_line(prompt):
        prompts.append(prompt)
        return next(lines)

    def more_lines(text):
        return text.startswith("for") and not text.endswith("\n")

    editor = PlainEditor(read_line)
    assert editor.read_block("a ", "b ", more_lines) == "for i in x:\n    y\n"
    assert editor.read_block("a ", "b ", more_lines) == "z"
    assert prompts == ["a ", "b ", "b ", "a "]


def run_ispy_in_pty(home: Path, keys: list[str]) -> list[str]:
    """
    Run `ispy` in a pseudo-terminal, type `keys` and return the displayed lines.

    After each key we wait for the REPL to react (every key makes it print
    something), then for the output to be quiet, instead of sleeping.
    """
    import pty

    master, slave = pty.openpty()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from spy.cli import ispy_entry_point; ispy_entry_point()",
        ],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env={**os.environ, "HOME": str(home), "TERM": "xterm"},
        start_new_session=True,
    )
    os.close(slave)
    out = b""

    def read_some(timeout: float) -> bool:
        nonlocal out
        ready, _, _ = select.select([master], [], [], timeout)
        if not ready:
            return False
        try:
            data = os.read(master, 4096)
        except OSError:
            return False
        out += data
        return bool(data)

    def wait_reaction(quiet: float = 0.05, timeout: float = 20) -> None:
        end = time.time() + timeout
        while not read_some(0.02) and time.time() < end:
            pass
        while read_some(quiet):
            pass

    try:
        wait_reaction()  # the intro and the first prompt
        for key in keys:
            os.write(master, key.encode())
            wait_reaction()
        if keys and keys[-1].startswith("exit"):
            proc.wait(timeout=20)  # the history is saved at exit
    finally:
        proc.kill()
        proc.wait()
        os.close(master)
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[=>]", "", out.decode(errors="replace"))
    return [line.strip() for line in text.splitlines()]


@pytest.mark.skipif(sys.platform == "win32", reason="needs a pseudo-terminal")
class TestPyreplEditor:
    def test_multiline_block_and_history(self, tmp_path):
        keys = [
            "%main\r",
            "x = 0\r",
            "for i in [1, 2, 3]:\r",
            "    x += i\r",
            "\r",  # a blank line ends the block
            "x\r",
            UP,
            UP,  # recall the whole `for` block, as one history entry
            "\r",
            "x\r",
            "exit\r",
        ]
        out = run_ispy_in_pty(tmp_path, keys)
        assert "6" in out
        assert "12" in out  # the recalled block ran again
        history = (tmp_path / ".ispy_history").read_bytes().decode()
        block = "for i in [1, 2, 3]:\r\n    x += i\r\n\n"
        assert history == f"%main\nx = 0\n{block}x\n{block}x\nexit\n"

    def test_history_is_loaded(self, tmp_path):
        (tmp_path / ".ispy_history").write_text("%main\nx = 41\n")
        out = run_ispy_in_pty(tmp_path, [UP])
        # the last entry of the history file is recalled at the prompt
        assert "module>>> x = 41" in out
