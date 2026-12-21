"""
This module implements the low-level internal `_simd` VM module, exposing `SIMD`.
"""

import math
import operator
import struct
from typing import TYPE_CHECKING, Annotated, Any, Sequence

from spy.errors import SPyError
from spy.fqn import FQN
from spy.vm.b import B
from spy.vm.builtin import builtin_classmethod, builtin_method
from spy.vm.float32 import float32
from spy.vm.function import FuncParam, W_Func, W_FuncType
from spy.vm.irtag import IRTag
from spy.vm.member import Member
from spy.vm.modules.unsafe.div import ieee754_float_div
from spy.vm.modules.unsafe.misc import sizeof
from spy.vm.object import W_Object, W_Type
from spy.vm.opspec import W_MetaArg, W_OpSpec
from spy.vm.primitive import W_I32, W_Bool, W_Dynamic
from spy.vm.registry import ModuleRegistry
from spy.vm.struct import W_StructType

if TYPE_CHECKING:
    from spy.vm.vm import SPyVM


SIMD = ModuleRegistry("_simd")


# The set of numeric primitives which are legal SIMD lane dtypes.
SIMD_DTYPES = (
    B.w_i8,
    B.w_u8,
    B.w_i32,
    B.w_u32,
    B.w_f32,
    B.w_i64,
    B.w_u64,
    B.w_f64,
)


# The mask of a comparison is the signed-int vector with the same lane width
# (this is what gcc/clang return for `vector_size` comparisons), with lanes
# -1 (true) or 0 (false).
SIMD_MASK_DTYPE = {
    B.w_i8: B.w_i8,
    B.w_u8: B.w_i8,
    B.w_i32: B.w_i32,
    B.w_u32: B.w_i32,
    B.w_f32: B.w_i32,
    B.w_i64: B.w_i64,
    B.w_u64: B.w_i64,
    B.w_f64: B.w_i64,
}

SIMD_INT_DTYPES = frozenset({B.w_i8, B.w_u8, B.w_i32, B.w_u32, B.w_i64, B.w_u64})
SIMD_FLOAT_DTYPES = frozenset({B.w_f32, B.w_f64})


@SIMD.builtin_type("SimdType")
class W_SimdType(W_Type):
    """
    The *type* of a SIMD vector, e.g. `SIMD[f32, 4]`.
    """

    w_dtype: Annotated[W_Type, Member("dtype")]
    w_length: Annotated[W_I32, Member("length")]
    length: int

    def repr_hints(self) -> list[str]:
        return super().repr_hints() + ["simd"]

    def is_struct(self, vm: "SPyVM") -> bool:
        return False


