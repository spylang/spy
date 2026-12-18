import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Annotated,
    Optional,
)

import click
import py.path
from typer import Option

from spy.analyze.importing import ImportAnalyzer
from spy.backend.c.cbackend import CBackend
from spy.build.build_info import BuildTarget
from spy.build.config import BuildConfig, GCOption, OutputKind
from spy.build.flags import check_cpu
from spy.cli._runners import init_vm, nullcontext, timer
from spy.cli.commands.shared_args import (
    Filename_Required_Args,
    VM_Args,
    _execute_flag,
    _execute_options,
)


@dataclass
class _build_mixin:
    no_compile: Annotated[
        bool,
        Option("--no-compile", help="Generate the C code; do not compile"),
    ] = False

    cdump: Annotated[
        bool,
        Option("--cdump", help="Dump the generated C code to stdout; do not compile"),
    ] = False

    build_dir: Annotated[
        Optional[Path],
        Option(
            "-b",
            "--build-dir",
            help="Directory to store generated files (defaults to build/ next to the "
            ".spy file)",
            show_default=False,
        ),
    ] = None

    opt_level: Annotated[
        int,
        Option(
            "-O",
            metavar="LEVEL",
            help="Optimization level",
        ),
    ] = 0

    warning_as_error: Annotated[
        bool,
        Option("--Werror", help="All compiler warnings are treated as errors"),
    ] = False

    debug_symbols: Annotated[
        bool,
        Option("-g", "--debug-symbols", help="Generate debug symbols"),
    ] = False

    release_mode: Annotated[
        bool,
        Option("--release", help="enable release mode"),
    ] = False

    target: Annotated[
        BuildTarget,
        Option(
            "-t",
            "--target",
            help="Compilation target",
            click_type=click.Choice(BuildTarget.__args__),
        ),
    ] = "native"

    output_kind: Annotated[
        OutputKind,
        Option(
            "-k",
            "--output-kind",
            help="Output kind",
            click_type=click.Choice(OutputKind.__args__),
        ),
    ] = "exe"

    gc: Annotated[
        str,
        Option(
            "--gc",
            help="GC implementation: auto, none, bdwgc (default: auto, "
            "i.e. bdwgc for native, none for wasm targets)",
            click_type=click.Choice(["auto", *GCOption.__args__]),
        ),
    ] = "auto"

    static: Annotated[
        bool,
        Option(
            "--static",
            help="Produce a statically-linked executable (requires --target native)",
        ),
    ] = False

    cpu: Annotated[
        Optional[str],
        Option(
            "--cpu",
            help="Target CPU of the generated code, e.g. --cpu=native or "
            "--cpu=x86-64-v3 (requires --target native). The names are those "
            "of the C compiler. Default: the default of the C compiler.",
        ),
    ] = None


@dataclass
class Build_Args(
    VM_Args, _build_mixin, _execute_flag, _execute_options, Filename_Required_Args
): ...


async def build(args: Build_Args) -> None:
    """Generate c code, compile, and optionally execute"""
    modname = args.filename.stem
    vm = await init_vm(args)

    importer = ImportAnalyzer(vm, modname, use_spyc=not args.no_spyc)
    importer.astcompile_all()
    importer.import_all()

    vm.ast_color_map = {}
    vm.redshift(error_mode=args.error_mode)

    gc: GCOption
    if args.gc == "auto":
        if args.target == "native":
            gc = "bdwgc"
        else:
            gc = "none"
    else:
        gc = args.gc  # type: ignore[assignment]

    if gc != "none" and args.target != "native":
        raise click.UsageError(
            f"WASM targets only support --gc=none, got --gc={args.gc}"
        )

    if args.static and args.target != "native":
        raise click.UsageError("--static can only be used with --target native")

    if args.static and sys.platform == "darwin":
        raise click.UsageError("--static is not supported on macOS")

    if args.cpu is not None and args.target != "native":
        raise click.UsageError(
            f"--cpu can only be used with --target native, got --target={args.target}"
        )

    if args.cpu is not None:
        # fail early (before generating any C and building libspy) and with a
        # clear message: gcc/clang and zig (--static) don't accept the same names
        try:
            check_cpu("native-static" if args.static else "native", args.cpu)
        except ValueError as e:
            raise click.UsageError(str(e))

    config = BuildConfig(
        target=args.target,
        kind=args.output_kind,
        build_type="release" if args.release_mode else "debug",
        warning_as_error=args.warning_as_error,
        gc=gc,
        static=args.static,
        cpu=args.cpu,
    )

    cwd = py.path.local(".")
    build_dir = get_build_dir(args)
    backend = CBackend(vm, modname, config, build_dir, dump_c=args.cdump)

    backend.cwrite()
    if args.cdump:
        return
    backend.write_build_script()
    assert backend.build_script is not None

    if args.no_compile:
        cfiles = ", ".join([f.relto(cwd) for f in backend.cfiles])
        build_script = backend.build_script.relto(cwd)
        print(f"C files:      {cfiles}")
        print(f"Build script: {build_script}")
        return

    outfile = backend.build()
    executable = outfile.relto(cwd)
    if executable == "":
        # outfile is not in a subdir of cwd, let's display the full path
        executable = str(outfile)
    print(f"[{config.build_type}] {executable} ")

    if args.execute:
        with timer() if args.timeit else nullcontext():
            proc = subprocess.run([str(executable)] + (args.argv or []))
        sys.exit(proc.returncode)


def get_build_dir(args: Build_Args) -> py.path.local:
    """Use the provided directory for emitted c files, or adjacent to the provided module if none is present"""
    if args.build_dir is not None:
        build_dir = args.build_dir
    else:
        assert args.filename is not None
        srcdir = args.filename.parent
        build_dir = srcdir / "build"

    # print(f"Build dir:    {build_dir}")
    build_dir.mkdir(exist_ok=True, parents=True)
    return py.path.local(str(build_dir))
