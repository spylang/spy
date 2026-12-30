import shutil
import sys

import py.path
import pytest

import spy.libspy
from spy.libspy import builder as libspy_builder
from spy.libspy.builder import cache_key, ensure_libspy


@pytest.fixture
def libspy_copy(monkeypatch, tmpdir):
    """
    Work on a copy of the libspy sources, so that tests can edit them, and
    with a private cache: we never touch the real one.
    """
    src = spy.libspy.BUILD.dirpath()
    dst = py.path.local(tmpdir).join("libspy")
    for subdir in ("src", "include", "vendored"):
        shutil.copytree(src.join(subdir), dst.join(subdir))
    monkeypatch.setattr(spy.libspy, "BUILD", dst.join("build"))
    monkeypatch.setenv("SPY_CACHE_DIR", str(py.path.local(tmpdir).join("spy-cache")))
    return dst


@pytest.fixture
def fake_ninja(monkeypatch, libspy_copy):
    """
    Replace the run of ninja: record the build dirs and, like the real one,
    leave a libspy.a in them.
    """
    builddirs: list[py.path.local] = []

    def fake_run_ninja(builddir: py.path.local) -> None:
        builddirs.append(builddir)
        builddir.ensure("libspy.a")

    monkeypatch.setattr(libspy_builder, "_run_ninja", fake_run_ninja)
    return builddirs


class TestLibspyBuilder:
    def basenames(self, target: str = "native") -> set[str]:
        return {d.basename for d in libspy_builder.cache_dir().join(target).listdir()}

    def test_build_and_cache(self, fake_ninja):
        libdir = ensure_libspy("native", "release", "exe", "x86-64-v3")
        key = cache_key("native", "release", "exe", "x86-64-v3")
        assert libdir.basename == f"release-cpu-x86-64-v3-{key}"
        assert libdir.join("libspy.a").check(file=True)
        # the second time it comes from the cache
        assert ensure_libspy("native", "release", "exe", "x86-64-v3") == libdir
        assert len(fake_ninja) == 1

    def test_rebuild_if_the_sources_change(self, fake_ninja, libspy_copy):
        libdir1 = ensure_libspy("native", "release", "exe", "native")
        with libspy_copy.join("src", "str.c").open("a") as f:
            f.write("\n/* changed */\n")
        libdir2 = ensure_libspy("native", "release", "exe", "native")
        assert libdir1 != libdir2
        assert len(fake_ninja) == 2

    def test_key_depends_on_the_resolved_cpu(self, fake_ninja, monkeypatch):
        # 'native' is not the same CPU on every machine: if the compiler says
        # that it means something else (e.g. the cache directory comes from
        # another machine), we must not reuse the build
        monkeypatch.setattr(libspy_builder, "resolve_cpu", lambda t, c: "machine A")
        libdir_a = ensure_libspy("native", "release", "exe", "native")
        monkeypatch.setattr(libspy_builder, "resolve_cpu", lambda t, c: "machine B")
        libdir_b = ensure_libspy("native", "release", "exe", "native")
        assert libdir_a != libdir_b
        assert len(fake_ninja) == 2

    def test_concurrent_build_finished_first(self, fake_ninja, monkeypatch):
        # another process renames its own build to the final dir while ours is
        # running: we must use the result of the other one, not fail
        fake_run_ninja = libspy_builder._run_ninja
        others = []

        def racing(builddir):
            fake_run_ninja(builddir)
            key = cache_key("native", "release", "exe", "native")
            other = libspy_builder.cache_dir().join(
                "native", f"release-cpu-native-{key}"
            )
            other.ensure("libspy.a")
            other.join("from-other-process").write("")
            others.append(other)

        monkeypatch.setattr(libspy_builder, "_run_ninja", racing)
        libdir = ensure_libspy("native", "release", "exe", "native")
        assert libdir == others[0]
        assert libdir.join("from-other-process").check()
        # and no temporary directory is left behind
        assert self.basenames() == {libdir.basename}

    def test_cache_root(self, monkeypatch, tmpdir):
        monkeypatch.delenv("SPY_CACHE_DIR", raising=False)
        monkeypatch.setenv("XDG_CACHE_HOME", str(tmpdir))
        monkeypatch.setattr(sys, "platform", "linux")
        assert libspy_builder.cache_root() == py.path.local(tmpdir).join("spy")
        assert libspy_builder.cache_dir().basename == "libspy"
