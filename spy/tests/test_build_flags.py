import platform
import sys

import pytest

from spy.build.flags import check_cpu, resolve_cpu, validate_cpu

IS_DARWIN = sys.platform == "darwin"
IS_X86 = platform.machine().lower() in ("x86_64", "amd64")


class TestCpu:
    def test_validate_cpu(self):
        for cpu in ["native", "x86-64-v3", "x86_64_v3", "armv8.2-a+crc"]:
            assert validate_cpu(cpu) == cpu
        # these end up on a command line and in a directory name
        for cpu in ["", "a b", "../x", "-native", "$(x)"]:
            with pytest.raises(ValueError, match="invalid --cpu value"):
                validate_cpu(cpu)

    def test_check_cpu_unknown(self):
        with pytest.raises(ValueError) as exc:
            check_cpu("native", "not-a-real-cpu")
        msg = str(exc.value)
        assert "'not-a-real-cpu' is not a valid --cpu value" in msg
        # this is a gcc/clang problem, don't confuse the user with zig
        assert "zig" not in msg

    @pytest.mark.skipif(IS_DARWIN or not IS_X86, reason="x86 and zig only")
    def test_check_cpu_static_zig_cpu_names(self):
        # zig has its own CPU names: this one is fine for zig...
        check_cpu("native-static", "x86_64_v3")
        # ... but the gcc spelling is not, and the message says what to do
        with pytest.raises(ValueError) as exc:
            check_cpu("native-static", "x86-64-v3")
        msg = str(exc.value)
        assert "'x86-64-v3' is not a valid --cpu value" in msg
        assert "x86_64_v3" in msg
        # zig lists hundreds of CPUs: we must not dump them
        assert len(msg.splitlines()) <= 4

    @pytest.mark.skipif(IS_DARWIN or not IS_X86, reason="x86 only")
    def test_resolve_cpu(self):
        # 'native' is resolved to what the compiler really does...
        assert resolve_cpu("native", "native") == resolve_cpu("native", "native")
        # ... which is different for different CPUs
        assert resolve_cpu("native", "x86-64-v2") != resolve_cpu("native", "x86-64-v3")
