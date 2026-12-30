import json
import re
import subprocess
import sys
import textwrap
from subprocess import getstatusoutput
from typing import Any

import pytest
from typer.testing import CliRunner

import spy
from spy.cli import app
from spy.tests.test_highlight import ansi_to_readable
from spy.textbuilder import decolorize

IS_DARWIN = sys.platform == "darwin"

PYODIDE_EXE = spy.ROOT.dirpath().join("pyodide", "venv", "bin", "python")
if not PYODIDE_EXE.exists():
    PYODIDE_EXE = None  # type: ignore

if sys.platform == "emscripten":
    pytest.skip("Doesn't work on Emscripten", allow_module_level=True)


def flat(output: str) -> str:
    """
    Make a CLI error message easy to grep: typer draws errors in a box and
    wraps long lines, so drop the box and collapse whitespace.
    """
    return " ".join(re.sub(r"[│╭╮╰╯─]", " ", decolorize(output)).split())


@pytest.mark.usefixtures("init")
class TestMain:
    tmpdir: Any

    def write(self, filename: str, src: str) -> Any:
        src = textwrap.dedent(src)
        srcfile = self.tmpdir.join(filename)
        srcfile.write(src)
        return srcfile

    @pytest.fixture
    def init(self, tmpdir):
        self.tmpdir = tmpdir
        self.runner = CliRunner()
        src = """
        def main() -> None:
            var msg = "hello world"
            print(msg)
        """
        self.main_spy = self.write("main.spy", src)

    def run(self, *args: Any, decolorize_stdout=True) -> Any:
        args2 = [str(arg) for arg in args]
        print("run: spy %s" % " ".join(args2))
        res = self.runner.invoke(app, args2)
        print(res.stdout)
        if res.exit_code != 0:
            raise res.exception  # type: ignore
        return res, decolorize(res.stdout) if decolorize_stdout else res.stdout

    def run_external(self, python_exe, *args: Any) -> Any:
        args2 = [str(arg) for arg in args]
        cmd = [str(python_exe), "-E", "-m", "spy"] + args2
        print(f"run_external: {' '.join(cmd)}")

        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self.tmpdir),
        )
        stdout, stderr = process.communicate()
        exit_code = process.returncode

        print(f"exit_code: {exit_code}")
        print(stdout)
        print(stderr)
        if exit_code != 0:
            raise Exception("run_external failed")
        return exit_code, decolorize(stdout)

    def test_py_file_error(self):
        # Create a .py file instead of .spy
        py_file = self.tmpdir.join("test.py")
        py_file.write("print('This is a Python file')")

        # Test that passing a .py file produces an error
        res = self.runner.invoke(app, [str(py_file)])
        assert res.exit_code == 1
        assert "Error:" in res.output and ".py file, not a .spy file" in res.output

    def test_pyparse(self):
        _, stdout = self.run("pyparse", self.main_spy)
        assert stdout.startswith("py:Module(")

    def test_parse(self):
        _, stdout = self.run("parse", self.main_spy)
        assert stdout.startswith("Module(")

    def test_astcompile(self):
        src = """
        def main() -> None:
            for i in range(3):
                print(i)
        """
        f = self.write("test.spy", src)
        _, stdout = self.run("astcompile", f)
        expected = """
        def main() -> None:
            for i$0 in range(3):
                print(i$0)
        """
        assert stdout.strip() == textwrap.dedent(expected).strip()

        _, stdout = self.run("astcompile", "--pretty=no-for", f)
        expected = """
        def main() -> None:
            _$iter$0 = range(3).__fastiter__()
            while _$iter$0.__continue_iteration__():
                i$0 = _$iter$0.__item__()
                _$iter$0 = _$iter$0.__next__()
                print(i$0)
        """
        assert stdout.strip() == textwrap.dedent(expected).strip()

    def test_astcompile_ast(self):
        _, stdout = self.run("astcompile", "--format", "ast", self.main_spy)
        assert stdout.startswith("Module(")
        assert "stage='astcompiled'" in stdout

    def test_astcompile_html(self):
        _, stdout = self.run("astcompile", "--format", "html", self.main_spy)
        out = self.tmpdir.join("build", "main_astcompile.html")
        assert out.exists()
        assert f"Written {out}" in stdout

    def test_execute(self):
        argsets = [["execute"], []]  # No subcommand is equivalent to execute command
        for argset in argsets:
            _, stdout = self.run(*argset, self.main_spy)
            assert stdout == "hello world\n"

    def test_execute_argv(self):
        src = """
        def main(argv: list[str]) -> None:
            for s in argv:
                print(s, "+") # Separate argv so we're sure we're not just seeing the input on the command line
        """
        test = self.write("test.spy", src)

        _, stdout = self.run("execute", test, "1", "--timeit", "2")
        # --timeit appears in argc and not as flag
        assert "1 +\n--timeit +\n2" in stdout
        assert "seconds" not in stdout

        # Default command is execute - make sure the default action also doesn't affect argv
        _, stdout = self.run(test, "1", "--timeit", "2")
        # --timeit appears in argc and not as flag
        assert "1 +\n--timeit +\n2" in stdout
        assert "seconds" not in stdout

    def test_timeit(self):
        _, stdout = self.run("--timeit", self.main_spy)
        assert "main()" in stdout

    def test_redshift_and_run(self):
        _, stdout = self.run("redshift", "-x", self.main_spy)
        assert stdout == "hello world\n"

    def test_redshift_dump_ast(self):
        _, stdout = self.run("redshift", "--format", "ast", self.main_spy)
        assert stdout.startswith("`main::main` = FuncDef(")

    def test_redshift_pretty(self):
        # default is -Pall
        _, stdout_default = self.run("redshift", self.main_spy)
        _, stdout = self.run("redshift", "-Pall", self.main_spy)
        assert "print(msg$0)" in stdout
        assert stdout_default == stdout

        # turn off metafunc
        _, stdout = self.run("redshift", "--pretty=no-metafunc", self.main_spy)
        assert "`_print::println[str]`(msg$0)" in stdout

        # -P0 is fully raw
        _, stdout = self.run("redshift", "-P0", self.main_spy)
        assert "`_print::println[str]::p`(LocalDirect(msg$0))" in stdout

    def test_redshift_spy_output(self):
        _, stdout = self.run("redshift", self.main_spy)
        assert stdout.startswith("def main() -> None:")

    def test_redshift_linearize(self):
        src = """
        def foo(a: i32) -> i32:
            return __block__('''
                x: i32 = a
                x
            ''')
        """
        f = self.write("test_lin.spy", src)
        _, stdout = self.run("redshift", "--linearize", f)
        expected = textwrap.dedent("""
        def foo(a: i32) -> i32:
            x$0: i32 = a$0
            return x$0
        """)
        assert stdout.strip() == expected.strip()

    def test_colorize_ast(self):
        _, stdout = self.run("colorize", "--format", "ast", self.main_spy)
        assert stdout.startswith("Module(")

    def test_colorize_json(self):
        _, stdout = self.run("colorize", "--format", "json", self.main_spy)
        content = json.loads(stdout)
        keys = "line", "col", "length", "type"
        assert all(key in obj for key in keys for obj in content)

    def test_colorize_source(self):
        # source formatting is the default - run all the examples below
        # with both 'colorize --format spy' and bare 'colorize'
        src = """
        def factorial(n: i32) -> i32:
            res = 1
            for i in range(n):
                res *= (i+1)
            return res

        def main() -> None:
            print(factorial(5))
        """
        test1_spy = self.write("test1.spy", src)
        _, stdout = self.run("colorize", test1_spy, decolorize_stdout=False)
        color_map = {"bg_red": "R", "bg_blue": "B", "black": None}
        # [/] means RESET
        expected = textwrap.dedent("""
        def factorial(n: i32) -> i32:
            [R]res = [/][B]1[/]
            for i in [B]range[/][R](n)[/]:
                [R]res *= (i+[/][B]1[/][R])[/]
            return [R]res[/]

        def main() -> None:
            [B]print[/][R]([/][B]factorial[/][R]([/][B]5[/][R]))[/]
        """)  # noqa
        assert ansi_to_readable(stdout.strip(), color_map) == expected.strip()

        src = """
        @blue
        def get_Type():
            return int

        def main() -> None:
            T = get_Type()    # T is blue
            print(T)
        """
        test2_spy = self.write("test2.spy", src)
        _, stdout = self.run("colorize", test2_spy, decolorize_stdout=False)
        expected = textwrap.dedent("""
        @blue
        def get_Type():
            return int

        def main() -> None:
            [B]T = get_Type()[/]    # T is blue
            [B]print[/][R]([/][B]T[/][R])[/]
        """)  # noqa
        assert ansi_to_readable(stdout.strip(), color_map) == expected.strip()

    def test_cwrite(self):
        self.run("build", "--no-compile", "--build-dir", self.tmpdir, self.main_spy)
        main_c = self.tmpdir.join("src", "main.c")
        assert main_c.exists()
        csrc = main_c.read()
        assert csrc.startswith('#include "main.h"')

    @pytest.mark.parametrize(
        "target",
        [
            pytest.param("native"),
            pytest.param(
                "native-static",
                marks=pytest.mark.skipif(
                    sys.platform == "darwin",
                    reason="not supported on macOS",
                ),
            ),
            pytest.param("wasi"),
            pytest.param("emscripten", marks=pytest.mark.emscripten),
        ],
    )
    def test_build(self, target):
        build_args = ["build", "--build-dir", self.tmpdir]
        if target == "native-static":
            build_args += ["--target", "native", "--static"]
        else:
            build_args += ["--target", target]
        build_args.append(self.main_spy)
        res, stdout = self.run(*build_args)
        if target in ("native", "native-static"):
            main_exe = self.tmpdir.join("main")
            assert main_exe.exists()
            cmd = str(main_exe)
        elif target == "wasi":
            main_wasm = self.tmpdir.join("main.wasm")
            assert main_wasm.exists()
            cmd = f"python -m spy.tool.wasmtime {main_wasm}"
        else:
            main_js = self.tmpdir.join("main.mjs")
            main_wasm = self.tmpdir.join("main.wasm")
            assert main_js.exists()
            assert main_wasm.exists()
            cmd = f"node {main_js}"

        # NOTE: getstatusoutput automatically strips the trailing \n
        status, out = getstatusoutput(cmd)
        if status != 0:
            print(out)
            assert False, f"command failed: {cmd}"
        assert out == "hello world"

    @pytest.fixture
    def spy_cache(self, monkeypatch):
        """
        The libspy variants built by a test go to a private cache, not to the
        one of the user.
        """
        cache = self.tmpdir.join("spy-cache")
        monkeypatch.setenv("SPY_CACHE_DIR", str(cache))
        return cache

    def build_cpu(self, *args: str) -> Any:
        # not self.run: we also want to check the failures
        cmdline = ["build", "--build-dir", str(self.tmpdir), "--gc", "none", *args]
        return self.runner.invoke(app, [*cmdline, str(self.main_spy)])

    def test_build_cpu_requires_native_target(self):
        res = self.build_cpu("--target", "wasi", "--cpu", "native")
        assert res.exit_code == 2  # click.UsageError
        assert "--cpu can only be used with --target native" in flat(res.output)

    def test_build_cpu_unknown_to_the_compiler(self):
        # we fail before generating anything
        res = self.build_cpu("--cpu", "not-a-real-cpu")
        assert res.exit_code == 2
        assert "'not-a-real-cpu' is not a valid --cpu value" in flat(res.output)
        assert not self.tmpdir.join("build.ninja").check()

    @pytest.mark.skipif(IS_DARWIN, reason="native CPU names vary with Apple clang")
    def test_build_cpu(self, spy_cache, capfd):
        res = self.build_cpu("--cpu", "native", "-x", "--release")
        assert res.exit_code == 0, res.exception
        out, err = capfd.readouterr()
        assert "hello world" in out
        # the executable links to the libspy built for this CPU
        [libdir] = spy_cache.join("libspy", "native").listdir()
        assert libdir.basename.startswith("release-cpu-native-")
        ninja = self.tmpdir.join("build.ninja").read()
        assert "-march=native" in ninja
        assert f"-L {libdir}" in ninja

    @pytest.mark.skipif(IS_DARWIN, reason="--static is not supported on macOS")
    def test_build_cpu_static(self, spy_cache, capfd):
        res = self.build_cpu("--static", "--cpu", "native", "-x")
        assert res.exit_code == 0, res.exception
        out, err = capfd.readouterr()
        assert "hello world" in out
        assert spy_cache.join("libspy", "native-static").check(dir=True)

    def test_cache_clear(self, spy_cache):
        spy_cache.join("libspy", "native", "release-cpu-native-" + "0" * 16).ensure(
            "libspy.a"
        )
        spy_cache.join("libspy", "native", "debug-cpu-native-" + "1" * 16).ensure(
            "libspy.a"
        )
        _, stdout = self.run("cache", "clear")
        assert "2" in stdout
        assert not spy_cache.join("libspy").check()
        _, stdout = self.run("cache", "clear")
        assert "Nothing to remove" in stdout

    def test_build_and_execute(self, capfd):
        res, stdout = self.run(
            "build",
            "-x",
            "--target", "native",
            "--build-dir", self.tmpdir,
            self.main_spy,
        )  # fmt: skip
        # hack hack hack since the stdout of the subprocess isn't captured
        # by the test runner, check the output from timeit instead
        out, err = capfd.readouterr()
        assert "hello world" in out

    def test_build_execute_argv(self, capfd):
        src = """
        def main(argv: list[str]) -> None:
            for s in argv:
                print(s, "+") # Separate argv so we're sure we're not just seeing the input on the command line
        """
        f = self.write("test.spy", src)
        res, stdout = self.run(
            "build",
            "-x",
            "--target", "native",
            "--build-dir", self.tmpdir,
            f,
            "1",
            "2",
            "--timeit"
        )  # fmt: skip
        # hack hack hack since the stdout of the subprocess isn't captured
        # by the test runner, check the output from timeit instead
        out, err = capfd.readouterr()
        # --timeit should be passed to the program as argv, not a flag for SPy
        assert "1 +\n2 +\n--timeit" in out
        assert "seconds" not in out

    def test_build_execute_exitcode(self):
        src = """
        def main() -> i32:
            return 42
        """
        f = self.write("test.spy", src)
        res = self.runner.invoke(
            app,
            [
                "build", "-x",
                "--target", "native",
                "--build-dir", str(self.tmpdir),
                str(f),
            ],
        )  # fmt: skip
        assert res.exit_code == 42

    @pytest.mark.skipif(PYODIDE_EXE is None, reason="./pyodide/venv not found")
    @pytest.mark.pyodide
    def test_execute_pyodide(self):
        # pyodide under node cannot access /tmp/, so we cannot try to execute
        # files which we wrote to self.tmpdir. Instead, let's try to execute
        # examples/hello.spy
        hello_spy = spy.ROOT.dirpath().join("examples", "hello.spy")
        assert hello_spy.exists()
        res, stdout = self.run_external(PYODIDE_EXE, hello_spy)
        assert stdout == "Hello world!\n"

    def test_cleanup_without_directory(self, monkeypatch):
        # Create fake .spyc files in __pycache__
        pycache = self.tmpdir.join("__pycache__")
        pycache.mkdir()
        spyc1 = pycache.join("mod1.spyc")
        spyc2 = pycache.join("mod2.spyc")
        spyc1.write("")
        spyc2.write("")

        # Run cleanup from tmpdir (without filename, uses cwd)
        monkeypatch.chdir(self.tmpdir)
        res, stdout = self.run("cleanup")
        assert not spyc1.exists()
        assert not spyc2.exists()
        assert "2 file(s) removed" in stdout

    def test_cleanup_with_directory(self):
        # Create fake .spyc files in __pycache__
        pycache = self.tmpdir.join("__pycache__")
        pycache.mkdir()
        spyc1 = pycache.join("main.spyc")
        spyc1.write("")

        # NOTE: this might remove stdlib .spyc files, we don't know the precise number
        res, stdout = self.run("cleanup", pycache)
        assert not spyc1.exists()
        assert "1 file(s) removed" in stdout

    def test_cleanup_no_files(self):
        # Run cleanup when no .spyc files exist
        res, stdout = self.run("cleanup", self.tmpdir)

        # When run with no folder, cleanup tidies up the standardlib folder as well, which may have spyc files in it
        assert "No .spyc files found" in stdout or (
            "Removed" in stdout and ".spyc file(s)" in stdout
        )

    def test_scopes(self):
        _, stdout = self.run("scopes", self.main_spy)
        assert "frameinfo main::main (function):" in stdout

    def test_imports(self):
        _, stdout = self.run("imports", self.main_spy)
        assert stdout.startswith("Import tree:")

    def test_fmt_file(self):
        src = """
        def main( ) -> None:
            print("hello world")
        """
        src = textwrap.dedent(src)
        file = self.write("ugly.spy", src)

        self.run("format", file)

        expected = """\
        def main() -> None:
            print("hello world")
        """
        expected = textwrap.dedent(expected)
        assert file.read() == expected

    def test_interp_exit_code(self):
        src = """
        def main() -> i32:
            return 99
        """
        f = self.write("test.spy", src)
        res = self.runner.invoke(app, [str(f)])
        assert res.exit_code == 99

    def test_compile_exit_code(self):
        src = """
        def main() -> i32:
            return 99
        """
        f = self.write("test.spy", src)
        self.run("build", f)
        test_exe = self.tmpdir.join("build", "test")
        status, out = getstatusoutput([str(test_exe)])
        assert status == 99

    def test_interp_argv(self):
        src = """
        def main(argv: list[str]) -> None:
            for a in argv:
                print(a)
        """
        f = self.write("test.spy", src)
        res = self.runner.invoke(app, [str(f), "aaa", "bbb", "ccc"])
        assert res.exit_code == 0
        output = decolorize(res.output)
        assert output.split() == [str(f), "aaa", "bbb", "ccc"]

    def test_compile_argv(self):
        src = """
        def main(argv: list[str]) -> None:
            for a in argv:
                print(a)
        """
        f = self.write("test.spy", src)
        self.run("build", f)
        test_exe = self.tmpdir.join("build", "test")
        status, out = getstatusoutput(f"{test_exe} aaa bbb ccc")
        assert out.split() == [str(test_exe), "aaa", "bbb", "ccc"]

    def test_compile_argv_unused(self):
        src = """
        def main(argv: list[str]) -> i32:
            return 0
        """
        f = self.write("test.spy", src)
        self.run("build", f)
        test_exe = self.tmpdir.join("build", "test")
        status, out = getstatusoutput(f"{test_exe} aaa bbb ccc")
        assert status == 0

    def test_redshift_argv(self):
        src = """
        def main(argv: list[str]) -> None:
            for a in argv:
                print(a)
        """
        f = self.write("test.spy", src)
        res = self.runner.invoke(
            app, ["redshift", "-x", str(f), "aaa", "bbb", "ccc", "--timeit"]
        )
        assert res.exit_code == 0
        output = decolorize(res.output)
        assert output.split() == [str(f), "aaa", "bbb", "ccc", "--timeit"]

    def test_no_vm_options_for_commands_without_vm(self):
        # `format` doesn't use the VM: it must not show the VM options
        res = self.runner.invoke(app, ["format", "--help"])
        assert res.exit_code == 0
        output = decolorize(res.output)
        assert "--pdb" not in output
        assert "--spdb" not in output

    def test_vm_options_for_commands_with_vm(self):
        res = self.runner.invoke(app, ["execute", "--help"])
        assert res.exit_code == 0
        output = decolorize(res.output)
        assert "--pdb" in output
        assert "--spdb" in output

    def test_self_completion_show(self):
        res = self.runner.invoke(app, ["self", "completion", "show", "--shell", "bash"])
        assert res.exit_code == 0, res.output
        assert "complete -o default -F" in res.output
        # "show" is the default action
        res = self.runner.invoke(app, ["self", "completion", "--shell", "zsh"])
        assert res.exit_code == 0, res.output
        assert "#compdef" in res.output

    def test_self_completion_install(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        res = self.runner.invoke(
            app, ["self", "completion", "install", "--shell", "bash"]
        )
        assert res.exit_code == 0, res.output
        assert "completion installed" in res.output
        scripts = list((tmp_path / ".bash_completions").glob("*.sh"))
        assert len(scripts) == 1
        assert "complete -o default -F" in scripts[0].read_text()
        assert f"source '{scripts[0]}'" in (tmp_path / ".bashrc").read_text()

    def run_completion(self, words: str, cword: int) -> Any:
        # under CliRunner the prog name is "root", so the completion env var
        # is _ROOT_COMPLETE
        env = {
            "_ROOT_COMPLETE": "complete_bash",
            "COMP_WORDS": words,
            "COMP_CWORD": str(cword),
        }
        res = self.runner.invoke(app, [], env=env)
        assert res.exit_code == 0, res.output
        return res.output.splitlines()

    def test_shell_completion_protocol(self):
        assert self.run_completion("spy bu", 1) == ["build"]  # codespell:ignore bu

    def test_shell_completion_aliases(self):
        # each alias of 'redshift | rs' is offered separately
        assert self.run_completion("spy r", 1) == ["redshift", "rs"]

    def test_shell_completion_subcommand_group(self):
        assert self.run_completion("spy self ", 2) == ["completion"]
