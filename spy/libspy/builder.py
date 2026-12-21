"""
Build libspy variants on demand, in a cache directory.

For now this is used only for the variants which depend on the CPU (native
with --cpu). Everything else is still built by `make -C spy/libspy`.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Optional

import py.path

import spy.libspy
from spy.build.build_info import BuildType, OutputKind
from spy.build.flags import get_ar, get_build_dirname, get_cc, get_cflags, resolve_cpu
from spy.build.ninja import fmt_flags
from spy.platform import user_cache_dir

# same as SRCS in libspy/Makefile (without src/jsffi/jsffi.c, which is for
# emscripten only)
SRCS = [
    "src/str.c",
    "src/bytes.c",
    "src/builtins.c",
    "src/debug.c",
    "src/unsafe.c",
    "src/operator.c",
    "src/posix.c",
    "vendored/ryu/ryu/f2s.c",
    "vendored/ryu/ryu/d2s.c",
]

# see RYU_CFLAGS in libspy/Makefile
RYU_CFLAGS = ["-DRYU_FLOAT_FULL_TABLE", "-DRYU_ONLY_64_BIT_OPS"]


def get_ninja() -> list[str]:
    # `ninja` is not necessarily on PATH (e.g. `uv tool install`)
    return [sys.executable, "-m", "ninja"]


def variant_name(target: str, build_type: BuildType, kind: OutputKind, cpu: str) -> str:
    """
    Readable prefix of the name of a build. It is NOT enough to identify it: see
    cache_key.
    """
    return f"{target}/{get_build_dirname(build_type, kind)}-cpu-{cpu}"


def get_cflags_for_variant(
    target: str, build_type: BuildType, kind: OutputKind, cpu: Optional[str]
) -> list[str]:
    libspy_dir = spy.libspy.BUILD.dirpath()
    ryu = ["-I", str(libspy_dir.join("vendored", "ryu"))] + RYU_CFLAGS
    return get_cflags(target, build_type, kind, False, cpu) + ryu


def cache_key(target: str, build_type: BuildType, kind: OutputKind, cpu: str) -> str:
    """
    Name of a build, computed from everything which influences it: if one of
    the inputs changes, the key changes, so that a stale libspy.a can never be
    reused by mistake.

    The inputs are the libspy sources and headers, the target, the build type
    and kind, the flags, and what the compiler generates for `cpu` (which
    includes the version of the compiler, see resolve_cpu). The raw value of
    `cpu` is deliberately not an input: 'native' is not the same CPU on all
    the machines, so a cache shared between machines must not use it.
    """
    libspy_dir = spy.libspy.BUILD.dirpath()
    h = hashlib.sha256()
    for subdir in ("src", "include", "vendored"):
        for p in sorted(libspy_dir.join(subdir).visit(rec=True)):
            if p.check(file=True) and p.ext in (".c", ".h"):
                h.update(p.relto(libspy_dir).encode())
                h.update(p.read_binary())
    h.update(f"{target} {build_type} {kind}".encode())
    h.update(" ".join(get_cflags_for_variant(target, build_type, kind, None)).encode())
    h.update(resolve_cpu(target, cpu).encode())
    return h.hexdigest()[:16]


def _gen_build_ninja(target: str, cflags: list[str]) -> str:
    libspy_dir = spy.libspy.BUILD.dirpath()
    lines = [
        f"cc = {get_cc(target)}",
        f"ar = {get_ar(target)}",
        f"cflags = {fmt_flags(cflags)}",
        "",
        "rule cc",
        "  command = $cc $cflags -MMD -MF $out.d -c $in -o $out",
        "  description = CC $out",
        "  depfile = $out.d",
        "  deps = gcc",
        "",
        "rule ar",
        "  command = $ar rcs $out $in",
        "  description = AR $out",
        "",
    ]
    objs = []
    for src in SRCS:
        obj = "obj/" + src[:-2] + ".o"
        objs.append(obj)
        lines.append(f"build {obj}: cc {libspy_dir.join(src)}")
    lines.append(f"build libspy.a: ar {fmt_flags(objs)}")
    lines.append("default libspy.a")
    return "\n".join(lines) + "\n"


def cache_root() -> py.path.local:
    """
    The user cache directory of SPy: $SPY_CACHE_DIR if it is set, else the
    standard one of the platform (~/.cache/spy on Linux, honoring
    $XDG_CACHE_HOME).
    """
    env = os.environ.get("SPY_CACHE_DIR")
    if env:
        return py.path.local(env)
    return py.path.local(user_cache_dir("spy"))


def cache_dir() -> py.path.local:
    """
    Where the variants built by ensure_libspy() are stored, as
    <cache_dir>/<target>/<name>-<key>. The libspy built by `make` is not here.
    """
    return cache_root().join("libspy")


def clear_cache() -> int:
    """
    Delete all the variants built by ensure_libspy(). Return how many there
    were.
    """
    root = cache_dir()
    if not root.check(dir=True):
        return 0
    n = sum(
        len(target.listdir()) for target in root.listdir() if target.check(dir=True)
    )
    shutil.rmtree(root)
    return n


def _run_ninja(builddir: py.path.local) -> None:
    subprocess.run([*get_ninja(), "-C", str(builddir)], check=True)


def ensure_libspy(
    target: str, build_type: BuildType, kind: OutputKind, cpu: str
) -> py.path.local:
    """
    Return the directory containing libspy.a for this variant, building it
    first if it is not in the cache.
    """
    key = cache_key(target, build_type, kind, cpu)
    variant = variant_name(target, build_type, kind, cpu)
    final = cache_dir().join(f"{variant}-{key}")
    if final.join("libspy.a").check(file=True):
        return final

    # Build in a temporary directory, then rename it: a rename is atomic, so
    # nobody ever sees a half-built library, and several processes (e.g.
    # pytest-xdist workers) can start together without corrupting the cache.
    final.dirpath().ensure(dir=True)
    tmp = py.path.local(tempfile.mkdtemp(dir=str(final.dirpath())))
    try:
        cflags = get_cflags_for_variant(target, build_type, kind, cpu)
        tmp.join("build.ninja").write(_gen_build_ninja(target, cflags))
        _run_ninja(tmp)
        try:
            tmp.rename(final)
        except OSError:
            pass  # another process finished first
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return final
