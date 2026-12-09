import sys
from typing import Any

from spy.cli.commands.astcompile import astcompile
from spy.cli.commands.build import build
from spy.cli.commands.cleanup import cleanup
from spy.cli.commands.colorize import colorize
from spy.cli.commands.completion import completion
from spy.cli.commands.execute import execute
from spy.cli.commands.format import format
from spy.cli.commands.imports import imports
from spy.cli.commands.install_kernel import install_kernel
from spy.cli.commands.parse import parse
from spy.cli.commands.pyparse import pyparse
from spy.cli.commands.redshift import redshift
from spy.cli.commands.repl import repl
from spy.cli.commands.scopes import scopes
from spy.cli.spy_typer import SpyGroupConfig, SpyTyper

app = SpyTyper(
    pretty_exceptions_enable=False,
    cls=SpyGroupConfig,
    no_args_is_help=True,
    help="Command line interface for the SPy interpreter and compiler",
)

# Commands
# Each command should be written as an async function which takes
# a single dataclass as its only argument
# Aliases may be created by separating multiple names with , or |

# This is the order commands will appear in the --help

app.spy_command(execute, name="execute", default=True, strict_argv=True)
app.spy_command(build, name="build", strict_argv=True)
app.spy_command(repl, name="repl", strict_argv=True)
app.spy_command(redshift, name="redshift | rs", strict_argv=True)
app.spy_command(colorize, name="colorize")
app.spy_command(astcompile, name="astcompile")
app.spy_command(parse, name="parse")
app.spy_command(pyparse, name="pyparse")
app.spy_command(imports, name="imports")
app.spy_command(scopes, name="scopes")
app.spy_command(cleanup, name="cleanup")
app.spy_command(format, name="format")

# Setup/installation commands live under `spy self`, to keep the main command
# list focused on what spy does with SPy code
self_app = SpyTyper(
    pretty_exceptions_enable=False,
    cls=SpyGroupConfig,
    no_args_is_help=True,
    help="Manage the spy installation itself (shell completion, Jupyter kernel)",
)
app.add_typer(self_app, name="self")
self_app.spy_command(completion, name="completion")
self_app.spy_command(install_kernel, name="install-kernel")
