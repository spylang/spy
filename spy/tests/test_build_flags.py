import platform
import sys

import pytest

from spy.build.flags import check_march, validate_march

IS_DARWIN = sys.platform == "darwin"
IS_X86 = platform.machine().lower() in ("x86_64", "amd64")


class TestMarch:
    def test_validate_march(self):
        for march in ["native", "x86-64-v3", "x86_64_v3", "armv8.2-a+crc"]:
            assert validate_march(march) == march
        # these end up on a command line and in a directory name
        for march in ["", "a b", "../x", "-native", "$(x)"]:
            with pytest.raises(ValueError, match="invalid --march value"):
                validate_march(march)

    def test_check_march_unknown(self):
        with pytest.raises(ValueError) as exc:
            check_march("native", "not-a-real-arch")
        msg = str(exc.value)
        assert "'not-a-real-arch' is not a valid -march value" in msg
        # this is a gcc/clang problem, don't confuse the user with zig
        assert "zig" not in msg

    @pytest.mark.skipif(IS_DARWIN or not IS_X86, reason="x86 and zig only")
    def test_check_march_static_zig_cpu_names(self):
        # zig has its own CPU names: this one is fine for zig...
        check_march("native-static", "x86_64_v3")
        # ... but the gcc spelling is not, and the message says what to do
        with pytest.raises(ValueError) as exc:
            check_march("native-static", "x86-64-v3")
        msg = str(exc.value)
        assert "'x86-64-v3' is not a valid -march value" in msg
        assert "x86_64_v3" in msg
        # zig lists hundreds of CPUs: we must not dump them
        assert len(msg.splitlines()) <= 4
