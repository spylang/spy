import textwrap

import pytest

from spy import ast
from spy.analyze.scope import ScopeAnalyzer
from spy.astcompile import astcompile
from spy.errors import SPyError
from spy.fqn import FQN
from spy.parser import Parser
from spy.vm.astframe import ASTFrame
from spy.vm.function import W_ASTFunc
from spy.vm.modframe import ModFrame
from spy.vm.vm import SPyVM


class TestASTFrame:
    def make_frame(self, src: str) -> tuple[SPyVM, ASTFrame, ast.Block]:
        vm = SPyVM()
        mod = Parser(textwrap.dedent(src), "<repl>.spy").parse()
        sa = ScopeAnalyzer("replmod", mod)
        sa.analyze()
        cmod = astcompile(mod, scope_analyzer=sa)
        w_mod = ModFrame(vm, FQN("replmod"), cmod).run()
        w_main = w_mod.getattr_maybe(vm, "__repl_main__")
        assert isinstance(w_main, W_ASTFunc)
        funcdef = next(
            decl.funcdef
            for decl in cmod.decls
            if isinstance(decl, ast.GlobalFuncDef)
            and decl.funcdef.name == "__repl_main__"
        )
        return vm, ASTFrame(vm, w_main, []), funcdef.body

    def test_run_interactive_returns_last_expr(self):
        src = """
        def __repl_main__() -> None:
            x = 40
            x + 2
        """
        vm, frame, block = self.make_frame(src)
        wam = frame.run_interactive(block)
        assert wam is not None
        assert vm.unwrap(wam.w_val) == 42

    def test_run_interactive_no_trailing_expr(self):
        src = """
        def __repl_main__() -> None:
            x = 40
        """
        vm, frame, block = self.make_frame(src)
        assert frame.run_interactive(block) is None

    def test_run_interactive_classdef(self):
        src = """
        @struct
        class Point:
            x: i32

        def __repl_main__() -> None:
            @struct
            class Local:
                y: i32
            p = Point(1)
            p.x
        """
        vm, frame, block = self.make_frame(src)
        wam = frame.run_interactive(block)
        assert wam is not None
        assert vm.unwrap(wam.w_val) == 1

    def test_run_interactive_traceback_repl_source(self):
        src = """
        def boom() -> None:
            1 // 0

        def __repl_main__() -> None:
            boom()
        """
        vm, frame, block = self.make_frame(src)
        with pytest.raises(SPyError) as exc:
            frame.run_interactive(block)
        out = exc.value.format(use_colors=False)
        assert "* <repl>.spy at <repl>.spy:" in out
        assert "run_interactive" not in out
