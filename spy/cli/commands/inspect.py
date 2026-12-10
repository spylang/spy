from dataclasses import dataclass

from spy.cli._runners import init_vm
from spy.cli.commands.shared_args import (
    Filename_Required_Args,
    VM_Args,
    _pretty_mixin,
)


@dataclass
class Inspect_Args(VM_Args, _pretty_mixin, Filename_Required_Args): ...


async def inspect(args: Inspect_Args) -> None:
    """Interactively inspect the passes of the pipeline (TUI)"""
    # <ai>textual is imported lazily: it is needed only by this command.</ai>
    from spy.inspect.app import InspectApp
    from spy.inspect.model import InspectModel

    pretty = args.get_pretty_args()
    vm = await init_vm(args)
    model = InspectModel(
        vm,
        str(args.filename),
        args.filename.stem,
        use_spyc=not args.no_spyc,
        error_mode=args.error_mode,
    )
    app = InspectApp(model, pretty)
    await app.run_async()
