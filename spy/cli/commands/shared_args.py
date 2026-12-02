from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Optional

import click
from typer import Argument, BadParameter, Option

from spy.doppler import ErrorMode


@dataclass
class Base_Args:
    """
    Base class of the arguments of every spy command. It has no option of its
    own: a command which does not use the VM (`format`, `cleanup`, `pyparse`,
    `self install-kernel`) inherits directly from it, so that it does not show
    options which would have no effect.
    """


@dataclass
class VM_Args(Base_Args):
    """
    Options of the commands which create a VM and run, analyze or compile SPy
    code (`execute`, `build`, `repl`, `parse`, ...).
    """

    pdb: Annotated[
        bool,
        Option("--pdb", help="Enter interp-level debugger in case of error"),
    ] = False

    spdb: Annotated[
        bool,
        Option("--spdb", help="Enter app-level debugger in case of error"),
    ] = False

    error_mode: Annotated[
        ErrorMode,
        Option(
            "-E",
            "--error-mode",
            help="Handling strategy for static errors",
            click_type=click.Choice(ErrorMode.__args__),
        ),
    ] = "eager"

    no_spyc: Annotated[
        bool,
        Option("--no-spyc", help="Disable loading/saving of .spyc cache files"),
    ] = False

    extra_vm_modules: Annotated[
        Optional[list[str]],
        Option(
            "--extra-vm-module",
            help="Path to an out-of-tree builtin module to load (additive with spy.toml)",
        ),
    ] = None

    no_spy_toml: Annotated[
        bool,
        Option("--no-spy-toml", help="Ignore spy.toml project manifest"),
    ] = False


def filename_callback(value: Path) -> Path:
    # filename is required for almost all commands; it must be a file
    if value is None:
        raise BadParameter("FILENAME is required")
    elif not value.exists():
        raise BadParameter(f"File {value} does not exist")
    elif not value.is_file():
        raise BadParameter(f"Path {value} does not refer to a file")
    return value


def filename_optional_callback(value: Optional[Path]) -> Optional[Path]:
    # like filename_callback, but for the commands for which the filename is optional
    if value is None:
        return None
    return filename_callback(value)


@dataclass
class Filename_Required_Args:
    filename: Annotated[
        Path,
        Argument(help="File to operate on", show_default=False),
    ]
    # Since this argument doesn't have a default value, it must come last
    # in the list of base classes of dataclasses that inherit from it


@dataclass
class Base_Args_With_Filename(Base_Args, Filename_Required_Args): ...


@dataclass
class VM_Args_With_Filename(VM_Args, Filename_Required_Args): ...


@dataclass
class _timeit_mixin:
    timeit: Annotated[
        bool,
        Option("--timeit", help="Print execution time"),
    ] = False


@dataclass
class _execute_options(_timeit_mixin):
    argv: Annotated[
        Optional[list[str]],
        Argument(help="Arguments passed to the main() function"),
    ] = None


@dataclass
class _execute_flag:
    execute: Annotated[
        bool, Option("-x", "--execute", help="Execute the given module")
    ] = False


@dataclass
class Execute_Args(VM_Args, _execute_options, Filename_Required_Args): ...
