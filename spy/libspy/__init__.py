"""
libspy: the C runtime of SPy.

This package must stay light to import (no wasmtime): the build hook imports
spy.libspy.builder. The runtime classes live in spy.libspy.host and are loaded
lazily, see __getattr__.
"""

import importlib
from typing import TYPE_CHECKING, Any, Optional

import py.path

import spy
from spy.build.flags import get_libdir
from spy.errors import SPyError
from spy.platform import IS_BROWSER, IS_DOCS_BUILD, IS_NODE, IS_PYODIDE

if TYPE_CHECKING:
    from spy.libspy.host import (  # noqa: F401
        BytesLayout,
        LibSPyHost,
        LLSPyInstance,
        StrLayout,
    )
    from spy.llwasm import LLWasmModule, WasmTrap  # noqa: F401

_LAZY = {
    "BytesLayout": "spy.libspy.host",
    "LibSPyHost": "spy.libspy.host",
    "LLSPyInstance": "spy.libspy.host",
    "StrLayout": "spy.libspy.host",
    "LLWasmModule": "spy.llwasm",
    "WasmTrap": "spy.llwasm",
}


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        return getattr(importlib.import_module(_LAZY[name]), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


SRC = spy.ROOT.join("libspy", "src")
INCLUDE = spy.ROOT.join("libspy", "include")
BUILD = spy.ROOT.join("libspy", "build")
DEPS = spy.ROOT.join("libspy", "deps")

# the VM provides the debug helpers as WASM imports, so it always wants the
# testlib flavor of libspy (e.g. build/wasi/debug-testlib)
WASI_TESTLIB = py.path.local(get_libdir("wasi", "debug", "testlib"))
EMSCRIPTEN_TESTLIB = py.path.local(get_libdir("emscripten", "debug", "testlib"))


# on CPython it is loaded on first use: importing this module must not require
# libspy to be already built, else we could not run spy.libspy.builder
LLMOD: Optional["LLWasmModule"] = None

if IS_NODE:
    LIBSPY_WASM = EMSCRIPTEN_TESTLIB.join("libspy.mjs")
    from pyodide.ffi import run_sync

    from spy.llwasm import LLWasmModule

    LLMOD = run_sync(LLWasmModule.async_new(str(LIBSPY_WASM)))
elif IS_BROWSER or IS_DOCS_BUILD:
    LIBSPY_WASM = None  # type: ignore    # needs to be set by the embedder
else:
    assert not IS_PYODIDE
    LIBSPY_WASM = WASI_TESTLIB.join("libspy.wasm")

# XXX ^^^^
# is it correct to always use debug/libspy.wasm? For tests it's surely fine
# since we always compile them with SPY_DEBUG, but we need to double check
# what to do when we do e.g. spy build --release fine sine


def get_LLMOD(
    extra_archives: list[py.path.local] = [],
    *,
    force_rebuild: bool = False,
) -> "LLWasmModule":
    """
    Return a LLWasmModule for libspy, optionally bundled with extra .a archives.

    When extra_archives is empty, returns the prebuilt LLMOD (no build step).
    When extra_archives is non-empty, links libspy.a + each extra archive into
    a single bundle (cached by content hash) and returns a LLWasmModule for it.
    """
    from spy.build.wasm_bundle import get_or_build_bundle
    from spy.llwasm import LLWasmModule

    global LLMOD
    if not extra_archives:
        if LLMOD is None:
            assert not IS_PYODIDE, "use async_get_LLMOD"
            LLMOD = LLWasmModule(str(LIBSPY_WASM))
        return LLMOD

    for archive in extra_archives:
        if not archive.check(file=True):
            raise SPyError(
                "W_ImportError",
                f"cannot find the archive '{archive}'.\n"
                f"Did you forget to build the spyvm extension module?",
            )

    libspy_a = WASI_TESTLIB.join("libspy.a")
    all_archives = [libspy_a] + list(extra_archives)
    bundle_path = get_or_build_bundle(all_archives, force_rebuild=force_rebuild)
    return LLWasmModule(str(bundle_path))


async def async_get_LLMOD() -> "LLWasmModule":
    from spy.llwasm import LLWasmModule

    global LLMOD
    if not IS_PYODIDE:
        return get_LLMOD()
    if LLMOD is None:
        LLMOD = await LLWasmModule.async_new(str(LIBSPY_WASM))
    return LLMOD
