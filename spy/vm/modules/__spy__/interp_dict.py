from typing import TYPE_CHECKING, Annotated, Any, Generic, Self, TypeVar

from spy.errors import SPyError
from spy.fqn import FQN
from spy.vm.b import OP, B
from spy.vm.builtin import builtin_method
from spy.vm.modules.__spy__ import SPY
from spy.vm.object import W_Object, W_Type
from spy.vm.opspec import W_MetaArg, W_OpSpec
from spy.vm.primitive import W_I32, W_Bool
from spy.vm.str import W_Str

if TYPE_CHECKING:
    from spy.vm.vm import SPyVM


@B.builtin_func(color="blue", kind="generic")
def w_make_interp_dict_type(vm: "SPyVM", w_K: W_Type, w_V: W_Type) -> W_Type:
    """
    Create a W_InterpDictType specialized K, V.
    """
    fqn = FQN("__spy__").join("interp_dict", [w_K.fqn, w_V.fqn])
    w_dictT = W_InterpDictType.from_types(fqn, w_K, w_V)
    w_dictT.register_push_function(vm)
    return w_dictT


@SPY.builtin_type("InterpDictIteratorType")
class W_InterpDictIteratorType(W_Type):
    """
    The type of the iterators over a specialized dict.
    """

    w_keyT: W_Type

    @classmethod
    def from_keytype(cls, w_keyT: W_Type) -> Self:
        fqn = FQN("__spy__").join("interp_dict_iterator", [w_keyT.fqn])
        w_T = cls.from_pyclass(fqn, W_InterpDictIterator)
        w_T.w_keyT = w_keyT
        return w_T


class W_InterpDictIterator(W_Object):
    """
    Iterator over the keys of a W_InterpDict. It works on a snapshot of the keys,
    taken when the iterator is created.
    """

    w_itertype: W_InterpDictIteratorType
    keys_w: list[W_Object]
    i: int

    def __init__(
        self,
        w_itertype: W_InterpDictIteratorType,
        keys_w: list[W_Object],
        i: int,
    ) -> None:
        self.w_itertype = w_itertype
        self.keys_w = keys_w
        self.i = i

    def __repr__(self) -> str:
        cls = self.__class__.__name__
        return f"{cls}({self.keys_w}, {self.i})"

    def spy_get_w_type(self, vm: "SPyVM") -> W_Type:
        return self.w_itertype

    @staticmethod
    def _get_itertype(wam_it: W_MetaArg) -> W_InterpDictIteratorType:
        w_itertype = wam_it.w_static_T
        assert isinstance(w_itertype, W_InterpDictIteratorType)
        return w_itertype

    @builtin_method("__continue_iteration__", color="blue", kind="metafunc")
    @staticmethod
    def w_CONTINUE_ITERATION(vm: "SPyVM", wam_it: W_MetaArg) -> W_OpSpec:
        w_itertype = W_InterpDictIterator._get_itertype(wam_it)
        ITER = Annotated[W_InterpDictIterator, w_itertype]

        @vm.register_builtin_func(w_itertype.fqn)
        def w_continue_iteration(vm: "SPyVM", w_it: ITER) -> W_Bool:
            return vm.wrap(w_it.i < len(w_it.keys_w))

        return W_OpSpec(w_continue_iteration)

    @builtin_method("__item__", color="blue", kind="metafunc")
    @staticmethod
    def w_ITEM(vm: "SPyVM", wam_it: W_MetaArg) -> W_OpSpec:
        w_itertype = W_InterpDictIterator._get_itertype(wam_it)
        ITER = Annotated[W_InterpDictIterator, w_itertype]
        K = Annotated[W_Object, w_itertype.w_keyT]

        @vm.register_builtin_func(w_itertype.fqn)
        def w_item(vm: "SPyVM", w_it: ITER) -> K:
            return w_it.keys_w[w_it.i]

        return W_OpSpec(w_item)

    @builtin_method("__next__", color="blue", kind="metafunc")
    @staticmethod
    def w_NEXT(vm: "SPyVM", wam_it: W_MetaArg) -> W_OpSpec:
        w_itertype = W_InterpDictIterator._get_itertype(wam_it)
        ITER = Annotated[W_InterpDictIterator, w_itertype]

        @vm.register_builtin_func(w_itertype.fqn)
        def w_next(vm: "SPyVM", w_it: ITER) -> ITER:
            return W_InterpDictIterator(w_itertype, w_it.keys_w, w_it.i + 1)

        return W_OpSpec(w_next)


