from spy.kernel.session import KernelSession
from spy.vm.vm import SPyVM


def make_session() -> KernelSession:
    return KernelSession(SPyVM(), use_spyc=False)


def test_execute():
    ks = make_session()
    assert ks.session.mode == "module"
    assert ks.execute("").status == "ok"
    # a plain cell switches to main scope
    res = ks.execute("1 + 2")
    assert res.status == "ok"
    assert res.result == "3"
    assert res.data == {"text/plain": "3"}
    assert ks.session.mode == "main"
    res = ks.execute("x = 3")
    assert res.result is None
    assert res.data == {}
    # print is captured
    res = ks.execute('print("hello", x)')
    assert res.stream == [("stdout", "hello 3\n")]
    # a failed cell does not kill the session
    res = ks.execute("undefined_name")
    assert res.status == "error"
    assert res.error is not None
    assert res.error.etype == "W_NameError"
    assert ks.execute("x * x").result == "9"


def test_module_cells():
    ks = make_session()
    res = ks.execute("%%module\ndef square(x: i32) -> i32:\n    return x * x\n")
    assert res.status == "ok"
    assert ks.session.mode == "module"  # nothing ran yet
    assert ks.execute("%%module\nimport math\n").status == "ok"
    # a plain cell switches to main scope, where the prelude is visible
    assert ks.execute("square(4)").result == "16"
    assert ks.execute("math.sqrt(16.0)").result == "4.0"


def test_module_cell_errors():
    ks = make_session()
    res = ks.execute("%%frobnicate\nx = 1\n")
    assert res.error is not None
    assert "unknown cell magic" in res.error.w_exc.message
    # a cell which fails the check
    res = ks.execute("%%module\nprint(1)\n")
    assert res.error is not None
    assert res.error.etype == "W_ParseError"
    # module cells are not allowed once in main scope
    ks.execute("1 + 1")
    res = ks.execute("%%module\ndef f() -> None:\n    pass\n")
    assert res.error is not None
    assert "%reset" in res.error.w_exc.message


def test_module_cell_duplicate_def():
    ks = make_session()
    assert ks.execute("%%module\ndef f() -> i32:\n    return 1\n").status == "ok"
    # a duplicate def is rejected by the check, not by %main
    res = ks.execute("%%module\ndef f() -> i32:\n    return 2\n")
    assert res.status == "error"
    assert res.error is not None
    assert res.error.etype == "W_ScopeError"
    assert "already declared" in res.error.w_exc.message
    # and %main still works
    assert ks.execute("%main").status == "ok"
    assert ks.execute("f()").result == "1"


def test_failed_main_can_be_retried():
    ks = make_session()
    # passes the %%module check, but fails when %main imports the prelude
    assert ks.execute("%%module\nx = 1 // 0\n").status == "ok"
    res = ks.execute("%main")
    assert res.status == "error"
    assert res.error is not None
    assert res.error.etype == "W_ZeroDivisionError"
    assert ks.session.mode == "module"
    # a second %main reports the same error, not an AssertionError
    res = ks.execute("%main")
    assert res.status == "error"
    assert res.error is not None
    assert res.error.etype == "W_ZeroDivisionError"


def test_rich_display():
    ks = make_session()
    ks.execute(
        "%%module\n"
        "@struct\n"
        "class Point:\n"
        "    x: i32\n"
        "\n"
        "    def _repr_html_(self) -> str:\n"
        '        return "<b>Point</b>"\n'
        "\n"
        # a method which raises is ignored
        "    def _repr_markdown_(self) -> str:\n"
        "        return str(1 // 0)\n"
        "\n"
        # so is one with the wrong signature
        "    def _repr_latex_(self) -> i32:\n"
        "        return 1\n"
    )
    res = ks.execute("Point(1)")
    assert res.status == "ok"
    # `_repr_svg_` is not defined at all
    assert list(res.data) == ["text/plain", "text/html"]
    assert res.data["text/html"] == "<b>Point</b>"
    assert res.data["text/plain"] == res.result


def test_commands(tmp_path):
    f = tmp_path / "mymod.spy"
    f.write_text("def cube(x: i32) -> i32:\n    return x * x * x\n")
    ks = make_session()

    def error(cmd: str) -> str:
        res = ks.execute(cmd)
        assert res.status == "error"
        assert res.error is not None
        return res.error.w_exc.message

    assert "usage" in error("%load")
    assert "unknown command" in error("%frobnicate")
    assert "cannot load" in error("%load /does/not/exist.spy")
    assert ks.execute(f"%load {f}").status == "ok"
    assert ks.execute("%main").status == "ok"
    assert ks.session.mode == "main"
    assert "module scope" in error("%main")
    assert ks.execute("cube(3)").result == "27"
    # %reset forgets everything
    assert ks.execute("%reset").status == "ok"
    assert ks.session.mode == "module"


def test_is_complete():
    ks = make_session()
    assert ks.is_complete("x = 1") == ("complete", "")
    assert ks.is_complete("for i in range(3):") == ("incomplete", "    ")
    # cell magics are checked on their body, commands are single-line
    assert ks.is_complete("%%module\ndef f(x: i32) -> i32:") == (
        "incomplete",
        "    ",
    )
    assert ks.is_complete("%reset") == ("complete", "")


def test_complete_and_inspect():
    ks = make_session()
    # the cursor can be in the middle of the cell
    assert ks.complete("1 + pri", 7) == (["print"], 4, 7)
    out = ks.inspect("print", 5)
    assert out is not None
    assert out.startswith("def print(")
    assert ks.inspect("nosuch", 6) is None
    assert ks.inspect("x + ", 4) is None  # the cursor is not on a name
