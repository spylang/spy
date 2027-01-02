"""
CLI helper that prints compiler flags for building out-of-tree modules
against libspy.

Usage:
    python -m spy.build.flags --cflags --target=wasi --build-type=debug
    python -m spy.build.flags --ldflags --target=wasi --build-type=release
    python -m spy.build.flags --libdir --target=wasi --build-type=debug
    python -m spy.build.flags --cc --target=wasi
    python -m spy.build.flags --cflags --target=wasi --output-kind=testlib
"""

import argparse
import shlex
import sys
from os import getenv
from typing import Optional

import spy
from spy.build.build_info import BuildType, OutputKind

_LIBSPY = spy.ROOT.join("libspy")
_INCLUDE = _LIBSPY.join("include")
_BUILD = _LIBSPY.join("build")


# Base CFLAGS shared by all targets (also used by spy.libspy.builder)
_BASE_CFLAGS: list[str] = [
    "-fvisibility=hidden",
    "-fPIC",
    "-DSPY_GC_NONE",
]

# WASM ABI/codegen flags shared by wasi and emscripten. They must be passed BOTH when
# compiling and when linking.
_WASM_ABI_FLAGS: list[str] = [
    "-mmultivalue",
    "-Xclang",
    "-target-abi",
    "-Xclang",
    "experimental-mv",
    "-mbulk-memory",
]

_TARGET_CFLAGS: dict[str, list[str]] = {
    "wasi": [
        "-DSPY_TARGET_WASI",
        "--target=wasm32-wasi-musl",
        *_WASM_ABI_FLAGS,
    ],
    "emscripten": [
        "-DSPY_TARGET_EMSCRIPTEN",
        *_WASM_ABI_FLAGS,
    ],
    "native": [
        "-DSPY_TARGET_NATIVE",
    ],
    "native-static": [
        "-DSPY_TARGET_NATIVE",
        "--target=native-native-musl",
        "-mcpu=baseline",
    ],
}

_TARGET_LDFLAGS: dict[str, list[str]] = {
    "wasi": [
        "--target=wasm32-wasi-musl",
        *_WASM_ABI_FLAGS,
    ],
    "emscripten": [
        *_WASM_ABI_FLAGS,
        "-Wl,--whole-archive",
    ],
    "native": [],
    "native-static": [
        "--target=native-native-musl",
        "-mcpu=baseline",
        "-static",
    ],
}

_OUTPUT_KIND_CFLAGS: dict[str, list[str]] = {
    "exe": ["-DSPY_OUTPUT_KIND_EXE"],
    "testlib": ["-DSPY_OUTPUT_KIND_TESTLIB"],
    "py-cffi": ["-DSPY_OUTPUT_KIND_PY_CFFI"],
}

_WARNING_CFLAGS: list[str] = ["-Werror=implicit-function-declaration"]
# -Wno-parentheses: gcc/clang warn on mixed operators without parens (e.g. `a + b << c`,
# `a & b == c`), but the rules differ between compilers and versions. The C backend
# does not try to avoid those warnings, so they must not become errors.
_WARNING_AS_ERROR_CFLAGS: list[str] = [
    "-Werror",
    "-Wno-unreachable-code",
    "-Wno-parentheses",
]

_BUILD_TYPE_CFLAGS: dict[str, list[str]] = {
    "release": ["-DSPY_RELEASE", "-O3", "-flto"],
    "debug": ["-DSPY_DEBUG", "-O0", "-g"],
}

_BUILD_TYPE_LDFLAGS: dict[str, list[str]] = {
    "release": ["-flto"],
    "debug": [],
}

_TARGET_CC: dict[str, str] = {
    "wasi": "python -m ziglang cc",
    "emscripten": "emcc",
    "native": "cc",
    "native-static": "python -m ziglang cc",
}

_TARGET_AR: dict[str, str] = {
    "wasi": "python -m ziglang ar",
    "emscripten": "emar",
    "native": "ar",
    "native-static": "python -m ziglang ar",
}


def fmt_flags(flags: list[str]) -> str:
    """
    Format a list of CFLAGS/LDFLAGS into ninja-compatible format:

      - space-separated string of its items
      - individual items are escaped for ninja syntax
      - individual items are escaped ALSO for shell syntax.

    E.g.:
        >>> fmt_flags(["a", "b", "c"])
        "a b c"

        >>> fmt_flags(["spy_foo$bar"])
        "'spy_foo$$bar'"
    """

    def escape(s: str) -> str:
        return shlex.quote(s.replace("$", "$$"))

    return " ".join([escape(item) for item in flags])


def _check_target(target: str) -> None:
    if target not in _TARGET_CFLAGS:
        raise ValueError(f"Unknown target: {target!r}. Valid: {list(_TARGET_CFLAGS)}")


