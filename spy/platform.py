import os
import sys

IS_PYODIDE = "_pyodide_core" in sys.modules

if IS_PYODIDE:
    import js  # type: ignore

    IS_BROWSER = hasattr(js, "window")
    IS_NODE = hasattr(js, "process")
else:
    IS_BROWSER = False
    IS_NODE = False

IS_DOCS_BUILD = "mkdocs" in sys.modules


def user_cache_dir(appname: str) -> str:
    """
    The standard per-user cache directory of an application, following the
    conventions of the platform:

      - Linux & co: $XDG_CACHE_HOME/<appname> (default ~/.cache/<appname>)
      - macOS: ~/Library/Caches/<appname>
      - Windows: %LOCALAPPDATA%\\<appname>\\Cache

    The directory is not created.
    """
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        base = os.path.join(home, "Library", "Caches")
        return os.path.join(base, appname)
    elif sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        return os.path.join(base, appname, "Cache")
    else:
        base = os.environ.get("XDG_CACHE_HOME", "")
        # the XDG spec says to ignore relative paths
        if not os.path.isabs(base):
            base = os.path.join(home, ".cache")
        return os.path.join(base, appname)