@SPY.builtin_type("InterpDictType")
class W_InterpDictType(W_Type):
    """
    A specialized dict type.
    interp_dict[str, i32] -> W_InterpDictType(fqn, B.w_str, B.w_i32)
    """

    w_keyT: W_Type
    w_valueT: W_Type
    w_itertype: W_InterpDictIteratorType

    @classmethod
    def from_types(cls, fqn: FQN, w_keyT: W_Type, w_valueT: W_Type) -> Self:
        w_T = cls.from_pyclass(fqn, W_InterpDict)
        w_T.w_keyT = w_keyT
        w_T.w_valueT = w_valueT
        w_T.w_itertype = W_InterpDictIteratorType.from_keytype(w_keyT)
        return w_T

    def register_push_function(self, vm: "SPyVM") -> None:
        w_dictT = self
        w_K = w_dictT.w_keyT
        w_V = w_dictT.w_valueT
        DICT = Annotated[W_InterpDict, w_dictT]
        K = Annotated[W_Object, w_K]
        V = Annotated[W_Object, w_V]

        @vm.register_builtin_func(w_dictT.fqn)
        def w__push(vm: "SPyVM", w_dict: DICT, w_key: K, w_value: V) -> DICT:
            w_dict.setitem_w(vm, w_key, w_value)
            return w_dict


@SPY.builtin_type("MetaBaseInterpDict")
class W_MetaBaseInterpDict(W_Type):
    """
    This exists solely to be able to do interp_dict[K, V]
    """

    @builtin_method("__getitem__", color="blue", kind="metafunc")
    @staticmethod
    def w_GETITEM(
        vm: "SPyVM", wam_obj: W_MetaArg, wam_K: W_MetaArg, wam_V: W_MetaArg
    ) -> W_OpSpec:
        return W_OpSpec(w_make_interp_dict_type, [wam_K, wam_V])


@SPY.builtin_type("interp_dict", W_MetaClass=W_MetaBaseInterpDict)
class W_BaseInterpDict(W_Object):
    """
    The 'interp_dict' type.

    It's the base type for all interp dicts. In other words, `interp_dict[str, i32]`
    inherits from `interp_dict`.

    The specialized types are created by calling the builtin make_interp_dict_type:
    see its docstring for details.
    """

    def __init__(self, items_w: Any) -> None:
        raise Exception("You cannot instantiate W_BaseInterpDict, use W_InterpDict")


K = TypeVar("K", bound="W_Object")
V = TypeVar("V", bound="W_Object")


