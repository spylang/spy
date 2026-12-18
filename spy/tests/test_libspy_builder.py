import os
import shutil
import sys

import py.path
import pytest

import spy.libspy
from spy.libspy import builder as libspy_builder
from spy.libspy.builder import cache_key, ensure_libspy, prune_cache

KEYS = [f"{i:016x}" for i in range(1, 8)]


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


def make_build(target: str, variant: str, key: str, age: int) -> py.path.local:
    """
    Create a fake build, last used `age` seconds ago.
    """
    d = libspy_builder.cache_dir().join(target, f"{variant}-{key}")
    d.join("libspy.a").ensure()
    t = 1_700_000_000 - age
    os.utime(d, (t, t))
    return d


class TestLibspyBuilder:
    def basenames(self, target: str = "native") -> set[str]:
        return {d.basename for d in libspy_builder.cache_dir().join(target).listdir()}

    def test_build_and_cache(self, fake_ninja):
        libdir = ensure_libspy("native", "release", "exe", "x86-64-v3")
        key = cache_key("native", "release", "exe", "x86-64-v3")
        assert libdir.basename == f"release-march-x86-64-v3-{key}"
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

    def test_concurrent_build_finished_first(self, fake_ninja, monkeypatch):
        # another process renames its own build to the final dir while ours is
        # running: we must use the result of the other one, not fail
        fake_run_ninja = libspy_builder._run_ninja
        others = []

        def racing(builddir):
            fake_run_ninja(builddir)
            key = cache_key("native", "release", "exe", "native")
            other = libspy_builder.cache_dir().join(
                "native", f"release-march-native-{key}"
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

    def test_prune_nothing(self, libspy_copy):
        assert prune_cache() == 0

    def test_prune_keeps_the_most_recently_used(self, libspy_copy):
        # the creation order does not matter, only the date of last use
        for key, age in zip(KEYS[:5], [30, 10, 50, 20, 40]):
            make_build("native", "release-march-native", key, age)
        assert prune_cache(keep=2) == 3
        assert self.basenames() == {
            f"release-march-native-{KEYS[1]}",  # age 10
            f"release-march-native-{KEYS[3]}",  # age 20
        }

    def test_prune_each_variant_separately(self, libspy_copy):
        for variant in ["release-march-native", "release-march-x86-64-v3"]:
            for i, key in enumerate(KEYS[:3]):
                make_build("native", variant, key, age=i)
        make_build("native-static", "release-march-native", KEYS[0], age=0)
        make_build("native-static", "release-march-native", KEYS[1], age=1)
        assert prune_cache(keep=1) == 5
        assert self.basenames() == {
            f"release-march-native-{KEYS[0]}",
            f"release-march-x86-64-v3-{KEYS[0]}",
        }
        # the same variant on another target is a different variant
        assert self.basenames("native-static") == {f"release-march-native-{KEYS[0]}"}

    def test_prune_ignores_what_is_not_a_build(self, libspy_copy):
        # a build in progress (see ensure_libspy), and unrelated files
        root = libspy_builder.cache_dir()
        tmp = root.join("native", "tmpab12cd34").ensure(dir=True)
        other = root.join("native", "release-march-native-notakey").ensure(dir=True)
        readme = root.join("native", "README").ensure()
        for d in (tmp, other, readme):
            os.utime(d, (1, 1))
        for i, key in enumerate(KEYS[:3]):
            make_build("native", "release-march-native", key, age=i)
        assert prune_cache(keep=1) == 2
        assert tmp.check() and other.check() and readme.check()

    def test_use_refreshes_the_date(self, fake_ninja):
        # a build which is used often is not pruned because it is old
        libdir = ensure_libspy("native", "release", "exe", "native")
        os.utime(libdir, (1, 1))
        assert ensure_libspy("native", "release", "exe", "native") == libdir
        assert libdir.mtime() > 1_000_000
        assert len(fake_ninja) == 1

    def test_a_new_build_prunes_the_old_ones(self, fake_ninja):
        for i, key in enumerate(KEYS[:4]):
            make_build("native", "release-march-native", key, age=100 + i)
        libdir = ensure_libspy("native", "release", "exe", "native")
        # the new one, and the two most recently used of the old ones
        assert self.basenames() == {
            libdir.basename,
            f"release-march-native-{KEYS[0]}",
            f"release-march-native-{KEYS[1]}",
        }
