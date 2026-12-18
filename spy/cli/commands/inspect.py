from dataclasses import dataclass
from typing import Annotated

import py
from typer import Option

from spy.cli.commands.shared_args import Base_Args, Filename_Required_Args


@dataclass
class _inspect_mixin:
    show_keys: Annotated[
        bool,
        Option("--show-keys", help="Show the keys which you press, e.g. in a video"),
    ] = False


@dataclass
class Inspect_Args(Base_Args, _inspect_mixin, Filename_Required_Args): ...


async def inspect(args: Inspect_Args) -> None:
    """Interactively explore a SPy program and its compilation stages"""
    # imported here to keep the startup of the other commands fast: textual is slow to
    # import
    from spy.inspect.app import InspectApp
    from spy.inspect.session import Session

    session = Session.from_file(py.path.local(args.filename))
    await InspectApp(session, show_keys=args.show_keys).run_async()