def _check_build_type(build_type: str) -> None:
    if build_type not in _BUILD_TYPE_CFLAGS:
        raise ValueError(
            f"Unknown build_type: {build_type!r}. Valid: {list(_BUILD_TYPE_CFLAGS)}"
        )


def _check_output_kind(output_kind: str) -> None:
    if output_kind not in _OUTPUT_KIND_CFLAGS:
        raise ValueError(
            f"Unknown output_kind: {output_kind!r}. Valid: {list(_OUTPUT_KIND_CFLAGS)}"
        )


def get_cflags(
    target: str,
    build_type: BuildType,
    output_kind: OutputKind = "exe",
    warning_as_error: bool = False,
) -> list[str]:
    _check_target(target)
    _check_build_type(build_type)
    _check_output_kind(output_kind)
    if warning_as_error or getenv("SPY_WERROR") in ("true", "1"):
        warning_flags = _WARNING_AS_ERROR_CFLAGS
    else:
        warning_flags = _WARNING_CFLAGS
    include = ["-I", str(_INCLUDE)]
    return (
        _BASE_CFLAGS
        + _TARGET_CFLAGS[target]
        + _BUILD_TYPE_CFLAGS[build_type]
        + _OUTPUT_KIND_CFLAGS[output_kind]
        + warning_flags
        + include
    )


def get_ldflags(target: str, build_type: BuildType) -> list[str]:
    _check_target(target)
    _check_build_type(build_type)
    return _TARGET_LDFLAGS[target] + _BUILD_TYPE_LDFLAGS[build_type]


def get_build_dirname(build_type: BuildType, output_kind: OutputKind = "exe") -> str:
    """
    Name of the libspy build dir for the given flavor, e.g. 'debug' or
    'debug-testlib'.

    testlibs need their own libspy.a, which expects the host to provide the
    debug helpers instead of implementing them in debug.c.
    """
    _check_build_type(build_type)
    _check_output_kind(output_kind)
    if output_kind == "testlib":
        return f"{build_type}-testlib"
    return build_type


def get_libdir(
    target: str, build_type: BuildType, output_kind: OutputKind = "exe"
) -> str:
    _check_target(target)
    return str(_BUILD.join(target, get_build_dirname(build_type, output_kind)))


def get_cc(target: str) -> str:
    _check_target(target)
    return _TARGET_CC[target]


def get_ar(target: str) -> str:
    _check_target(target)
    return _TARGET_AR[target]


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        description="Print compiler flags for building out-of-tree libspy modules"
    )
    parser.add_argument(
        "--target",
        choices=list(_TARGET_CFLAGS),
        help="Build target",
    )
    parser.add_argument(
        "--build-type",
        choices=list(_BUILD_TYPE_CFLAGS),
        default="debug",
        help="Build type (default: debug)",
    )
    parser.add_argument(
        "--output-kind",
        choices=list(_OUTPUT_KIND_CFLAGS),
        default="exe",
        help="Output kind (default: exe)",
    )
    parser.add_argument(
        "--warning-as-error",
        action="store_true",
        help="Treat warnings as errors (overrides SPY_WERROR env var)",
    )
    parser.add_argument(
        "--cflags",
        action="store_true",
        help="Print CFLAGS (requires --target)",
    )
    parser.add_argument(
        "--ldflags",
        action="store_true",
        help="Print LDFLAGS (requires --target)",
    )
    parser.add_argument(
        "--libdir",
        action="store_true",
        help="Print the libspy build directory (-L path, requires --target)",
    )
    parser.add_argument(
        "--cc",
        action="store_true",
        help="Print the C compiler for the given target (requires --target)",
    )
    parser.add_argument(
        "--ar",
        action="store_true",
        help="Print the archiver for the given target (requires --target)",
    )
    args = parser.parse_args(argv)

    parts: list[str] = []

    if args.cflags:
        if not args.target:
            print("error: --cflags requires --target", file=sys.stderr)
            sys.exit(1)
        parts += get_cflags(
            args.target,
            args.build_type,
            args.output_kind,
            args.warning_as_error,
        )

    if args.ldflags:
        if not args.target:
            print("error: --ldflags requires --target", file=sys.stderr)
            sys.exit(1)
        parts += get_ldflags(args.target, args.build_type)

    if args.libdir:
        if not args.target:
            print("error: --libdir requires --target", file=sys.stderr)
            sys.exit(1)
        parts.append(f"-L{get_libdir(args.target, args.build_type, args.output_kind)}")

    if args.cc:
        if not args.target:
            print("error: --cc requires --target", file=sys.stderr)
            sys.exit(1)
        parts.append(get_cc(args.target))

    if args.ar:
        if not args.target:
            print("error: --ar requires --target", file=sys.stderr)
            sys.exit(1)
        parts.append(get_ar(args.target))

    if parts:
        print(" ".join(parts))


if __name__ == "__main__":
    main()
