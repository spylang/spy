"""
Build hook: compile libspy on editable installs (`uv sync`).

SPy can only be installed in editable mode, so building a wheel is an error.

SPY_SKIP_LIBSPY_BUILD=1 installs without compiling libspy. It also allows to
build a wheel which does not contain libspy: this is reserved for the
playground, which serves libspy.mjs separately.
"""

import os
import sys
import sysconfig

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

# no versions here, they are taken from [project] dependencies
BUILD_DEPENDENCIES = {"ninja", "py", "ziglang"}


def skip_requested() -> bool:
    return os.environ.get("SPY_SKIP_LIBSPY_BUILD") in ("true", "1")


def skip_build() -> bool:
    if skip_requested():
        return True
    # Pyodide cannot compile libspy, which is built from the host
    return sys.platform == "emscripten" or sysconfig.get_platform().startswith(
        "emscripten"
    )


class CustomBuildHook(BuildHookInterface):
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
        if self.target_name != "wheel":
            return
        if version != "editable" and not skip_requested():
            raise RuntimeError(
                "SPy cannot be packaged as a wheel yet, only editable installs "
                "are supported: run `uv sync` (or `pip install -e .`) from a "
                "git checkout."
            )
        if skip_build():
            return
        # the project is not installed in the build environment
        sys.path.insert(0, self.root)
        from spy.libspy import builder

        builder.build_variants(builder.VARIANTS)
