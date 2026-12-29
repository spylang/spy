"""
Build libspy with ninja, in spy/libspy/build/<target>/<build-type>[-testlib].

Usage:
    python -m spy.libspy.builder                # build all the variants
    python -m spy.libspy.builder --target=wasi --build-type=debug
    python -m spy.libspy.builder --clean        # delete all the builds

The compilers and most of the flags come from spy.build.flags. Supported
targets and compilers:

    TARGET         TRIPLET                     COMPILER
    native         x86_64-pc-linux-gnu (*)     cc
    native-static  native-native-musl          zig cc
    wasi           wasm32-wasi-musl            zig cc
    emscripten     wasm32-unknown-emscripten   emcc

(*) the actual triplet for "native" depends on your system, of course
"""

import argparse
import shlex
import shutil
import subprocess
import sys
from typing import Optional, get_args

import py.path

import spy
from spy.build.build_info import BuildType, OutputKind
from spy.build.flags import get_ar, get_cc, get_cflags, get_libdir
from spy.build.ninja import fmt_flags

LIBSPY = spy.ROOT.join("libspy")
BUILD = LIBSPY.join("build")

# relative to LIBSPY: the compiler sees these names, and they end up in
# __FILE__, which is used by the panic messages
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
JSFFI_SRC = "src/jsffi/jsffi.c"  # emscripten only
PRE_JS = "src/emscripten_pre.js"  # emscripten only

# RYU_FLOAT_FULL_TABLE makes f2s use its dedicated binary32 powers-of-five
# tables instead of depending on the larger d2s tables.
#
# RYU_ONLY_64_BIT_OPS disables d2s's __uint128_t path. Zig lowers those
# operations to compiler runtime helpers whose signatures conflict under the
# WASM multivalue ABI, so use Ryu's portable 64-bit implementation instead.
RYU_CFLAGS = ["-DRYU_FLOAT_FULL_TABLE", "-DRYU_ONLY_64_BIT_OPS"]

# all the variants which are built by default, as (target, build_type, kind)
VARIANTS: list[tuple[str, BuildType, OutputKind]] = [
    ("native", "release", "exe"),
    ("native", "debug", "exe"),
    ("native-static", "release", "exe"),
    ("native-static", "debug", "exe"),
    ("wasi", "release", "exe"),
    ("wasi", "debug", "exe"),
    ("wasi", "debug", "testlib"),
    ("emscripten", "release", "exe"),
    ("emscripten", "debug", "exe"),
    ("emscripten", "debug", "testlib"),
]


def _tool(command: str) -> str:
    """
    Make sure that "python -m ziglang ..." uses the current interpreter, even
    if the venv is not activated.
    """
    if command.startswith("python "):
        return shlex.quote(sys.executable) + command.removeprefix("python")
    return command


