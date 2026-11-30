"""
The ipykernel-based Jupyter kernel of SPy: `python -m spy.kernel -f CONNECTION_FILE`.

This module is a thin adapter around KernelSession (spy/kernel/session.py),
mapping the Jupyter protocol onto the session:

  | kernel method  | session method                                             |
  | -------------- | ---------------------------------------------------------- |
  | do_execute     | execute (`%%module` cells go to module scope, any other    |
  |                | cell runs in main scope; the cell result is sent as        |
  |                | execute_result with its MIME bundle (the repr, plus the    |
  |                | `_repr_html_`... formats), print output as stream, errors  |
  |                | as error)                                                  |
  | do_is_complete | is_complete                                                |
  | do_complete    | complete                                                   |
  | do_inspect     | inspect                                                    |

ipykernel is an optional dependency (the `jupyter` extra of spylang) and is
imported only here: the rest of spy, and the tests of KernelSession, do not
need it.
"""

import traceback
from importlib.metadata import PackageNotFoundError, version
from typing import Any, Optional

from ipykernel.kernelapp import IPKernelApp
from ipykernel.kernelbase import Kernel

from spy.errors import SPyError
from spy.kernel.session import KernelSession


def _spy_version() -> str:
    try:
        return version("spylang")
    except PackageNotFoundError:
        return "unknown"


class SPyKernel(Kernel):
    implementation = "spy"
    implementation_version = _spy_version()
    banner = "SPy kernel"
    language_info = {
        "name": "spy",
        "mimetype": "text/x-spy",
        "file_extension": ".spy",
        "pygments_lexer": "python",
        "codemirror_mode": "python",
    }

    kernel_session: KernelSession

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.kernel_session = KernelSession()

    async def do_execute(
        self,
        code: str,
        silent: bool,
        store_history: bool = True,
        user_expressions: Optional[dict[str, Any]] = None,
        allow_stdin: bool = False,
        *,
        cell_meta: Optional[dict[str, Any]] = None,
        cell_id: Optional[str] = None,
    ) -> dict[str, Any]:
        try:
            res = self.kernel_session.execute(code)
        except Exception as e:
            # an internal error (a bug in SPy): report it, but keep the kernel alive
            return self._error_reply(
                {
                    "ename": type(e).__name__,
                    "evalue": str(e),
                    "traceback": traceback.format_exc().splitlines(),
                }
            )
        if not silent:
            for name, text in res.stream:
                self.send_response(
                    self.iopub_socket, "stream", {"name": name, "text": text}
                )
            if res.status == "ok" and res.result is not None:
                self.send_response(
                    self.iopub_socket,
                    "execute_result",
                    {
                        "data": res.data,
                        "metadata": {},
                        "execution_count": self.execution_count,
                    },
                )
            elif res.status == "error":
                assert res.error is not None
                self.send_response(
                    self.iopub_socket, "error", self._error_content(res.error)
                )
        if res.status == "ok":
            return {
                "status": "ok",
                "execution_count": self.execution_count,
                "payload": [],
                "user_expressions": {},
            }
        assert res.error is not None
        return self._error_reply(self._error_content(res.error))

    async def do_is_complete(self, code: str) -> dict[str, Any]:
        status, indent = self.kernel_session.is_complete(code)
        return {"status": status, "indent": indent}

    async def do_complete(self, code: str, cursor_pos: int) -> dict[str, Any]:
        matches, start, end = self.kernel_session.complete(code, cursor_pos)
        return {
            "status": "ok",
            "matches": matches,
            "cursor_start": start,
            "cursor_end": end,
            "metadata": {},
        }

    async def do_inspect(
        self,
        code: str,
        cursor_pos: int,
        detail_level: int = 0,
        omit_sections: tuple[Any, ...] = (),
    ) -> dict[str, Any]:
        text = self.kernel_session.inspect(code, cursor_pos)
        if text is None:
            return {"status": "ok", "data": {}, "metadata": {}, "found": False}
        return {
            "status": "ok",
            "data": {"text/plain": text},
            "metadata": {},
            "found": True,
        }

    def _error_reply(self, content: dict[str, Any]) -> dict[str, Any]:
        return {**content, "status": "error", "execution_count": self.execution_count}

    @staticmethod
    def _error_content(err: SPyError) -> dict[str, Any]:
        ename = err.etype[2:] if err.etype.startswith("W_") else err.etype
        evalue = err.w_exc.message
        if err.__traceback__ is not None:
            tb = err.format(use_colors=False).splitlines()
        else:
            # the error was created by the kernel itself, not raised by SPy code
            tb = [f"{ename}: {evalue}"]
        return {"ename": ename, "evalue": evalue, "traceback": tb}


def main() -> None:
    """
    Entry point of `python -m spy.kernel`: start the kernel, reading the
    connection file from the command line (`-f CONNECTION_FILE`, as passed by
    the kernelspec).
    """
    IPKernelApp.launch_instance(kernel_class=SPyKernel)
