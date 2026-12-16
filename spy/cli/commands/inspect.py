import py

from spy.cli.commands.shared_args import Base_Args_With_Filename


async def inspect(args: Base_Args_With_Filename) -> None:
    """Interactively explore a SPy program and its compilation stages"""
    # imported here to keep the startup of the other commands fast: textual is slow to
    # import
    from spy.inspect.app import InspectApp
    from spy.inspect.session import Session

    session = Session.from_file(py.path.local(args.filename))
    await InspectApp(session).run_async()