def gen_build_ninja(
    target: str, build_type: BuildType, kind: OutputKind, builddir: str
) -> str:
    """
    Return the content of the build.ninja of a variant. All the paths are
    relative to LIBSPY, from which ninja must be run.
    """
    cflags = get_cflags(target, build_type, kind)
    cflags += ["-I", str(LIBSPY.join("vendored", "ryu"))] + RYU_CFLAGS
    lines = [
        f"builddir = {builddir}",  # where ninja puts .ninja_log and .ninja_deps
        f"cc = {_tool(get_cc(target))}",
        f"ar = {_tool(get_ar(target))}",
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

    srcs = SRCS + [JSFFI_SRC] if target == "emscripten" else SRCS
    objs = []
    for src in srcs:
        obj = f"$builddir/{src.removesuffix('.c')}.o"
        objs.append(obj)
        lines.append(f"build {obj}: cc {src}")
        if src == JSFFI_SRC:
            # EM_JS-declared functions (jsffi_init, jsffi_call_method_N, ...)
            # carry import_module/import_name attributes instead of a real
            # body. LLVM's LTO codegen does not reliably preserve them, and
            # wasm-ld reports them as undefined symbols in release builds.
            # jsffi.c is pure glue with nothing to gain from LTO, so always
            # compile it without -flto.
            no_lto = [flag for flag in cflags if flag != "-flto"]
            lines.append(f"  cflags = {fmt_flags(no_lto)}")
    lines.append(f"build $builddir/libspy.a: ar {' '.join(objs)}")

    # libspy.wasm is loaded by the SPy VM, which provides the debug helpers as
    # WASM imports: this is why on wasi we build it out of the testlib flavor
    output = "libspy.a"
    link_flags = None
    link_deps = ""  # other files read by the linker
    if target == "wasi" and kind == "testlib":
        output = "libspy.wasm"
        link_flags = ["--target=wasm32-wasi-musl", "-mexec-model=reactor"]
    elif target == "emscripten":
        output = "libspy.mjs"
        link_flags = [
            "-sWASM_BIGINT",
            "-sEXPORTED_RUNTIME_METHODS=HEAP8,FS,ERRNO_CODES,addOnPostCtor",
            "-lnodefs.js",
            "-lproxyfs.js",
            f"--pre-js={PRE_JS}",
        ]
        link_deps = f" | {PRE_JS}"

    if link_flags is not None:
        lines += [
            "",
            "rule link",
            "  command = $cc $ldflags -Wl,--whole-archive $in -o $out",
            "  description = LINK $out",
            "",
            f"build $builddir/{output}: link $builddir/libspy.a{link_deps}",
            f"  ldflags = {fmt_flags(link_flags)}",
        ]

    lines.append(f"default $builddir/{output}")
    return "\n".join(lines) + "\n"


def skip_reason(target: str) -> Optional[str]:
    """
    Return why the target cannot be built on this machine, or None if it can
    """
    if target == "native-static" and sys.platform == "darwin":
        return "not supported on macOS"
    if target == "emscripten" and shutil.which("emcc") is None:
        return "emcc not found in PATH, please activate the emsdk toolchain"
    return None


def build_libspy(target: str, build_type: BuildType, kind: OutputKind) -> None:
    """
    Build (or rebuild what is out of date in) one variant of libspy
    """
    builddir = py.path.local(get_libdir(target, build_type, kind))
    builddir.ensure(dir=True)
    relative = builddir.relto(LIBSPY) or str(builddir)
    ninja_file = builddir.join("build.ninja")
    ninja_file.write(gen_build_ninja(target, build_type, kind, relative))
    # `ninja` is not necessarily on PATH: run the one of the current interpreter
    cmd = [sys.executable, "-m", "ninja", "-C", str(LIBSPY), "-f", str(ninja_file)]
    subprocess.run(cmd, check=True)


def clean() -> None:
    if BUILD.check(dir=True):
        BUILD.remove()


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m spy.libspy.builder",
        description="Build libspy. By default, build all the variants; the "
        "options restrict which ones.",
    )
    parser.add_argument("--target", choices=sorted({v[0] for v in VARIANTS}))
    parser.add_argument("--build-type", choices=get_args(BuildType))
    parser.add_argument("--output-kind", choices=sorted({v[2] for v in VARIANTS}))
    parser.add_argument("--clean", action="store_true", help="Delete all the builds")
    args = parser.parse_args(argv)

    if args.clean:
        clean()
        return

    variants = [
        (target, build_type, kind)
        for target, build_type, kind in VARIANTS
        if args.target in (None, target)
        and args.build_type in (None, build_type)
        and args.output_kind in (None, kind)
    ]
    if not variants:
        parser.error("no such variant of libspy")

    for target, build_type, kind in variants:
        name = f"{target} {build_type} {kind}"
        reason = skip_reason(target)
        if reason is not None:
            print(f"Skipping libspy {name}: {reason}")
            continue
        print(f"Building libspy {name}", flush=True)
        build_libspy(target, build_type, kind)


if __name__ == "__main__":
    main()
