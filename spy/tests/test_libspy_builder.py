import sys

import pytest

from spy.build import flags
from spy.libspy import builder

if sys.platform == "emscripten":
    pytest.skip("libspy is built from the host", allow_module_level=True)


class TestLibSpyBuilder:
    @pytest.fixture(autouse=True)
    def build_root(self, tmpdir, monkeypatch):
        # don't touch the real builds, which are used by the other tests
        self.build_root = tmpdir.join("build")
        monkeypatch.setattr(flags, "_BUILD", self.build_root)
        monkeypatch.setattr(builder, "BUILD", self.build_root)

    def test_build_wasi_testlib(self):
        builder.main(["--target=wasi", "--build-type=debug", "--output-kind=testlib"])
        builddir = self.build_root.join("wasi", "debug-testlib")
        assert builddir.join("libspy.a").check()
        assert builddir.join("libspy.wasm").check()

    def test_build_for_wheel(self, tmpdir):
        dest = tmpdir.join("wheel")
        builder.build_for_wheel(dest)
        builddir = dest.join("wasi", "debug-testlib")
        names = sorted(p.basename for p in builddir.listdir() if p.check(file=True))
        assert names == ["libspy.a", "libspy.wasm"]
        assert not self.build_root.check()

    def test_build_ninja_does_not_depend_on_the_interpreter(self, monkeypatch):
        # else everything would be recompiled at each `uv sync`
        monkeypatch.setattr(sys, "executable", "/some/tmp/venv/bin/python")
        s = builder.gen_build_ninja("wasi", "debug", "testlib", "BUILD")
        assert "cc = python -m ziglang cc" in s
        assert "/some/tmp/venv" not in s

    def test_emscripten_build_ninja(self):
        s = builder.gen_build_ninja("emscripten", "release", "exe", "BUILD")
        lines = s.splitlines()
        i = lines.index("build $builddir/src/jsffi/jsffi.o: cc src/jsffi/jsffi.c")
        assert "-flto" in s
        assert "-flto" not in lines[i + 1]
        assert "default $builddir/libspy.mjs" in lines
        assert "libspy.a | src/emscripten_pre.js" in s

    def test_skip_unavailable_target(self, monkeypatch, capsys):
        monkeypatch.setattr("shutil.which", lambda name: None)
        builder.main(["--target=emscripten", "--build-type=release"])
        assert "Skipping libspy emscripten release exe" in capsys.readouterr().out
        assert not self.build_root.check()

    def test_no_such_variant(self):
        with pytest.raises(SystemExit):
            builder.main(["--target=native", "--output-kind=testlib"])

    def test_clean(self):
        self.build_root.ensure("native", "debug", "libspy.a")
        builder.main(["--clean"])
        assert not self.build_root.check()