class W_InterpDict(W_BaseInterpDict, Generic[K, V]):
    """
    An instance of interp_dict.

    Internally it's implemented as an interp-level dict which maps `spy_key()` to tuples
    `(key, value)`
    """

    w_dictT: W_InterpDictType
    items_w: dict[Any, tuple[K, V]]

    def __init__(
        self,
        w_dictT: W_InterpDictType,
        items_w: dict[Any, tuple[W_Object, W_Object]],
    ) -> None:
        assert isinstance(w_dictT, W_InterpDictType)
        self.w_dictT = w_dictT
        self.items_w = items_w  # type: ignore

    def __repr__(self) -> str:
        cls = self.__class__.__name__
        K = self.w_dictT.w_keyT.fqn.debug_human_name
        V = self.w_dictT.w_valueT.fqn.debug_human_name
        return f"{cls}('{K}', '{V}', {self.items_w})"

    def spy_get_w_type(self, vm: "SPyVM") -> W_Type:
        return self.w_dictT

    def spy_unwrap(self, vm: "SPyVM") -> dict[Any, Any]:
        return {vm.unwrap(w_k): vm.unwrap(w_v) for w_k, w_v in self.items_w.values()}

    def setitem_w(self, vm: "SPyVM", w_key: W_Object, w_val: W_Object) -> None:
        """
        Interp-level `self[w_key] = w_val`
        """
        self.items_w[w_key.spy_key(vm)] = (w_key, w_val)  # type: ignore

    def getitem_w(self, vm: "SPyVM", w_key: W_Object) -> W_Object:
        """
        Interp-level `self[w_key]`.
        """
        key = w_key.spy_key(vm)
        if key not in self.items_w:
            raise SPyError("W_KeyError", "key not found")
        _, w_value = self.items_w[key]
        return w_value

    @staticmethod
    def _get_dicttype(wam_dict: W_MetaArg) -> W_InterpDictType:
        w_dictT = wam_dict.w_static_T
        if isinstance(w_dictT, W_InterpDictType):
            return w_dictT
        else:
            assert False, "FIXME: raise a nice error"

    @builtin_method("__new__", color="blue", kind="metafunc")
    @staticmethod
    def w_NEW(vm: "SPyVM", wam_T: W_MetaArg, *args_wam: W_MetaArg) -> W_OpSpec:
        w_dictT = wam_T.w_blueval
        assert isinstance(w_dictT, W_InterpDictType)
        w_K = w_dictT.w_keyT
        w_V = w_dictT.w_valueT
        DICT = Annotated[W_InterpDict, w_dictT]

        @vm.register_builtin_func(w_dictT.fqn)
        def w_new(vm: "SPyVM") -> DICT:
            return W_InterpDict(w_dictT, {})

        return W_OpSpec(w_new, [])

    @builtin_method("__convert_from__", color="blue", kind="metafunc")
    @staticmethod
    def w_CONVERT_TO(
        vm: "SPyVM",
        wam_expT: W_MetaArg,
        wam_gotT: W_MetaArg,
        wam_obj: W_MetaArg,
    ) -> W_OpSpec:
        w_expT = wam_expT.w_blueval
        w_gotT = wam_gotT.w_blueval
        assert isinstance(w_expT, W_Type)

        if w_gotT is SPY.w_EmptyDictType:
            DICT = Annotated[W_Object, w_expT]

            @vm.register_builtin_func(w_expT.fqn)
            def w_new_empty(vm: "SPyVM") -> DICT:
                return vm.call_w(w_expT, [])

            return W_OpSpec(w_new_empty, [])

        return W_OpSpec.NULL

    @builtin_method("__getitem__", color="blue", kind="metafunc")
    @staticmethod
    def w_GETITEM(vm: "SPyVM", wam_dict: W_MetaArg, wam_key: W_MetaArg) -> W_OpSpec:
        w_dictT = W_InterpDict._get_dicttype(wam_dict)
        w_K = w_dictT.w_keyT
        w_V = w_dictT.w_valueT
        DICT = Annotated[W_InterpDict, w_dictT]
        K = Annotated[W_Object, w_K]
        V = Annotated[W_Object, w_V]

        @vm.register_builtin_func(w_dictT.fqn)
        def w_getitem(vm: "SPyVM", w_dict: DICT, w_key: K) -> V:
            return w_dict.getitem_w(vm, w_key)

        return W_OpSpec(w_getitem)

    @builtin_method("__setitem__", color="blue", kind="metafunc")
    @staticmethod
    def w_SETITEM(
        vm: "SPyVM", wam_dict: W_MetaArg, wam_key: W_MetaArg, wam_val: W_MetaArg
    ) -> W_OpSpec:
        w_dictT = W_InterpDict._get_dicttype(wam_dict)
        w_K = w_dictT.w_keyT
        w_V = w_dictT.w_valueT
        DICT = Annotated[W_InterpDict, w_dictT]
        K = Annotated[W_Object, w_K]
        V = Annotated[W_Object, w_V]

        @vm.register_builtin_func(w_dictT.fqn)
        def w_setitem(vm: "SPyVM", w_dict: DICT, w_key: K, w_val: V) -> None:
            w_dict.setitem_w(vm, w_key, w_val)

        return W_OpSpec(w_setitem)

    @builtin_method("__fastiter__", color="blue", kind="metafunc")
    @staticmethod
    def w_FASTITER(vm: "SPyVM", wam_dict: W_MetaArg) -> W_OpSpec:
        w_dictT = W_InterpDict._get_dicttype(wam_dict)
        w_itertype = w_dictT.w_itertype
        DICT = Annotated[W_InterpDict, w_dictT]
        ITER = Annotated[W_InterpDictIterator, w_itertype]

        @vm.register_builtin_func(w_dictT.fqn)
        def w_fastiter(vm: "SPyVM", w_dict: DICT) -> ITER:
            keys_w = [w_k for w_k, _ in w_dict.items_w.values()]
            return W_InterpDictIterator(w_itertype, keys_w, 0)

        return W_OpSpec(w_fastiter)

    @builtin_method("__eq__", color="blue", kind="metafunc")
    @staticmethod
    def w_EQ(vm: "SPyVM", wam_l: W_MetaArg, wam_r: W_MetaArg) -> W_OpSpec:
        w_ltype = wam_l.w_static_T
        w_rtype = wam_r.w_static_T
        if w_ltype is not w_rtype:
            return W_OpSpec.NULL
        w_dictT = W_InterpDict._get_dicttype(wam_l)
        DICT = Annotated[W_InterpDict, w_dictT]

        @vm.register_builtin_func(w_dictT.fqn)
        def w_eq(vm: "SPyVM", w_d1: DICT, w_d2: DICT) -> W_Bool:
            items1_w = w_d1.items_w
            items2_w = w_d2.items_w
            if len(items1_w) != len(items2_w):
                return B.w_False
            for key, (w_k1, w_v1) in items1_w.items():
                if key not in items2_w:
                    return B.w_False
                w_k2, w_v2 = items2_w[key]
                if vm.is_False(vm.eq_w(w_v1, w_v2)):
                    return B.w_False
            return B.w_True

        return W_OpSpec(w_eq)

    @builtin_method("__len__", color="blue", kind="metafunc")
    @staticmethod
    def w_LEN(vm: "SPyVM", wam_dict: W_MetaArg) -> W_OpSpec:
        w_dictT = W_InterpDict._get_dicttype(wam_dict)
        DICT = Annotated[W_InterpDict, w_dictT]

        @vm.register_builtin_func(w_dictT.fqn)
        def w_len(vm: "SPyVM", w_dict: DICT) -> W_I32:
            return vm.wrap(len(w_dict.items_w))

        return W_OpSpec(w_len)

    def _repr(self, vm: "SPyVM") -> W_Str:
        if len(self.items_w) == 0:
            return vm.wrap("{}")

        parts = []
        for w_k, w_v in self.items_w.values():
            if self.w_dictT.w_keyT is B.w_str:
                k_str = vm.unwrap_str(w_k)
                k_repr = repr(k_str)
            else:
                k_repr = vm.unwrap_str(vm.str_w(w_k))

            if self.w_dictT.w_valueT is B.w_str:
                v_str = vm.unwrap_str(w_v)
                v_repr = repr(v_str)
            else:
                v_repr = vm.unwrap_str(vm.str_w(w_v))

            parts.append(f"{k_repr}: {v_repr}")
        return vm.wrap("{" + ", ".join(parts) + "}")

    @builtin_method("__str__", color="blue", kind="metafunc")
    @staticmethod
    def w_STR(vm: "SPyVM", wam_dict: W_MetaArg) -> W_OpSpec:
        w_dictT = W_InterpDict._get_dicttype(wam_dict)
        DICT = Annotated[W_InterpDict, w_dictT]

        @vm.register_builtin_func(w_dictT.fqn)
        def w_str(vm: "SPyVM", w_dict: DICT) -> W_Str:
            return w_dict._repr(vm)

        return W_OpSpec(w_str, [wam_dict])

    @builtin_method("__repr__", color="blue", kind="metafunc")
    @staticmethod
    def w_REPR(vm: "SPyVM", wam_dict: W_MetaArg) -> W_OpSpec:
        w_dictT = W_InterpDict._get_dicttype(wam_dict)
        DICT = Annotated[W_InterpDict, w_dictT]

        @vm.register_builtin_func(w_dictT.fqn)
        def w_repr(vm: "SPyVM", w_dict: DICT) -> W_Str:
            return w_dict._repr(vm)

        return W_OpSpec(w_repr, [wam_dict])

    @builtin_method("_push", color="blue", kind="metafunc")
    @staticmethod
    def w__PUSH(
        vm: "SPyVM", wam_dict: W_MetaArg, wam_key: W_MetaArg, wam_val: W_MetaArg
    ) -> W_OpSpec:
        w_dictT = W_InterpDict._get_dicttype(wam_dict)
        w_K = w_dictT.w_keyT
        w_V = w_dictT.w_valueT
        DICT = Annotated[W_InterpDict, w_dictT]
        K = Annotated[W_Object, w_K]
        V = Annotated[W_Object, w_V]

        @vm.register_builtin_func(w_dictT.fqn)
        def w_push(vm: "SPyVM", w_dict: DICT, w_key: K, w_val: V) -> DICT:
            w_dict.setitem_w(vm, w_key, w_val)
            return w_dict

        return W_OpSpec(w_push)
