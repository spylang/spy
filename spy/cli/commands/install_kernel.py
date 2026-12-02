import json
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Optional

import click
from typer import Option

from spy.cli.commands.shared_args import Base_Args


@dataclass
class InstallKernel_Args(Base_Args):
    name: Annotated[
        str,
        Option("--name", help="Name of the kernelspec directory"),
    ] = "spy"
    display_name: Annotated[
        str,
        Option("--display-name", help="Name shown by Jupyter in its kernel list"),
    ] = "SPy"
    sys_prefix: Annotated[
        bool,
        Option(
            "--sys-prefix",
            help="Install in the current environment (sys.prefix), "
            "e.g. to have the kernel available only when this venv is used",
        ),
    ] = False
    prefix: Annotated[
        Optional[Path],
        Option("--prefix", help="Install under PREFIX/share/jupyter/kernels"),
    ] = None
    system: Annotated[
        bool,
        Option(
            "--system",
            help="Install for all users (default: for the current user only)",
        ),
    ] = False


def make_kernel_json(display_name: str) -> dict:
    """
    The content of kernel.json. Unlike the spec shipped in the wheel (which
    says just `python`), `argv` holds the absolute path of the interpreter which
    runs `spy`: this is the Python where spylang and ipykernel are installed, so
    the kernel works whichever Jupyter starts it.
    """
    return {
        "argv": [sys.executable, "-m", "spy.kernel", "-f", "{connection_file}"],
        "display_name": display_name,
        "language": "spy",
    }


async def install_kernel(args: InstallKernel_Args) -> None:
    """Register the SPy Jupyter kernel (with the path of this Python in argv)"""
    try:
        from jupyter_client.kernelspec import KernelSpecManager
    except ImportError:
        raise click.ClickException(
            "jupyter_client is not installed: "
            "install the Jupyter support with `pip install spylang[jupyter]`"
        )

    if sum([args.sys_prefix, args.prefix is not None, args.system]) > 1:
        raise click.UsageError(
            "--sys-prefix, --prefix and --system are mutually exclusive"
        )

    prefix: Optional[str] = None
    if args.sys_prefix:
        prefix = sys.prefix
    elif args.prefix is not None:
        prefix = str(args.prefix)
    # without --prefix nor --sys-prefix: the per-user directory, unless --system
    user = prefix is None and not args.system

    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "kernel.json").write_text(
            json.dumps(make_kernel_json(args.display_name), indent=2) + "\n"
        )
        dest = KernelSpecManager().install_kernel_spec(
            tmp, kernel_name=args.name, user=user, prefix=prefix, replace=True
        )
    print(f"Installed kernelspec `{args.name}` in {dest}")
    print(f"  argv[0] = {sys.executable}")
