import fixedint
import pytest

from spy.fqn import FQN
from spy.tests.support import expect_errors
from spy.vm.b import B
from spy.vm.builtin import builtin_type
from spy.vm.exc import W_Exception
from spy.vm.module import W_Module
from spy.vm.object import W_Object, W_Type
from spy.vm.opspec import W_MetaArg
from spy.vm.primitive import W_I32, W_Bool, W_NoneType
from spy.vm.str import W_Str
from spy.vm.vm import SPyVM


class TestVM:
    def test_W_Object(self):
        vm = SPyVM()
        w_obj = W_Object()
        assert repr(w_obj).startswith("<spy instance: type=object, id=")
        assert vm.dynamic_type(w_obj) is B.w_object

    def test_object_type_metaclass(self):
        # in the following, for each property of the SPy object model we also
        # show and test the corresponding property of the Python object model,
        # to make it clearer what it means
        vm = SPyVM()
        # the metaclass of <object> is <type>
        assert type(object) is type
        assert vm.dynamic_type(B.w_object) is B.w_type
        #
        # the metaclass of <type> is <type> itself
        assert type(type) is type
        assert vm.dynamic_type(B.w_type) is B.w_type
        #
        # <type> is a subclass of <object>
        assert type.__base__ is object
        assert B.w_type.w_base is B.w_object
        #
        # the base class of <object> is None
        assert object.__base__ is None
        assert B.w_object.w_base is B.w_None

    def test_dynamic(self):
        vm = SPyVM()
        assert B.w_dynamic.w_base is B.w_None
        assert vm.issubclass(B.w_object, B.w_dynamic)
        assert not vm.issubclass(B.w_dynamic, B.w_object)

    def test_W_Type_repr(self):
        vm = SPyVM()
        assert repr(B.w_object) == "<spy type 'object'>"
        assert repr(B.w_type) == "<spy type 'type'>"
        assert repr(B.w_dynamic) == "<spy type 'dynamic'>"
        #
        w_t = W_Type.declare(FQN("foo::t"))
        assert repr(w_t) == "<spy type 'foo::t' (fwdecl)>"

    def test_builtin_type_decorator(self):
        @builtin_type("test", "foo")
        class W_Foo(W_Object):
            pass

        assert isinstance(W_Foo._w, W_Type)
        assert W_Foo._w.fqn == FQN("test::foo")
        assert W_Foo._w.pyclass is W_Foo

    def test_w_base(self):
        @builtin_type("test", "A")
        class W_A(W_Object):
            pass

        @builtin_type("test", "B")
        class W_B(W_A):
            pass

        assert W_Object._w.w_base is B.w_None
        assert W_A._w.w_base is W_Object._w
        assert W_B._w.w_base is W_A._w

    def test_issubclass(self):
        @builtin_type("test", "A")
        class W_A(W_Object):
            pass

        @builtin_type("test", "B")
        class W_B(W_A):
            pass

        vm = SPyVM()
        w_a = W_A._w
        w_b = W_B._w

        assert vm.issubclass(w_a, B.w_object)
        assert vm.issubclass(w_b, B.w_object)
        assert vm.issubclass(w_a, w_a)
        assert vm.issubclass(w_b, w_b)
        assert vm.issubclass(w_b, w_a)
        assert not vm.issubclass(w_a, w_b)

    def test_union_type(self):
        @builtin_type("test", "A")
        class W_A(W_Object):
            pass

        @builtin_type("test", "B")
        class W_B(W_A):
            pass

        @builtin_type("test", "C")
        class W_C(W_A):
            pass

        vm = SPyVM()
        w_a = W_A._w
        w_b = W_B._w
        w_c = W_C._w

        assert vm.union_type(w_a, w_a) is w_a
        assert vm.union_type(w_b, w_b) is w_b
        assert vm.union_type(w_a, w_b) is w_a
        assert vm.union_type(w_b, w_a) is w_a
        assert vm.union_type(w_b, w_c) is w_a
        assert vm.union_type(w_b, B.w_i32) is B.w_object

    def test_cannot_wrap(self):
        vm = SPyVM()

        class Foo:
            pass

        with pytest.raises(
            Exception, match="Cannot wrap interp-level objects of type Foo"
        ):
            vm.wrap(Foo())

    def test_exception_eq(self):
        vm = SPyVM()
        w_exc1 = W_Exception("hello")
        w_exc2 = W_Exception("hello")
        w_exc3 = W_Exception("world")

        assert vm.is_True(vm.eq_w(w_exc1, w_exc2))
        assert vm.is_False(vm.eq_w(w_exc1, w_exc3))
        assert vm.is_False(vm.ne_w(w_exc1, w_exc2))
        assert vm.is_True(vm.ne_w(w_exc1, w_exc3))

    def test_w_None(self):
        vm = SPyVM()
        w_None = B.w_None
        assert isinstance(w_None, W_NoneType)
        assert vm.dynamic_type(w_None).fqn == FQN("types::NoneType")
        assert repr(w_None) == "<spy None>"
        assert vm.wrap(None) is w_None

    def test_W_I32(self):
        vm = SPyVM()
        w_x = vm.wrap(123)
        w_y = vm.wrap(fixedint.Int32(456))
        assert isinstance(w_x, W_I32)
        assert vm.dynamic_type(w_x) is B.w_i32
        assert repr(w_x) == "W_I32(123)"
        assert repr(B.w_i32) == "<spy type 'i32'>"

        x = vm.unwrap(w_x)
        y = vm.unwrap(w_y)
        assert x == 123
        assert y == 456
        assert type(x) is fixedint.Int32
        assert type(y) is fixedint.Int32

        # check that we are actually using 32bit fixed arithmetic
        w_z = vm.wrap(0xFFFFFFFF)
        z = vm.unwrap(w_z)
        assert z == -1

    def test_W_Bool(self):
        vm = SPyVM()
        w_True = vm.wrap(True)
        w_False = vm.wrap(False)
        assert isinstance(w_True, W_Bool)
        assert isinstance(w_False, W_Bool)

        # w_True and w_False are singletons
        assert vm.wrap(True) is w_True
        assert vm.wrap(False) is w_False
        assert vm.unwrap(w_True) is True
        assert vm.unwrap(w_False) is False

        assert vm.dynamic_type(w_True) is B.w_bool
        assert repr(w_True) == "W_Bool(True)"
        assert repr(w_False) == "W_Bool(False)"
        assert repr(B.w_bool) == "<spy type 'bool'>"

    def test_W_Str(self):
        vm = SPyVM()
        w_hello = vm.wrap("hello")
        assert isinstance(w_hello, W_Str)
        assert vm.dynamic_type(w_hello) is B.w_str
        assert vm.unwrap(w_hello) == "hello"
        assert repr(w_hello) == "W_Str('hello')"

    def test_intern_str(self):
        vm = SPyVM()
        w_a = vm.intern_str("hello")
        w_b = vm.intern_str("hello")
        w_c = vm.intern_str("world")
        assert isinstance(w_a, W_Str)
        assert vm.unwrap(w_a) == "hello"
        assert w_a is w_b
        assert w_a is not w_c
        # wrap() must keep returning a fresh object
        assert vm.wrap("hello") is not w_a
        # the cache is per-VM: a W_Str lives in the memory of its own VM
        vm2 = SPyVM()
        assert vm2.intern_str("hello") is not w_a

    def test_call_function(self):
        vm = SPyVM()
        w_hash_i32 = B.w_hash_i32
        w_x = vm.wrap(42)
        w_y = vm.fast_call(w_hash_i32, [w_x])
        assert vm.unwrap(w_y) == 42

    def test_call_function_TypeError(self):
        vm = SPyVM()
        w_hash_i32 = B.w_hash_i32
        w_x = vm.wrap("hello")
        # if we use vm.call(), we get proper type checking and SPyTypeError
        # XXX implement vm.call!
        ## msg = 'Invalid cast. Expected `i32`, got `str`'
        ## with pytest.raises(SPyError, match=msg):
        ##     vm.call(w_hash_i32, [w_x])
        #
        # if we use vm.fast_call(), we don't get proper type checking, but we
        # get AssertionError
        with pytest.raises(AssertionError):
            vm.fast_call(w_hash_i32, [w_x])

    def test_eq_w(self):
        vm = SPyVM()
        w_a = vm.wrap(1)
        w_b = vm.wrap(1)
        w_c = vm.wrap(2)
        assert vm.is_True(vm.eq_w(w_a, w_a))
        assert vm.is_True(vm.eq_w(w_a, w_b))
        assert vm.is_False(vm.eq_w(w_a, w_c))

    def test_eq_reference_types(self):
        vm = SPyVM()
        assert vm.is_True(vm.eq_w(B.w_i32, B.w_i32))
        assert vm.is_False(vm.eq_w(B.w_i32, B.w_str))
        assert vm.is_True(vm.ne_w(B.w_i32, B.w_str))
        assert vm.is_False(vm.ne_w(B.w_i32, B.w_i32))

    def test_error_loc(self):
        vm = SPyVM()
        w_a = vm.wrap(1)
        w_b = vm.wrap("x")
        # fmt: off
        errors = expect_errors(
            "cannot do `i32`[...]",
            ("operator::GETITEM called here", "            vm.getitem_w(w_a, w_b) # hello")
        )
        with errors:
            vm.getitem_w(w_a, w_b) # hello
        # fmt: on

    def test_add_global(self):
        vm = SPyVM()
        fqn = FQN("builtins::x")
        w_x = vm.wrap(42)
        vm.add_global(fqn, w_x)
        assert vm.lookup_global(fqn) is w_x
        with pytest.raises(ValueError, match="'builtins::x' already exists"):
            vm.add_global(fqn, vm.wrap(43))

    def test_unregister_module(self):
        vm = SPyVM()
        w_mod = W_Module("mymod", "mymod.spy")
        vm.register_module(w_mod)
        fqn = FQN("mymod::x")
        w_x = vm.wrap(42)
        vm.add_global(fqn, w_x)
        vm.unregister_module(w_mod)
        assert "mymod" not in vm.modules_w
        assert vm.lookup_global_maybe(fqn) is None
        assert fqn not in vm.irtags
        assert vm.reverse_lookup_global(w_x) is None

    def test_wrap_list(self):
        from spy.vm.struct import unwrap_list

        vm = SPyVM()
        w_lst = vm.wrap_list(B.w_str, ["a", "bb", "ccc"])
        lst = unwrap_list(vm, w_lst)
        assert lst == ["a", "bb", "ccc"]

    def test_wrap_slice(self):
        vm = SPyVM()
        w_slice = vm.wrap_slice(slice(0, None, 2))
        slc = vm.unwrap(w_slice)

        assert slc.start == 0
        assert slc.stop_is_none  # Boolean flag for None-ness
        assert slc.step == 2

    def test_is_convertible_to(self):
        vm = SPyVM()
        _int = W_MetaArg.from_w_obj(vm, vm.wrap(1))
        float_type = W_MetaArg.from_w_obj(vm, B.w_float)
        str_type = W_MetaArg.from_w_obj(vm, B.w_str)

        assert vm.is_convertible_to(float_type, _int)
        assert not vm.is_convertible_to(str_type, _int)
