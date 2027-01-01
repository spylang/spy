"""
Build hook: compile libspy when the package is built.

  - editable install (`uv sync`): build all the variants in spy/libspy/build;
  - wheel: add the variant used by the interpreter to the wheel.

Set SPY_SKIP_LIBSPY_BUILD=1 to skip the build, e.g. in CI jobs which don't need
libspy, or which build it explicitly with `make -C spy/libspy`.
"""

import os
import shutil
import sys
import sysconfig
import tempfile
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

# no versions here, they are taken from [project] dependencies
BUILD_DEPENDENCIES = {"ninja", "py", "ziglang"}


def skip_build() -> bool:
    if os.environ.get("SPY_SKIP_LIBSPY_BUILD") in ("true", "1"):
        return True
    # Pyodide cannot compile libspy, which is built from the host
    return sys.platform == "emscripten" or sysconfig.get_platform().startswith(
        "emscripten"
    )


class CustomBuildHook(BuildHookInterface):
    _tmp: Path | None = None

    def dependencies(self) -> list[str]:
        # Not in `build-system.requires` because markers cannot express
        # "not targeting emscripten", see pyproject.toml.
        if self.target_name != "wheel" or skip_build():
            return []
        return [
            str(req)
            for req in self.metadata.core.dependencies_complex.values()
            if req.name in BUILD_DEPENDENCIES
        ]

    def initialize(self, version: str, build_data: dict) -> None:
        if self.target_name != "wheel" or skip_build():
            return
        # the project is not installed in the build environment
        sys.path.insert(0, self.root)
        import py.path

        from spy.libspy import builder

        if version == "editable":
            builder.build_variants(builder.VARIANTS)
        else:
            self._tmp = Path(tempfile.mkdtemp(prefix="spy-libspy-"))
            builder.build_for_wheel(py.path.local(self._tmp))
            build_data["force_include"][str(self._tmp)] = "spy/libspy/build"

    def finalize(self, version: str, build_data: dict, artifact_path: str) -> None:
        if self._tmp is not None:
            shutil.rmtree(self._tmp, ignore_errors=True)