@SIMD.builtin_type("Simd")
class W_Simd(W_Object):
    """
    A SIMD vector *value*, e.g. an instance of `SIMD[f32, 4]`.
    """

    __spy_storage_category__ = "value"

    w_simdtype: W_SimdType
    lanes_w: list  # list[W_Object], length == w_simdtype.length

    def __init__(self, w_simdtype: W_SimdType, lanes_w: list) -> None:
        assert len(lanes_w) == w_simdtype.length
        self.w_simdtype = w_simdtype
        self.lanes_w = lanes_w

    def spy_get_w_type(self, vm: "SPyVM") -> W_Type:
        return self.w_simdtype

    def spy_key(self, vm: "SPyVM") -> Any:
        t = self.w_simdtype.spy_key(vm)
        lanes = tuple(w_lane.spy_key(vm) for w_lane in self.lanes_w)
        return ("simd", t, lanes)

    def __repr__(self) -> str:
        fqn = self.w_simdtype.fqn
        return f"<spy simd {fqn}({self.lanes_w})>"

    # ===== construction: SIMD[T, N](v0, ..., vN-1) =====

    @builtin_method("__new__", color="blue", kind="metafunc")
    @staticmethod
    def w_NEW(vm: "SPyVM", wam_self: W_MetaArg, *args_wam: W_MetaArg) -> W_OpSpec:
        w_simdtype = wam_self.w_blueval
        assert isinstance(w_simdtype, W_SimdType)
        length = w_simdtype.length
        nargs = len(args_wam)
        t = w_simdtype.fqn.human_name(vm)

        if nargs == 0:
            err = SPyError("W_TypeError", "SIMD requires explicit initialization")
            err.add(
                "error",
                f"use `{t}.zeros()`, `{t}.splat(x)` or pass {length} values",
                wam_self.loc,
            )
            raise err

        elif nargs != length:
            err = SPyError("W_TypeError", f"`{t}` expects {length} values, got {nargs}")
            err.add("error", f"this is `{t}`", wam_self.loc)
            raise err

        w_make = vm.lookup_global(w_simdtype.fqn.join("__make__"))
        assert isinstance(w_make, W_Func)
        return W_OpSpec(w_make, list(args_wam))

    # ===== constructors which don't take one value per lane =====

    @builtin_classmethod("zeros", color="blue", kind="metafunc")
    @staticmethod
    def w_ZEROS(vm: "SPyVM", wam_self: W_MetaArg) -> W_OpSpec:
        w_simdtype = wam_self.w_blueval
        assert isinstance(w_simdtype, W_SimdType)
        w_dtype = w_simdtype.w_dtype
        N = w_simdtype.length
        zero = 0.0 if w_dtype in (B.w_f32, B.w_f64) else 0
        lanes_w = [w_dtype.pyclass(zero) for _ in range(N)]  # type: ignore
        return W_OpSpec.const(W_Simd(w_simdtype, lanes_w))

    @builtin_classmethod("splat", color="blue", kind="metafunc")
    @staticmethod
    def w_SPLAT(vm: "SPyVM", wam_self: W_MetaArg, wam_x: W_MetaArg) -> W_OpSpec:
        w_simdtype = wam_self.w_blueval
        assert isinstance(w_simdtype, W_SimdType)
        SIMD_T = Annotated[W_Simd, w_simdtype]
        T = Annotated[W_Object, w_simdtype.w_dtype]

        @vm.register_builtin_func(
            w_simdtype.fqn, "splat", irtag=IRTag("simd.splat"), is_pure=True
        )
        def w_splat(vm: "SPyVM", w_x: T) -> SIMD_T:
            return W_Simd(w_simdtype, [w_x] * w_simdtype.length)

        return W_OpSpec(w_splat, [wam_x])

    @builtin_classmethod("iota", color="blue", kind="metafunc")
    @staticmethod
    def w_IOTA(vm: "SPyVM", wam_self: W_MetaArg, *args_wam: W_MetaArg) -> W_OpSpec:
        """
        `SIMD[T, N].iota(start=0, step=1)` returns the vector whose lane `i`
        is `start + i * step`.

        Integer lanes never wrap around: if a lane falls outside the range of
        `T`, an error is raised, at compile time when `start` and `step` are
        blue and at runtime otherwise.
        """
        w_simdtype = wam_self.w_blueval
        assert isinstance(w_simdtype, W_SimdType)
        w_dtype = w_simdtype.w_dtype
        N = w_simdtype.length
        SIMD_T = Annotated[W_Simd, w_simdtype]
        T = Annotated[W_Object, w_dtype]
        t = w_simdtype.fqn.human_name(vm)
        dtype = w_dtype.fqn.human_name(vm)

        if len(args_wam) > 2:
            err = SPyError(
                "W_TypeError",
                f"`{t}.iota` expects at most 2 arguments (start, step), "
                f"got {len(args_wam)}",
            )
            err.add("error", f"this is `{t}`", wam_self.loc)
            raise err

        args_wam_full = list(args_wam)
        if len(args_wam_full) == 0:
            w_zero = w_dtype.pyclass(0)  # type: ignore
            args_wam_full.append(W_MetaArg.from_w_obj(vm, w_zero, loc=wam_self.loc))
        if len(args_wam_full) == 1:
            w_one = w_dtype.pyclass(1)  # type: ignore
            args_wam_full.append(W_MetaArg.from_w_obj(vm, w_one, loc=wam_self.loc))

        dtype_limits = vm.int_limits(w_dtype)
        blue_int_args = all(
            wam.is_blue() and vm.int_limits(wam.w_static_T) is not None
            for wam in args_wam_full
        )
        if dtype_limits is not None and blue_int_args:
            # all the lanes are known at compile time: check them now and
            # return a constant, so that no check is needed at runtime
            start_i = int(args_wam_full[0].w_blueval.value)  # type: ignore
            step_i = int(args_wam_full[1].w_blueval.value)  # type: ignore
            lanes = [start_i + i * step_i for i in range(N)]
            lo, hi = dtype_limits
            for lane, value in enumerate(lanes):
                if not lo <= value <= hi:
                    err = SPyError(
                        "W_TypeError",
                        f"`{t}.iota` overflows `{dtype}`: lane {lane} would be {value}",
                    )
                    err.add("error", f"this is `{t}`", wam_self.loc)
                    raise err
            lanes_w = [w_dtype.pyclass(v) for v in lanes]  # type: ignore
            return W_OpSpec.const(W_Simd(w_simdtype, lanes_w))

        if dtype_limits is None:
            # float dtypes: lanes follow C float semantics, no overflow check
            @vm.register_builtin_func(
                w_simdtype.fqn, "iota", irtag=IRTag("simd.iota"), is_pure=True
            )
            def w_iota(vm: "SPyVM", w_start: T, w_step: T) -> SIMD_T:
                start = w_start.value  # type: ignore
                step = w_step.value  # type: ignore
                items: list
                # for f32, `start` and `step` are `float32`: every operation
                # is rounded to f32
                to_lane = float32 if w_dtype is B.w_f32 else float
                items = [start + step * to_lane(i) for i in range(N)]
                lanes_w = [w_dtype.pyclass(x) for x in items]  # type: ignore
                return W_Simd(w_simdtype, lanes_w)

        else:
            # int dtypes with red arguments: check at runtime that no lane
            # overflows instead of wrapping
            @vm.register_builtin_func(
                w_simdtype.fqn, "iota", irtag=IRTag("simd.iota"), is_pure=True
            )
            def w_iota(vm: "SPyVM", w_start: T, w_step: T) -> SIMD_T:
                start = w_start.value  # type: ignore
                step = w_step.value  # type: ignore
                assert dtype_limits is not None
                lo, hi = dtype_limits
                start_i = int(start)
                step_i = int(step)
                items = []
                for i in range(N):
                    v = start_i + i * step_i
                    if not lo <= v <= hi:
                        raise SPyError(
                            "W_PanicError",
                            f"`{t}.iota` overflows `{dtype}`: lane {i} would be {v}",
                        )
                    items.append(v)
                lanes_w = [w_dtype.pyclass(x) for x in items]  # type: ignore
                return W_Simd(w_simdtype, lanes_w)

        return W_OpSpec(w_iota, args_wam_full)

    # ===== conversion from a list or a tuple =====

    @builtin_method("__convert_from__", color="blue", kind="metafunc")
    @staticmethod
    def w_CONVERT_FROM(
        vm: "SPyVM",
        wam_expT: W_MetaArg,
        wam_gotT: W_MetaArg,
        wam_obj: W_MetaArg,
    ) -> W_OpSpec:
        w_simdtype = wam_expT.w_blueval
        w_gotT = wam_gotT.w_blueval
        assert isinstance(w_simdtype, W_SimdType)
        assert isinstance(w_gotT, W_Type)
        w_dtype = w_simdtype.w_dtype
        length = w_simdtype.length

        if vm.is_list_type(w_gotT):
            converter = "from_list"
        elif vm.is_tuple_type(w_gotT) and isinstance(w_gotT, W_StructType):
            converter = "from_tuple"
            nitems = len(list(w_gotT.iterfields_w()))
            if nitems != length:
                t = w_simdtype.fqn.human_name(vm)
                got = w_gotT.fqn.human_name(vm)
                err = SPyError(
                    "W_TypeError", f"`{t}` expects {length} values, got {nitems}"
                )
                err.add("error", f"this is `{got}`", wam_obj.loc)
                raise err
        else:
            return W_OpSpec.NULL

        vm.import_("simd")
        w_converter = vm.lookup_global(FQN(f"simd::{converter}"))
        w_impl = vm.getitem_w(w_converter, w_dtype, vm.wrap(length), w_gotT)
        assert isinstance(w_impl, W_Func)
        if wam_obj.is_blue():
            w_res = vm.fast_call(w_impl, [wam_obj.w_blueval])
            return W_OpSpec.const(w_res)
        return W_OpSpec(w_impl, [wam_obj])

    # ===== lane read: v[i] (red index) -> simd.getitem =====
    @builtin_method("__getitem__", color="blue", kind="metafunc")
    @staticmethod
    def w_GETITEM(vm: "SPyVM", wam_self: W_MetaArg, wam_i: W_MetaArg) -> W_OpSpec:
        w_simdtype = wam_self.w_static_T
        assert isinstance(w_simdtype, W_SimdType)
        w_dtype = w_simdtype.w_dtype
        length = w_simdtype.length

        SIMD_T = Annotated[W_Simd, w_simdtype]
        T = Annotated[W_Object, w_dtype]
        irtag = IRTag("simd.getitem")

        @vm.register_builtin_func(w_simdtype.fqn, "getitem", irtag=irtag)
        def w_simd_getitem(vm: "SPyVM", w_v: SIMD_T, w_i: W_I32) -> T:
            i = vm.unwrap_i32(w_i)
            if not (0 <= i < length):
                raise SPyError("W_PanicError", "SIMD index out of bounds")
            return w_v.lanes_w[i]

        return W_OpSpec(w_simd_getitem, [wam_self, wam_i])

    # ===== lane replace: v._with_lane(i, x) -> new vector =====
    #
    # SIMD values are immutable, so this returns a modified copy.  It is an
    # internal building block (used by `__convert_from__`).
    @builtin_method("_with_lane", color="blue", kind="metafunc")
    @staticmethod
    def w_WITH_LANE(
        vm: "SPyVM", wam_self: W_MetaArg, wam_i: W_MetaArg, wam_x: W_MetaArg
    ) -> W_OpSpec:
        w_simdtype = wam_self.w_static_T
        assert isinstance(w_simdtype, W_SimdType)
        w_dtype = w_simdtype.w_dtype
        length = w_simdtype.length

        SIMD_T = Annotated[W_Simd, w_simdtype]
        T = Annotated[W_Object, w_dtype]
        irtag = IRTag("simd.with_lane")

        @vm.register_builtin_func(w_simdtype.fqn, "with_lane", irtag=irtag)
        def w_simd_with_lane(vm: "SPyVM", w_v: SIMD_T, w_i: W_I32, w_x: T) -> SIMD_T:
            i = vm.unwrap_i32(w_i)
            if not (0 <= i < length):
                raise SPyError("W_PanicError", "SIMD index out of bounds")
            lanes_w = list(w_v.lanes_w)
            lanes_w[i] = w_x
            return W_Simd(w_simdtype, lanes_w)

        return W_OpSpec(w_simd_with_lane, [wam_self, wam_i, wam_x])

    # ===== elementwise arithmetic: a + b, a - b, a * b, a / b (floats only) =====

    @builtin_method("__add__", color="blue", kind="metafunc")
    @staticmethod
    def w_ADD(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_binop_meta(vm, wam_self, "add")

    @builtin_method("__sub__", color="blue", kind="metafunc")
    @staticmethod
    def w_SUB(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_binop_meta(vm, wam_self, "sub")

    @builtin_method("__mul__", color="blue", kind="metafunc")
    @staticmethod
    def w_MUL(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_binop_meta(vm, wam_self, "mul")

    @builtin_method("__div__", color="blue", kind="metafunc")
    @staticmethod
    def w_DIV(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_binop_meta(vm, wam_self, "div")

    # ===== elementwise bitwise ops (integer lanes only) =====

    @builtin_method("__and__", color="blue", kind="metafunc")
    @staticmethod
    def w_AND(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_binop_meta(vm, wam_self, "and")

    @builtin_method("__or__", color="blue", kind="metafunc")
    @staticmethod
    def w_OR(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_binop_meta(vm, wam_self, "or")

    @builtin_method("__xor__", color="blue", kind="metafunc")
    @staticmethod
    def w_XOR(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_binop_meta(vm, wam_self, "xor")

    @builtin_method("__lshift__", color="blue", kind="metafunc")
    @staticmethod
    def w_LSHIFT(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_binop_meta(vm, wam_self, "lshift")

    @builtin_method("__rshift__", color="blue", kind="metafunc")
    @staticmethod
    def w_RSHIFT(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_binop_meta(vm, wam_self, "rshift")

    # ===== elementwise comparison: the result is a mask =====

    @builtin_method("__eq__", color="blue", kind="metafunc")
    @staticmethod
    def w_EQ(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_cmp_meta(vm, wam_self, "eq")

    @builtin_method("__ne__", color="blue", kind="metafunc")
    @staticmethod
    def w_NE(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_cmp_meta(vm, wam_self, "ne")

    @builtin_method("__lt__", color="blue", kind="metafunc")
    @staticmethod
    def w_LT(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_cmp_meta(vm, wam_self, "lt")

    @builtin_method("__le__", color="blue", kind="metafunc")
    @staticmethod
    def w_LE(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_cmp_meta(vm, wam_self, "le")

    @builtin_method("__gt__", color="blue", kind="metafunc")
    @staticmethod
    def w_GT(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_cmp_meta(vm, wam_self, "gt")

    @builtin_method("__ge__", color="blue", kind="metafunc")
    @staticmethod
    def w_GE(vm: "SPyVM", wam_self: W_MetaArg, wam_other: W_MetaArg) -> W_OpSpec:
        return _simd_cmp_meta(vm, wam_self, "ge")

    # ===== mask.select(a, b) =====

    @builtin_method("select", color="blue", kind="metafunc")
    @staticmethod
    def w_SELECT(
        vm: "SPyVM", wam_self: W_MetaArg, wam_a: W_MetaArg, wam_b: W_MetaArg
    ) -> W_OpSpec:
        w_mask_t = wam_self.w_static_T
        w_op_t = wam_a.w_static_T
        assert isinstance(w_mask_t, W_SimdType)
        if not isinstance(w_op_t, W_SimdType):
            return W_OpSpec.NULL
        if not _is_valid_mask(w_mask_t, w_op_t):
            raise _invalid_mask_error(vm, wam_self, w_mask_t, w_op_t)

        MASK_T = Annotated[W_Simd, w_mask_t]
        SIMD_T = Annotated[W_Simd, w_op_t]

        @vm.register_builtin_func(
            w_op_t.fqn, "__select__", [w_mask_t.fqn], irtag=IRTag("simd.select")
        )
        def w_select(vm: "SPyVM", w_mask: MASK_T, w_a: SIMD_T, w_b: SIMD_T) -> SIMD_T:
            # The C code is a bitwise blend, which only agrees with this for
            # canonical masks (lanes 0 or -1), i.e. the result of a comparison.
            lanes_w = [
                w_x if int(w_m.value) != 0 else w_y
                for w_m, w_x, w_y in zip(w_mask.lanes_w, w_a.lanes_w, w_b.lanes_w)
            ]
            return W_Simd(w_op_t, lanes_w)

        return W_OpSpec(w_select)

    # ===== horizontal reductions: vector -> scalar =====

    @builtin_method("reduce_add", color="blue", kind="metafunc")
    @staticmethod
    def w_REDUCE_ADD(
        vm: "SPyVM", wam_self: W_MetaArg, *args_wam: W_MetaArg
    ) -> W_OpSpec:
        return _simd_reduce_meta(vm, wam_self, "add", args_wam)

    @builtin_method("reduce_mul", color="blue", kind="metafunc")
    @staticmethod
    def w_REDUCE_MUL(
        vm: "SPyVM", wam_self: W_MetaArg, *args_wam: W_MetaArg
    ) -> W_OpSpec:
        return _simd_reduce_meta(vm, wam_self, "mul", args_wam)

    @builtin_method("reduce_min", color="blue", kind="metafunc")
    @staticmethod
    def w_REDUCE_MIN(
        vm: "SPyVM", wam_self: W_MetaArg, *args_wam: W_MetaArg
    ) -> W_OpSpec:
        return _simd_reduce_meta(vm, wam_self, "min", args_wam)

    @builtin_method("reduce_max", color="blue", kind="metafunc")
    @staticmethod
    def w_REDUCE_MAX(
        vm: "SPyVM", wam_self: W_MetaArg, *args_wam: W_MetaArg
    ) -> W_OpSpec:
        return _simd_reduce_meta(vm, wam_self, "max", args_wam)

    @builtin_method("any", color="blue", kind="metafunc")
    @staticmethod
    def w_ANY(vm: "SPyVM", wam_self: W_MetaArg, *args_wam: W_MetaArg) -> W_OpSpec:
        return _simd_anyall_meta(vm, wam_self, "any", args_wam)

    @builtin_method("all", color="blue", kind="metafunc")
    @staticmethod
    def w_ALL(vm: "SPyVM", wam_self: W_MetaArg, *args_wam: W_MetaArg) -> W_OpSpec:
        return _simd_anyall_meta(vm, wam_self, "all", args_wam)

    # ===== lane conversion: v.reinterpret_as(T) =====

    @builtin_method("reinterpret_as", color="blue", kind="metafunc")
    @staticmethod
    def w_REINTERPRET_AS(
        vm: "SPyVM", wam_self: W_MetaArg, wam_T: W_MetaArg
    ) -> W_OpSpec:
        """
        v.reinterpret_as(T): the result has exactly the same bytes as `v`, read
        as lanes of type `T`. `T` must be a lane dtype with the same byte-width
        as the current one, so that the number of lanes is unchanged.
        """
        w_simdtype = wam_self.w_static_T
        assert isinstance(w_simdtype, W_SimdType)
        w_src_dtype = w_simdtype.w_dtype
        src = w_simdtype.fqn.human_name(vm)

        if not wam_T.is_blue():
            err = SPyError(
                "W_TypeError", f"`{src}.reinterpret_as` expects a blue dtype"
            )
            err.add("error", "this is red", wam_T.loc)
            raise err

        w_T = wam_T.w_blueval
        if isinstance(w_T, W_SimdType):
            got = w_T.fqn.human_name(vm)
            err = SPyError("W_TypeError", "expected a lane dtype, got a SIMD type")
            err.add("error", f"this is `{got}`", wam_T.loc)
            raise err
        if not isinstance(w_T, W_Type):
            got = wam_T.w_static_T.fqn.human_name(vm)
            err = SPyError("W_TypeError", f"expected a lane dtype, got `{got}`")
            err.add("error", f"this is `{got}`", wam_T.loc)
            raise err
        if w_T not in SIMD_DTYPES:
            got = w_T.fqn.human_name(vm)
            err = SPyError(
                "W_TypeError",
                f"SIMD element type must be a numeric primitive, got `{got}`",
            )
            err.add("error", f"this is `{got}`", wam_T.loc)
            raise err

        w_dst_simdtype = vm.fast_call(SIMD.w_SIMD, [w_T, W_I32(w_simdtype.length)])
        assert isinstance(w_dst_simdtype, W_SimdType)
        if sizeof(w_T) != sizeof(w_src_dtype):
            dst = w_dst_simdtype.fqn.human_name(vm)
            err = SPyError(
                "W_TypeError",
                f"cannot reinterpret `{src}` as `{dst}`: lane byte-width mismatch",
            )
            err.add("error", f"this is `{src}`", wam_self.loc)
            raise err

        SIMD_SRC = Annotated[W_Simd, w_simdtype]
        SIMD_DST = Annotated[W_Simd, w_dst_simdtype]
        irtag = IRTag("simd.reinterpret")

        @vm.register_builtin_func(
            w_simdtype.fqn, "reinterpret_as", [w_T.fqn], irtag=irtag, is_pure=True
        )
        def w_reinterpret(vm: "SPyVM", w_v: SIMD_SRC) -> SIMD_DST:
            lanes_w = [
                _lane_from_bits(_lane_to_bits(w_lane, w_src_dtype), w_T)
                for w_lane in w_v.lanes_w
            ]
            return W_Simd(w_dst_simdtype, lanes_w)

        return W_OpSpec(w_reinterpret, [wam_self])

    # ===== lane conversion: v.convert_to(T) =====

    @builtin_method("convert_to", color="blue", kind="metafunc")
    @staticmethod
    def w_CONVERT_TO(vm: "SPyVM", wam_self: W_MetaArg, wam_T: W_MetaArg) -> W_OpSpec:
        """
        v.convert_to(T): each lane is converted by value to the lane type `T`,
        like the scalar conversions `f32(x)`, `f64(x)`. `T` must be a lane
        dtype with the same byte-width as the current one, so that the number
        of lanes is unchanged.

        The only non-identity conversions are int -> float of the same
        lane width (i32/u32 -> f32, i64/u64 -> f64), which can never be
        undefined behavior in C.
        """
        w_simdtype = wam_self.w_static_T
        assert isinstance(w_simdtype, W_SimdType)
        w_src_dtype = w_simdtype.w_dtype
        src = w_simdtype.fqn.human_name(vm)

        if not wam_T.is_blue():
            err = SPyError("W_TypeError", f"`{src}.convert_to` expects a blue dtype")
            err.add("error", "this is red", wam_T.loc)
            raise err

        w_T = wam_T.w_blueval
        if isinstance(w_T, W_SimdType):
            got = w_T.fqn.human_name(vm)
            err = SPyError("W_TypeError", "expected a lane dtype, got a SIMD type")
            err.add("error", f"this is `{got}`", wam_T.loc)
            raise err
        if not isinstance(w_T, W_Type):
            got = wam_T.w_static_T.fqn.human_name(vm)
            err = SPyError("W_TypeError", f"expected a lane dtype, got `{got}`")
            err.add("error", f"this is `{got}`", wam_T.loc)
            raise err
        if w_T not in SIMD_DTYPES:
            got = w_T.fqn.human_name(vm)
            err = SPyError(
                "W_TypeError",
                f"SIMD element type must be a numeric primitive, got `{got}`",
            )
            err.add("error", f"this is `{got}`", wam_T.loc)
            raise err

        w_dst_simdtype = vm.fast_call(SIMD.w_SIMD, [w_T, W_I32(w_simdtype.length)])
        assert isinstance(w_dst_simdtype, W_SimdType)
        dst = w_dst_simdtype.fqn.human_name(vm)

        if sizeof(w_T) != sizeof(w_src_dtype):
            err = SPyError(
                "W_TypeError",
                f"cannot cast `{src}` to `{dst}`: lane byte-width mismatch",
            )
            err.add("error", f"this is `{src}`", wam_self.loc)
            raise err

        if w_T is not w_src_dtype:
            if w_src_dtype in SIMD_INT_DTYPES and w_T in SIMD_INT_DTYPES:
                # same-width int -> int keeps the bits: that is reinterpret_as
                err = SPyError(
                    "W_TypeError",
                    f"cannot cast `{src}` to `{dst}`: same-width int-to-int "
                    f"conversion keeps the bits, use `reinterpret_as` instead",
                )
                err.add("error", f"this is `{src}`", wam_self.loc)
                raise err
            if w_src_dtype in SIMD_FLOAT_DTYPES:
                # the only same-width float -> float pair is the identity,
                # handled above, so here T is an int: float -> int is not
                # provided yet (a C cast is UB for NaN and out-of-range)
                err = SPyError(
                    "W_TypeError",
                    f"cannot cast `{src}` to `{dst}`: "
                    f"float-to-int conversion is not supported yet",
                )
                err.add("error", f"this is `{src}`", wam_self.loc)
                raise err
            # what remains is int -> float of the same lane width: exactly the
            # accepted pairs i32/u32 -> f32 and i64/u64 -> f64

        SIMD_SRC = Annotated[W_Simd, w_simdtype]
        SIMD_DST = Annotated[W_Simd, w_dst_simdtype]
        irtag = IRTag("simd.convert")

        @vm.register_builtin_func(
            w_simdtype.fqn, "convert_to", [w_T.fqn], irtag=irtag, is_pure=True
        )
        def w_convert(vm: "SPyVM", w_v: SIMD_SRC) -> SIMD_DST:
            if w_T is w_src_dtype:
                return w_v
            # int -> float, round-to-nearest-even like the scalar conversions
            # and like C: W_F32(int) rounds once to the nearest f32 (also for
            # ints > 2**53), W_F64(int) is float(int)
            dst_ctor: Any = w_T.pyclass
            lanes_w = [dst_ctor(int(w_lane.value)) for w_lane in w_v.lanes_w]  # type: ignore
            return W_Simd(w_dst_simdtype, lanes_w)

        return W_OpSpec(w_convert, [wam_self])


# ===== arithmetic, comparison, select and reductions =====

# (C operator, Python implementation used by the interpreter)
_BINOPS: dict[str, tuple[str, Any]] = {
    "add": ("+", operator.add),
    "sub": ("-", operator.sub),
    "mul": ("*", operator.mul),
    "div": ("/", ieee754_float_div),
    # integer only; the shifts are special-cased in _simd_binop_meta
    "and": ("&", operator.and_),
    "or": ("|", operator.or_),
    "xor": ("^", operator.xor),
    "lshift": ("<<", None),
    "rshift": (">>", None),
}

_INT_ONLY_BINOPS = frozenset({"and", "or", "xor", "lshift", "rshift"})

_CMPS: dict[str, tuple[str, Any]] = {
    "eq": ("==", operator.eq),
    "ne": ("!=", operator.ne),
    "lt": ("<", operator.lt),
    "le": ("<=", operator.le),
    "gt": (">", operator.gt),
    "ge": (">=", operator.ge),
}


def _lane_to_bits(w_lane: W_Object, w_dtype: W_Type) -> int:
    """
    Bit pattern of a lane as an unsigned int.
    """
    lane = w_lane.value  # type: ignore
    if w_dtype is B.w_f32:
        return struct.unpack("<I", struct.pack("<f", lane))[0]
    if w_dtype is B.w_f64:
        return struct.unpack("<Q", struct.pack("<d", lane))[0]
    nbits = sizeof(w_dtype) * 8
    return int(lane) & ((1 << nbits) - 1)


def _lane_from_bits(bits: int, w_dtype: W_Type) -> W_Object:
    """
    Lane with the given bit pattern. For int dtypes, fixedint wraps the value,
    which gives the two's complement reading of the bits for signed types.
    """
    if w_dtype is B.w_f32:
        return w_dtype.pyclass(struct.unpack("<f", struct.pack("<I", bits))[0])  # type: ignore
    if w_dtype is B.w_f64:
        return w_dtype.pyclass(struct.unpack("<d", struct.pack("<Q", bits))[0])  # type: ignore
    return w_dtype.pyclass(bits)  # type: ignore


def get_mask_simdtype(vm: "SPyVM", w_simdtype: W_SimdType) -> W_SimdType:
    """
    The type of the mask returned by comparing two `w_simdtype` vectors,
    e.g. `SIMD[f32, 4]` -> `SIMD[i32, 4]`.
    """
    w_mask_dtype = SIMD_MASK_DTYPE[w_simdtype.w_dtype]
    w_mask_simdtype = vm.fast_call(
        SIMD.w_SIMD, [w_mask_dtype, W_I32(w_simdtype.length)]
    )
    assert isinstance(w_mask_simdtype, W_SimdType)
    return w_mask_simdtype


def _is_valid_mask(w_mask_t: W_SimdType, w_op_t: W_SimdType) -> bool:
    """
    A mask for `select` is an integer vector with the same length and the same
    lane width as the operands.
    """
    return (
        w_mask_t.length == w_op_t.length
        and w_mask_t.w_dtype in SIMD_INT_DTYPES
        and sizeof(w_mask_t.w_dtype) == sizeof(w_op_t.w_dtype)
    )


def _invalid_mask_error(
    vm: "SPyVM", wam_mask: W_MetaArg, w_mask_t: W_SimdType, w_op_t: W_SimdType
) -> SPyError:
    length = w_op_t.length
    nbytes = sizeof(w_op_t.w_dtype)
    example = get_mask_simdtype(vm, w_op_t).fqn.human_name(vm)
    got = w_mask_t.fqn.human_name(vm)
    err = SPyError("W_TypeError", "invalid mask for `select`")
    err.add(
        "error",
        f"expected an integer SIMD with length {length} and {nbytes}-byte lanes "
        f"(e.g. `{example}`), got `{got}`",
        loc=wam_mask.loc,
    )
    return err


def _make_shift(dunder: str, nbits: int) -> Any:
    """
    Lanewise shift for the interpreter. Like in C, the shift count must be in
    `[0, nbits)`: C does not check it (undefined behavior), the interpreter
    raises. `>>` is arithmetic for signed lanes; `<<` wraps.
    """

    def shift(x: Any, n: Any) -> int:
        n = int(n)
        if not (0 <= n < nbits):
            raise SPyError(
                "W_ValueError", f"SIMD shift count must be in [0, {nbits}), got {n}"
            )
        return int(x) << n if dunder == "lshift" else int(x) >> n

    return shift


def _simd_binop_meta(vm: "SPyVM", wam_self: W_MetaArg, dunder: str) -> W_OpSpec:
    w_simdtype = wam_self.w_static_T
    assert isinstance(w_simdtype, W_SimdType)
    w_dtype = w_simdtype.w_dtype
    c_op, op_py = _BINOPS[dunder]
    if dunder == "div" and w_dtype not in SIMD_FLOAT_DTYPES:
        return W_OpSpec.NULL
    if dunder in _INT_ONLY_BINOPS and w_dtype not in SIMD_INT_DTYPES:
        return W_OpSpec.NULL
    if dunder in ("lshift", "rshift"):
        op_py = _make_shift(dunder, sizeof(w_dtype) * 8)
    lane_ctor: Any = w_dtype.pyclass
    SIMD_T = Annotated[W_Simd, w_simdtype]

    @vm.register_builtin_func(
        w_simdtype.fqn, f"__{dunder}__", irtag=IRTag("simd.binop", op=c_op)
    )
    def w_binop(vm: "SPyVM", w_a: SIMD_T, w_b: SIMD_T) -> SIMD_T:
        lanes_w = [
            lane_ctor(op_py(x.value, y.value)) for x, y in zip(w_a.lanes_w, w_b.lanes_w)
        ]
        return W_Simd(w_simdtype, lanes_w)

    return W_OpSpec(w_binop)


def _simd_cmp_meta(vm: "SPyVM", wam_self: W_MetaArg, dunder: str) -> W_OpSpec:
    w_simdtype = wam_self.w_static_T
    assert isinstance(w_simdtype, W_SimdType)
    w_mask_simdtype = get_mask_simdtype(vm, w_simdtype)
    mask_ctor: Any = w_mask_simdtype.w_dtype.pyclass
    c_op, cmp_py = _CMPS[dunder]
    SIMD_T = Annotated[W_Simd, w_simdtype]
    MASK_T = Annotated[W_Simd, w_mask_simdtype]

    @vm.register_builtin_func(
        w_simdtype.fqn, f"__{dunder}__", irtag=IRTag("simd.cmp", op=c_op)
    )
    def w_cmp(vm: "SPyVM", w_a: SIMD_T, w_b: SIMD_T) -> MASK_T:
        lanes_w = [
            mask_ctor(-1 if cmp_py(x.value, y.value) else 0)
            for x, y in zip(w_a.lanes_w, w_b.lanes_w)
        ]
        return W_Simd(w_mask_simdtype, lanes_w)

    return W_OpSpec(w_cmp)


# ===== horizontal reductions =====

# Fold functions on raw lane values. min/max follow Python's semantics, so a
# NaN lane never wins the reduction unless it is lane 0.
_REDUCE_FUNCS: dict[str, Any] = {
    "add": operator.add,
    "mul": operator.mul,
    "min": min,
    "max": max,
}


def _reduce_no_args_check(
    vm: "SPyVM", wam_self: W_MetaArg, name: str, args_wam: Sequence[W_MetaArg]
) -> None:
    if args_wam:
        w_simdtype = wam_self.w_static_T
        assert isinstance(w_simdtype, W_SimdType)
        t = w_simdtype.fqn.human_name(vm)
        err = SPyError(
            "W_TypeError",
            f"`{t}.{name}()` takes no arguments, got {len(args_wam)}",
        )
        err.add("error", f"this is `{t}`", wam_self.loc)
        raise err


def _simd_reduce_meta(
    vm: "SPyVM", wam_self: W_MetaArg, op: str, args_wam: Sequence[W_MetaArg]
) -> W_OpSpec:
    """
    v.reduce_add() etc.: a left-to-right fold over the lanes, starting from
    lane 0. Integer arithmetic wraps; float arithmetic is rounded to the lane
    dtype at each step, so that the interpreter and the C backend are
    bit-identical.
    """
    w_simdtype = wam_self.w_static_T
    assert isinstance(w_simdtype, W_SimdType)
    _reduce_no_args_check(vm, wam_self, f"reduce_{op}", args_wam)
    w_dtype = w_simdtype.w_dtype
    lane_ctor: Any = w_dtype.pyclass
    fold = _REDUCE_FUNCS[op]
    SIMD_T = Annotated[W_Simd, w_simdtype]
    T = Annotated[W_Object, w_dtype]
    irtag = IRTag("simd.reduce", op=op)

    @vm.register_builtin_func(w_simdtype.fqn, f"reduce_{op}", irtag=irtag)
    def w_reduce(vm: "SPyVM", w_v: SIMD_T) -> T:
        w_acc = w_v.lanes_w[0]
        for w_lane in w_v.lanes_w[1:]:
            w_acc = lane_ctor(fold(w_acc.value, w_lane.value))
        return w_acc

    return W_OpSpec(w_reduce, [wam_self])


def _simd_anyall_meta(
    vm: "SPyVM", wam_self: W_MetaArg, op: str, args_wam: Sequence[W_MetaArg]
) -> W_OpSpec:
    """
    v.any() / v.all(): True if at least one / every lane is non-zero.
    """
    w_simdtype = wam_self.w_static_T
    assert isinstance(w_simdtype, W_SimdType)
    _reduce_no_args_check(vm, wam_self, op, args_wam)
    SIMD_T = Annotated[W_Simd, w_simdtype]
    irtag = IRTag("simd.anyall", op=op)

    @vm.register_builtin_func(w_simdtype.fqn, op, irtag=irtag)
    def w_anyall(vm: "SPyVM", w_v: SIMD_T) -> W_Bool:
        if op == "any":
            res = any(w_lane.value != 0 for w_lane in w_v.lanes_w)
        else:
            res = all(w_lane.value != 0 for w_lane in w_v.lanes_w)
        return B.w_True if res else B.w_False

    return W_OpSpec(w_anyall, [wam_self])


@SIMD.builtin_func(color="blue", kind="generic")
def w_SIMD(vm: "SPyVM", w_dtype: W_Type, w_length: W_I32) -> W_Dynamic:
    """
    The `SIMD` generic type constructor.

    Validation (blue-time):

      * `length` must be a positive power of two
      * `dtype` must be one of i8, u8, i32, u32, f32, i64, u64, f64
    """
    length = int(vm.unwrap_i32(w_length))

    if length <= 0:
        raise SPyError(
            "W_TypeError", f"SIMD length must be a positive power of two, got {length}"
        )
    if length & (length - 1) != 0:
        raise SPyError(
            "W_TypeError", f"SIMD length must be a power of two, got {length}"
        )

    if w_dtype not in SIMD_DTYPES:
        t = w_dtype.fqn.human_name(vm)
        raise SPyError(
            "W_TypeError",
            f"SIMD element type must be a numeric primitive, got `{t}`",
        )

    vm.fqn_human_aliases[FQN("_simd::SIMD")] = FQN("SIMD")
    fqn = FQN("_simd::SIMD").with_qualifiers([w_dtype.fqn, str(length)])

    w_simdtype = W_SimdType.from_pyclass(fqn, W_Simd)
    w_simdtype.w_dtype = w_dtype
    w_simdtype.w_length = w_length
    w_simdtype.length = length
    vm.make_fqn_const(w_simdtype)

    # the applevel signature is this:
    #     def __make__(v1: T, v2: T, ..., vN: T) -> SIMD[T, N]
    #
    # but the interp-level signature uses varargs for convenience, so we must
    # compute w_functype explicitly.  See test_builtin::test_explicit_functype.
    params = [FuncParam(w_dtype, "simple") for _ in range(length)]
    w_functype = W_FuncType.new(params, w_simdtype)

    @vm.register_builtin_func(
        w_simdtype.fqn,
        "__make__",
        irtag=IRTag("simd.make"),
        w_functype=w_functype,
        is_pure=True,
    )
    def w_make(vm: "SPyVM", *args_w: W_Object) -> W_Simd:
        assert len(args_w) == length
        return W_Simd(w_simdtype, list(args_w))

    return w_simdtype


# ===== elementwise functions: simd.min, simd.abs, simd.sqrt, ... =====
#
# The lane functions below mirror C (clang's `__builtin_elementwise_*`), not
# Python: no exception on NaN/inf/negative sqrt, NaN lanes are ignored by
# min/max, signed zeros are kept by the rounding functions.


def _c_fmin(x: Any, y: Any) -> Any:
    # fmin semantics: the non-NaN operand wins, in either argument order
    if x != x:
        return y
    if y != y:
        return x
    return x if x <= y else y


def _c_fmax(x: Any, y: Any) -> Any:
    if x != x:
        return y
    if y != y:
        return x
    return x if x >= y else y


def _c_sqrt(x: float) -> float:
    if x != x or x == math.inf or x == 0.0:
        return x
    if x < 0.0:
        return math.nan
    return math.sqrt(x)


def _c_integral(fn: Any) -> Any:
    """
    Wrap a Python function float -> int into a C-like float -> float: NaN and
    inf pass through, and the result keeps the sign of the argument (so that
    e.g. `ceil(-0.5)` is `-0.0`).
    """

    def impl(x: float) -> float:
        if x != x or x in (math.inf, -math.inf):
            return x
        return math.copysign(float(fn(x)), x)

    return impl


def _c_fma(x: float, y: float, z: float) -> float:
    """
    `fma` on f64 like in C: invalid operations (`fma(inf, 0, 1)`) give NaN and
    overflow gives inf, where Python raises ValueError and OverflowError.
    """
    try:
        return math.fma(x, y, z)
    except ValueError:
        return math.nan
    except OverflowError:
        p = x * y  # inf if the product overflows, in which case it sets the sign
        return math.copysign(math.inf, p if p in (math.inf, -math.inf) else z)


# fn -> (arity, kind of accepted dtypes, python implementation on raw lanes)
_ELEMENTWISE: dict[str, tuple[int, str, Any]] = {
    "min": (2, "any", None),  # picks fmin or the builtin min depending on dtype
    "max": (2, "any", None),
    "abs": (1, "signed", abs),
    "sqrt": (1, "float", _c_sqrt),
    "floor": (1, "float", _c_integral(math.floor)),
    "ceil": (1, "float", _c_integral(math.ceil)),
    "trunc": (1, "float", _c_integral(math.trunc)),
    # Python's round() on a float is half-to-even, like C's roundeven
    "round": (1, "float", _c_integral(round)),
    # f32 lanes do not use this function, see `w_ternary`
    "fma": (3, "float", _c_fma),
}

# `round` is half-to-even, which clang calls `roundeven`
_ELEMENTWISE_C_NAME = {"round": "roundeven"}

_ELEMENTWISE_EXPECTED = {
    "any": "a SIMD vector",
    "signed": "a SIMD vector of signed ints or floats",
    "float": "a SIMD vector of floats",
}


def _elementwise_dtype_ok(kind: str, w_dtype: W_Type) -> bool:
    if kind == "any":
        return True
    if kind == "float":
        return w_dtype in SIMD_FLOAT_DTYPES
    assert kind == "signed"
    return w_dtype in SIMD_FLOAT_DTYPES or w_dtype in (B.w_i8, B.w_i32, B.w_i64)


def _elementwise_error(
    vm: "SPyVM", fname: str, kind: str, wams: Sequence[W_MetaArg], got: str, loc: Any
) -> SPyError:
    err = SPyError("W_TypeError", f"invalid argument for `simd.{fname}`")
    expected = _ELEMENTWISE_EXPECTED[kind]
    if len(wams) > 1:
        expected += ", all of the same type"
    err.add("error", f"expected {expected}, got {got}", loc=loc)
    return err


def _float_lane(w_x: W_Object) -> Any:
    return float(w_x.value)  # type: ignore


def _int_lane(w_x: W_Object) -> Any:
    return w_x.value  # type: ignore


def _simd_elementwise_meta(
    vm: "SPyVM", fname: str, wams: Sequence[W_MetaArg]
) -> W_OpSpec:
    arity, kind, lane_fn = _ELEMENTWISE[fname]
    if len(wams) != arity:
        err = SPyError(
            "W_TypeError", f"`simd.{fname}` takes {arity} argument(s), got {len(wams)}"
        )
        if wams:
            err.add("error", "called here", loc=wams[0].loc)
        raise err

    # all the arguments must be SIMD vectors of the same type
    types = [wam.w_static_T for wam in wams]
    for wam, w_T in zip(wams, types):
        if not isinstance(w_T, W_SimdType):
            raise _elementwise_error(
                vm, fname, kind, wams, f"`{w_T.fqn.human_name(vm)}`", wam.loc
            )
    w_simdtype = types[0]
    assert isinstance(w_simdtype, W_SimdType)
    for wam, w_T in zip(wams, types):
        if w_T is not w_simdtype:
            assert isinstance(w_T, W_SimdType)
            got = ", ".join(f"`{t.fqn.human_name(vm)}`" for t in types)  # type: ignore
            raise _elementwise_error(vm, fname, kind, wams, got, wam.loc)
    w_dtype = w_simdtype.w_dtype
    if not _elementwise_dtype_ok(kind, w_dtype):
        got = f"`{w_simdtype.fqn.human_name(vm)}`"
        raise _elementwise_error(vm, fname, kind, wams, got, wams[0].loc)

    lane_ctor: Any = w_dtype.pyclass
    is_float = w_dtype in SIMD_FLOAT_DTYPES
    if fname in ("min", "max"):
        if is_float:
            lane_fn = _c_fmin if fname == "min" else _c_fmax
        else:
            lane_fn = min if fname == "min" else max
    c_fn = _ELEMENTWISE_C_NAME.get(fname, fname)
    irtag = IRTag("simd.elementwise", fn=c_fn)
    SIMD_T = Annotated[W_Simd, w_simdtype]
    fqn_name = f"elementwise_{fname}"

    # the lane constructor wraps ints (e.g. abs(i8(-128)) == -128) and rounds
    # f32 results
    lane = _float_lane if is_float else _int_lane

    if arity == 1:

        @vm.register_builtin_func(w_simdtype.fqn, fqn_name, irtag=irtag)
        def w_unary(vm: "SPyVM", w_a: SIMD_T) -> SIMD_T:
            lanes_w = [lane_ctor(lane_fn(lane(x))) for x in w_a.lanes_w]
            return W_Simd(w_simdtype, lanes_w)

        return W_OpSpec(w_unary)

    if arity == 2:

        @vm.register_builtin_func(w_simdtype.fqn, fqn_name, irtag=irtag)
        def w_binary(vm: "SPyVM", w_a: SIMD_T, w_b: SIMD_T) -> SIMD_T:
            lanes_w = [
                lane_ctor(lane_fn(lane(x), lane(y)))
                for x, y in zip(w_a.lanes_w, w_b.lanes_w)
            ]
            return W_Simd(w_simdtype, lanes_w)

        return W_OpSpec(w_binary)

    # The only function with three arguments is `fma`
    assert fname == "fma"
    is_f32 = w_dtype is B.w_f32

    @vm.register_builtin_func(w_simdtype.fqn, fqn_name, irtag=irtag)
    def w_ternary(vm: "SPyVM", w_a: SIMD_T, w_b: SIMD_T, w_c: SIMD_T) -> SIMD_T:
        lanes_w = []
        for x, y, z in zip(w_a.lanes_w, w_b.lanes_w, w_c.lanes_w):
            if is_f32:
                # Not "f64 then round to f32": that rounds twice, which can
                # differ from `fmaf`. We call the very same C function.
                res = vm.ll.call("spy_math$f32_fma", x.value, y.value, z.value)
            else:
                res = lane_fn(lane(x), lane(y), lane(z))
            lanes_w.append(lane_ctor(res))
        return W_Simd(w_simdtype, lanes_w)

    return W_OpSpec(w_ternary)


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_min(vm: "SPyVM", wam_a: W_MetaArg, wam_b: W_MetaArg) -> W_OpSpec:
    return _simd_elementwise_meta(vm, "min", [wam_a, wam_b])


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_max(vm: "SPyVM", wam_a: W_MetaArg, wam_b: W_MetaArg) -> W_OpSpec:
    return _simd_elementwise_meta(vm, "max", [wam_a, wam_b])


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_fma(
    vm: "SPyVM", wam_a: W_MetaArg, wam_b: W_MetaArg, wam_c: W_MetaArg
) -> W_OpSpec:
    return _simd_elementwise_meta(vm, "fma", [wam_a, wam_b, wam_c])


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_abs(vm: "SPyVM", wam_x: W_MetaArg) -> W_OpSpec:
    return _simd_elementwise_meta(vm, "abs", [wam_x])


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_sqrt(vm: "SPyVM", wam_x: W_MetaArg) -> W_OpSpec:
    return _simd_elementwise_meta(vm, "sqrt", [wam_x])


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_floor(vm: "SPyVM", wam_x: W_MetaArg) -> W_OpSpec:
    return _simd_elementwise_meta(vm, "floor", [wam_x])


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_ceil(vm: "SPyVM", wam_x: W_MetaArg) -> W_OpSpec:
    return _simd_elementwise_meta(vm, "ceil", [wam_x])


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_trunc(vm: "SPyVM", wam_x: W_MetaArg) -> W_OpSpec:
    return _simd_elementwise_meta(vm, "trunc", [wam_x])


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_round(vm: "SPyVM", wam_x: W_MetaArg) -> W_OpSpec:
    return _simd_elementwise_meta(vm, "round", [wam_x])


# ===== lanewise functions: simd.ldexp =====
#
# The `simd.lanewise` functions call the scalar libm function on every lane (there
# is no vector builtin). They mirror C like the elementwise functions: no exception
# on overflow.


def _c_ldexp(x: float, e: int) -> float:
    """
    `ldexp` like in C: overflow gives inf (Python raises OverflowError) and
    underflow gives a zero with the sign of `x`.
    """
    if x != x or x == 0.0 or x in (math.inf, -math.inf):
        return x
    try:
        return math.ldexp(x, e)
    except OverflowError:
        return math.copysign(math.inf, x)


def _ldexp_error(vm: "SPyVM", expected: str, w_T: W_Type, wam: W_MetaArg) -> SPyError:
    err = SPyError("W_TypeError", "invalid argument for `simd.ldexp`")
    err.add(
        "error", f"expected {expected}, got `{w_T.fqn.human_name(vm)}`", loc=wam.loc
    )
    return err


@SIMD.builtin_func(color="blue", kind="metafunc")
def w_ldexp(vm: "SPyVM", wam_x: W_MetaArg, wam_e: W_MetaArg) -> W_OpSpec:
    # x: a vector of floats
    w_xt = wam_x.w_static_T
    if not (isinstance(w_xt, W_SimdType) and w_xt.w_dtype in SIMD_FLOAT_DTYPES):
        raise _ldexp_error(vm, "a SIMD vector of floats", w_xt, wam_x)

    # e: the exponents, ints with the same lane width and length as x
    # (i32 for f32, i64 for f64)
    w_expected_et = get_mask_simdtype(vm, w_xt)
    w_et = wam_e.w_static_T
    if not (
        isinstance(w_et, W_SimdType)
        and w_et.w_dtype is w_expected_et.w_dtype
        and w_et.length == w_expected_et.length
    ):
        expected = f"`{w_expected_et.fqn.human_name(vm)}` for the exponents"
        raise _ldexp_error(vm, expected, w_et, wam_e)

    lane_ctor: Any = w_xt.w_dtype.pyclass  # rounds f32 results
    irtag = IRTag("simd.lanewise", fn="ldexp")
    X_T = Annotated[W_Simd, w_xt]
    E_T = Annotated[W_Simd, w_et]

    @vm.register_builtin_func(w_xt.fqn, "lanewise_ldexp", irtag=irtag)
    def w_ldexp_impl(vm: "SPyVM", w_x: X_T, w_e: E_T) -> X_T:
        # for f32 the result is computed in f64: x is exact there, so rounding
        # once to f32 gives the same result as `ldexpf`
        lanes_w = [
            lane_ctor(_c_ldexp(float(x.value), int(e.value)))  # type: ignore
            for x, e in zip(w_x.lanes_w, w_e.lanes_w)
        ]
        return W_Simd(w_xt, lanes_w)

    return W_OpSpec(w_ldexp_impl)


# ===== lanewise functions: sin, cos, tan, ... =====
#
# Same irtag as ldexp (`simd.lanewise`): in C, a loop over libm's `sinf`/`sin`...
# The edge cases mirror C, not Python: no exception, NaN for a domain error
# (`sin(inf)`, `asin(2)`, `log(-1)`), `-inf` for `log(0)`, `inf` on overflow.
# This differs on purpose from the scalar `math` functions, see simd.h.


def _c_libm(fn: Any, *, at_zero: float | None = None) -> Any:
    """
    Wrap a function of Python's `math` into the C one: Python raises ValueError
    (domain error) or OverflowError where C returns NaN or inf.
    """

    def impl(x: float) -> float:
        if at_zero is not None and x == 0.0:  # also -0.0
            return at_zero
        try:
            return fn(x)  # type: ignore[no-any-return]
        except ValueError:
            return math.nan
        except OverflowError:
            return math.inf

    return impl


# fn -> implementation on f64 lanes. The f32 lanes call libspy's `spy_math$f32_<fn>`
_LANEWISE_UNARY: dict[str, Any] = {
    "sin": _c_libm(math.sin),
    "cos": _c_libm(math.cos),
    "tan": _c_libm(math.tan),
    "asin": _c_libm(math.asin),
    "acos": _c_libm(math.acos),
    "atan": _c_libm(math.atan),
    "exp": _c_libm(math.exp),
    "log": _c_libm(math.log, at_zero=-math.inf),
    "log10": _c_libm(math.log10, at_zero=-math.inf),
}


def _simd_lanewise_unary_meta(vm: "SPyVM", fname: str, wam_x: W_MetaArg) -> W_OpSpec:
    w_xt = wam_x.w_static_T
    if not (isinstance(w_xt, W_SimdType) and w_xt.w_dtype in SIMD_FLOAT_DTYPES):
        got = f"`{w_xt.fqn.human_name(vm)}`"
        raise _elementwise_error(vm, fname, "float", [wam_x], got, wam_x.loc)

    lane_ctor: Any = w_xt.w_dtype.pyclass
    is_f32 = w_xt.w_dtype is B.w_f32
    f64_fn = _LANEWISE_UNARY[fname]
    irtag = IRTag("simd.lanewise", fn=fname)
    X_T = Annotated[W_Simd, w_xt]

    @vm.register_builtin_func(w_xt.fqn, f"lanewise_{fname}", irtag=irtag)
    def w_impl(vm: "SPyVM", w_x: X_T) -> X_T:
        if is_f32:
            # Not "f64 then round to f32": `sinf` and co are not correctly
            # rounded, so that could differ from C by an ulp. We call the very
            # same C function.
            c_name = f"spy_math$f32_{fname}"
            lanes_w = [lane_ctor(vm.ll.call(c_name, x.value)) for x in w_x.lanes_w]
        else:
            lanes_w = [lane_ctor(f64_fn(float(x.value))) for x in w_x.lanes_w]
        return W_Simd(w_xt, lanes_w)

    return W_OpSpec(w_impl)


def _make_lanewise_unary(fname: str) -> None:
    def w_func(vm: "SPyVM", wam_x: W_MetaArg) -> W_OpSpec:
        return _simd_lanewise_unary_meta(vm, fname, wam_x)

    w_func.__name__ = f"w_{fname}"
    SIMD.builtin_func(color="blue", kind="metafunc")(w_func)


for _fname in _LANEWISE_UNARY:
    _make_lanewise_unary(_fname)
