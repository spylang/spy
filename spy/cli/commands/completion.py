from dataclasses import dataclass
from typing import Annotated, Literal, Optional

import click
import shellingham
from typer import Argument, Option
from typer.completion import Shells, get_completion_script, install

from spy.cli.commands.shared_args import Base_Args

CompletionAction = Literal["show", "install"]

SHELLS = [shell.value for shell in Shells]


@dataclass
class Completion_Args(Base_Args):
    action: Annotated[
        CompletionAction,
        Argument(
            help="`show` prints the completion script, `install` writes it into the shell config",
            click_type=click.Choice(CompletionAction.__args__),
        ),
    ] = "show"
    shell: Annotated[
        Optional[str],
        Option(
            "--shell",
            help="Shell for which to generate the completion (default: detect the current shell)",
            click_type=click.Choice(SHELLS),
        ),
    ] = None


def detect_shell() -> str:
    try:
        shell, _ = shellingham.detect_shell()
    except shellingham.ShellDetectionFailure:
        raise click.ClickException(
            "could not detect the current shell; "
            f"please pass --shell explicitly (one of: {', '.join(SHELLS)})"
        ) from None
    if shell not in SHELLS:
        raise click.ClickException(
            f"unsupported shell {shell!r}; "
            f"please pass --shell explicitly (one of: {', '.join(SHELLS)})"
        )
    return shell


async def completion(args: Completion_Args) -> None:
    """Set up shell tab completion for the spy command"""
    prog_name = click.get_current_context().find_root().info_name or "spy"
    complete_var = "_{}_COMPLETE".format(prog_name.replace("-", "_").upper())
    shell = args.shell if args.shell is not None else detect_shell()
    if args.action == "show":
        click.echo(
            get_completion_script(
                prog_name=prog_name, complete_var=complete_var, shell=shell
            )
        )
    else:
        shell, path = install(
            shell=shell, prog_name=prog_name, complete_var=complete_var
        )
        click.secho(f"{shell} completion installed in {path}", fg="green")
        click.echo("Completion will take effect once you restart the terminal")
