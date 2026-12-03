from typing import TYPE_CHECKING, cast

from spy.errors import SPyError
from spy.fqn import FQN
from spy.vm.builtin import builtin_method, builtin_staticmethod
from spy.vm.function import W_Func
from spy.vm.modules.__spy__ import SPY
from spy.vm.object import W_Object, W_Type
from spy.vm.opspec import W_MetaArg, W_OpSpec
from spy.vm.primitive import W_Dynamic

if TYPE_CHECKING:
    from spy.vm.vm import SPyVM


@SPY.builtin_type("unroll_iterator")
class W_UnrollIterator(W_Object):
    """
    The result of unroll().

    Internally, it contains a list of getters.
    """

    getters_w: list[W_Func]

    def __init__(self, getters_w: list[W_Func]) -> None:
        self.getters_w = getters_w

    def __repr__(self) -> str:
        return f"W_UnrollIterator({self.getters_w})"

    @builtin_method("__new__")
    @staticmethod
    def w_new(vm: "SPyVM", w_getters: W_Dynamic) -> "W_UnrollIterator":
        getters_w = vm.unpack_iterable_w(w_getters)
        if not all(isinstance(w_getter, W_Func) for w_getter in getters_w):
            raise SPyError(
                "W_TypeError", "`unroll_iterator` expects an iterable of functions"
            )
        return W_UnrollIterator(cast(list[W_Func], getters_w))

    @builtin_method("__fastiter__", color="blue", kind="metafunc")
    @staticmethod
    def w_FASTITER(vm: "SPyVM", wam_self: W_MetaArg) -> W_OpSpec:
        # make sure that this gives a proper error:
        #     x = unroll(seq)
        #     for i in x: ...
        err = SPyError(
            "W_TypeError", "`unroll_iterator` does not support plain iteration"
        )
        err.add("error", "this is an `unroll_iterator`", wam_self.loc)
        err.add("note", "hint: use `for i in unroll(seq)`", wam_self.loc)
        raise err

    @builtin_staticmethod("from_items")
    @staticmethod
    def w_from_items(
        vm: "SPyVM", w_S: W_Type, w_items: W_Dynamic
    ) -> "W_UnrollIterator":
        """
        Create an unroll_iterator from a concrete list of items.
        """
        vm.import_("_unroll")
        w_const_getter = vm.lookup_global(FQN("_unroll::const_getter"))
        assert isinstance(w_const_getter, W_Func)

        getters_w: list[W_Func] = []
        for w_item in vm.unpack_iterable_w(w_items):
            w_getter = vm.fast_call(w_const_getter, [w_S, w_item])
            assert isinstance(w_getter, W_Func)
            getters_w.append(w_getter)
        return W_UnrollIterator(getters_w)
