from typing import TYPE_CHECKING

from spy.errors import SPyError
from spy.vm.builtin import builtin_method
from spy.vm.object import W_Object
from spy.vm.primitive import W_I32, W_Bool
from spy.vm.registry import ModuleRegistry

if TYPE_CHECKING:
    from spy.vm.vm import SPyVM

TH = _TESTING_HELPERS = ModuleRegistry("_testing_helpers")


@TH.builtin_func
def w_raise_no_loc(vm: "SPyVM") -> None:
    "Raise a SPyError without specifying any loc"
    raise SPyError("W_ValueError", "this is some error")


@TH.builtin_type("SomeType")
class W_SomeType(W_Object):
    """
    An arbitrary type used by tests.

    Known tests using it:
      - test_if_while_assert_cond_type_mismatch (no implicit conversion to bool)
    """

    @builtin_method("__new__")
    @staticmethod
    def w_new(vm: "SPyVM") -> "W_SomeType":
        return W_SomeType()


@TH.builtin_type("DummyIterator")
class W_DummyIterator(W_Object):
    @builtin_method("__continue_iteration__")
    @staticmethod
    def w_continue_iteration(vm: "SPyVM", w_self: "W_DummyIterator") -> W_Bool:
        return vm.wrap(False)

    @builtin_method("__item__")
    @staticmethod
    def w_item(vm: "SPyVM", w_self: "W_DummyIterator") -> W_I32:
        return vm.wrap(0)

    @builtin_method("__next__")
    @staticmethod
    def w_next(vm: "SPyVM", w_self: "W_DummyIterator") -> "W_DummyIterator":
        return w_self


@TH.builtin_type("Dummy")
class W_Dummy(W_Object):
    """
    Mostly used by pretty-print tests in test_doppler.py
    """

    @builtin_method("__new__")
    @staticmethod
    def w_new(vm: "SPyVM") -> "W_Dummy":
        return W_Dummy()

    @builtin_method("__add__")
    @staticmethod
    def w_add(vm: "SPyVM", w_self: "W_Dummy", w_other: "W_Dummy") -> "W_Dummy":
        return W_Dummy()

    @builtin_method("__eq__")
    @staticmethod
    def w_eq(vm: "SPyVM", w_self: "W_Dummy", w_other: "W_Dummy") -> W_Bool:
        return vm.wrap(True)

    @builtin_method("__neg__")
    @staticmethod
    def w_neg(vm: "SPyVM", w_self: "W_Dummy") -> "W_Dummy":
        return W_Dummy()

    @builtin_method("__getitem__")
    @staticmethod
    def w_getitem(vm: "SPyVM", w_self: "W_Dummy", w_i: W_I32) -> W_I32:
        return w_i

    @builtin_method("__setitem__")
    @staticmethod
    def w_setitem(vm: "SPyVM", w_self: "W_Dummy", w_i: W_I32, w_v: W_I32) -> None:
        pass

    @builtin_method("get")
    @staticmethod
    def w_get(vm: "SPyVM", w_self: "W_Dummy", w_i: W_I32) -> W_I32:
        return w_i

    @builtin_method("repeat")
    @staticmethod
    def w_repeat(vm: "SPyVM", w_self: "W_Dummy", w_n: W_I32) -> "W_Dummy":
        return w_self

    @builtin_method("__fastiter__")
    @staticmethod
    def w_fastiter(vm: "SPyVM", w_self: "W_Dummy") -> W_DummyIterator:
        return W_DummyIterator()
