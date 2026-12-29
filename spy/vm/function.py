import enum
import weakref
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Final,
    Iterator,
    Optional,
    Self,
    Sequence,
)

from spy import ast
from spy.ast import Color, FuncKind, FuncParamKind, LoweringStage
from spy.errors import SPyError
from spy.fqn import FQN
from spy.location import Loc
from spy.vm.object import W_Object, W_Type, builtin_method

if TYPE_CHECKING:
    from spy.vm.opspec import W_MetaArg, W_OpSpec
    from spy.vm.vm import SPyVM

# =========== Closures ========
#
# - Each frame has a .locals which maps varname -> LocalVar
# - When creating a closure, we capture the .locals of all the outer frames
#
# These types are defined here because we need CLOSURE in the definition of W_ASTFunc,
# but they are manipulated by ASTFrame.


class TypeSentinel(enum.Enum):
    """
    Sentinels for LocalVar.w_T, used when a local has no real type yet:
      - INFERRED: `var x: auto` before its first assignment.
      - UNDECLARED: the slot exists in the FrameInfo, but the declaration has not
        been executed yet (or it was not executed at all, e.g. in a branch not
        taken).
    """

    INFERRED = enum.auto()
    UNDECLARED = enum.auto()


INFERRED: Final = TypeSentinel.INFERRED
UNDECLARED: Final = TypeSentinel.UNDECLARED


@dataclass
class LocalVar:
    varname: str
    decl_loc: Loc
    color: Color
    w_T: W_Type | TypeSentinel
    w_val: Optional[W_Object] = None


CLOSURE = tuple[dict[str, LocalVar], ...]
# ========= /Closures =========


@dataclass(frozen=True, eq=True)
class FuncParam:
    """
    Represent a single param of a function.

    Loosely modeled against inspect.Parameter.
    """

    w_T: W_Type
    kind: FuncParamKind

    def get_fqn(self) -> FQN:
        if self.kind == "simple":
            return self.w_T.fqn
        else:
            return FQN("builtins").join("__varargs__", [self.w_T.fqn])


# ==== W_FuncType cache ====
#
# W_Type (and thus W_FuncType) is a reference type and compare by
# identity. Because of that, it's important that FuncTypes are unique inside a
# VM: you should never have two separate FuncTypes with the same color, kind,
# paramlist and restype. To solve that, we keep FuncTypes in a cache and make
# sure to reuse them when needed.
#
# ---- EXT modules hack ----
#
# In theory, the FQN should encode all the needed info to uniquely identify a
# FuncType and could be used as a dict key. However, the test suites contains
# a lot of "ext" modules and "W_MyClass" types: each of them is unique
# per-test (and thus per VM), but their FQNs clashes between runs. The
# workaround is to include FuncParams and w_restype in the dict key, so that
# FuncTypes created by different EXT modules are keyp separated.
#
# This is a hack. The ideal solution would be to have the cache *on the VM*,
# but this would greatly complicate the code, because now ModuleRegistry
# happily creates prebuilt W_BuiltinFunc and W_Type which are shared among
# different VMs.
#
# ---- Weak references ----
#
# The cache is global but most of the types are per-VM: a type keeps alive its
# whole VM, so a cache with strong references to types would make every VM which
# ever created a FuncType immortal. To avoid that, references to types have to
# be weak.
_PARAM_KEY = tuple["weakref.ref[W_Type]", FuncParamKind]
_KEY = tuple[FQN, tuple[_PARAM_KEY, ...], "weakref.ref[W_Type]"]
_CACHE: "weakref.WeakValueDictionary[_KEY, W_FuncType]" = weakref.WeakValueDictionary()


@dataclass(repr=False, eq=False)
class W_FuncType(W_Type):
    color: Color
    kind: FuncKind
    params: list[FuncParam]
    w_restype: W_Type

    @staticmethod
    def new(
        params: list[FuncParam],
        w_restype: W_Type,
        *,
        color: Color = "red",
        kind: FuncKind = "plain",
    ) -> "W_FuncType":
        # build an artificial FQN for the functype.
        # E.g. for 'def(i32, i32) -> bool', the FQN looks like this:
        #    builtins::def[i32, i32, bool]
        qualifiers = [p.get_fqn() for p in params] + [w_restype.fqn]
        if color == "red" and kind == "plain":
            t = "def"
        elif color == "blue" and kind == "plain":
            t = "blue.def"
        elif color == "blue" and kind == "generic":
            t = "blue.generic.def"
        elif color == "blue" and kind == "metafunc":
            t = "blue.metafunc.def"
        else:
            assert False
        fqn = FQN("builtins").join(t, qualifiers)

        # see the long comment above to understand why we use this key.  Try
        # to use "key = fqn" and see how tests/compiler/operator/*.py fail
        key: _KEY = (
            fqn,
            tuple((weakref.ref(p.w_T), p.kind) for p in params),
            weakref.ref(w_restype),
        )
        cached = _CACHE.get(key)
        if cached is not None:
            return cached

        w_functype = W_FuncType.from_pyclass(fqn, W_Func)
        w_functype.params = params
        w_functype.w_restype = w_restype
        w_functype.color = color
        w_functype.kind = kind

        # print(fqn.debug_human_name)
        _CACHE[key] = w_functype
        return w_functype

    @classmethod
    def parse(cls, s: str) -> "W_FuncType":
        """
        Quick & dirty function to parse function types.

        It's meant to be used in tests, it's not robust at all, especially in
        case of wrong inputs.
        """
        from spy.vm.b import TYPES, B

        def parse_type(s: str) -> Any:
            attr = f"w_{s}"
            if hasattr(B, attr):
                return getattr(B, attr)
            assert False, f"Cannot find type {s}"

        args, res = map(str.strip, s.split("->"))
        assert args.startswith("def(")
        assert args.endswith(")")
        params = []
        arglist = args[4:-1].split(",")
        for argtype in arglist:
            if argtype == "":
                continue
            w_T = parse_type(argtype.strip())
            params.append(FuncParam(w_T, "simple"))
        #
        w_restype = parse_type(res)
        if w_restype is B.w_None:
            # special case None and allow to use it as a type even if it's not
            w_restype = TYPES.w_NoneType
        return cls.new(params, w_restype)

    @property
    def has_varargs(self) -> bool:
        return bool(self.params) and self.params[-1].kind == "var_positional"

    @property
    def arity(self) -> int:
        """
        Return the *minimum* number of arguments expected by the function.
        In case of varargs, it's the number of non-varargs parameters.
        """
        if self.has_varargs:
            return len(self.params) - 1
        else:
            return len(self.params)

    def is_argcount_ok(self, n: int) -> bool:
        if self.has_varargs:
            return n >= self.arity
        else:
            return n == self.arity

    def all_params(self) -> Iterator[FuncParam]:
        """
        Iterate over all params. Go to infinity in case of varargs
        """
        if self.has_varargs:
            for param in self.params[:-1]:
                yield param
            last_param = self.params[-1]
            while True:
                yield last_param
        else:
            for param in self.params:
                yield param


# we cannot use @builtin_type because of circular import issues. Let's build
# the app-level type manually
W_FuncType._w = W_Type.declare(FQN("builtins::functype"))


class W_Func(W_Object):
    w_functype: W_FuncType
    fqn: FQN
    def_loc: Loc
    w_origin: Optional["W_Object"]
    _is_pure: bool

    @property
    def color(self) -> Color:
        """
        Just a shortcut
        """
        return self.w_functype.color

    def is_pure(self) -> bool:
        """
        The result of pure functions depend only on their argument,
        without side effects.

        This means that if we call a red pure function with blue arguments,
        the result can be blue.

        Maybe the proper thing to do is to introduce a new color and store
        this info on the w_functype.
        """
        # this is a hack, but good enough to constant-fold arithmetic ops and other
        # selected ops.
        is_op = self.fqn.modname == "operator" and self.fqn.symbol_name != "raise"
        if self._is_pure:
            return True
        return is_op or self.fqn in self._pure_fqns

    _pure_fqns = {
        FQN("builtins::type::__new__"),
        FQN("_str::methods::__add__"),
        FQN("_str::methods::__mul__"),
        FQN("_str::methods::__getitem__"),
        FQN("_str::methods::__len__"),
        FQN("_str::methods::__repr__"),
        FQN("_str::methods::replace"),
    }

    def compute_inner_ns(self, vm: "SPyVM", args_w: Sequence[W_Object]) -> FQN:
        """
        Try to generate a meaningful namespace for blue functions. The
        idea is that if a blue func takes type or integer parameters, we want to
        include them in the qualifiers. E.g.:

            @blue
            def add(T):
                def impl(x: T, y: T) -> T:
                    return x + y
                return impl

            add(i32) # ==> add[i32]::impl
            add(str) # ==> add[str]::impl

        At the moment, the implementation is a bit ad-hoc and hackish, as it
        considers ONLY type and integer params as qualifiers, and ignores
        everything else.

        Note that this is more about readability than correctness: in case of
        blue params which are ignored, we might get clashing namespaces, but
        this is still ok, because uniqueness of FQNs is guaranteed by
        vm.get_unique_FQN().

        This is fine as long as we don't support separate compilation. For sep
        comp, we will probably need a deterministic and reproducible way to
        compute unique FQNs out of a blue call.
        """
        from spy.vm.b import B

        integer_types = (B.w_i8, B.w_u8, B.w_i32, B.w_u32, B.w_i64, B.w_u64)
        quals: list[FQN] = []
        for w_arg in args_w:
            if isinstance(w_arg, W_Type):
                quals.append(w_arg.fqn)
            elif vm.dynamic_type(w_arg) in integer_types:
                quals.append(FQN(str(vm.unwrap(w_arg))))
        return self.fqn.with_qualifiers(quals)

    def spy_get_w_type(self, vm: "SPyVM") -> W_Type:
        return self.w_functype

    def raw_call(self, vm: "SPyVM", args_w: Sequence[W_Object]) -> W_Object:
        """
        Call the function.

        This is the simplest calling convention, and it's at the base to
        everything else. Arguments can be passed ONLY positionally, and they
        must be of the correct type, no conversions are allowed here.

        Also, raw_call bypasses the blue cache.

        You should never call this directly. Use vm.call or vm.fast_call.
        """
        raise NotImplementedError

    # ======== applevel interface ========

    # NOTE: we cannot use applevel '__call__' or '__getitem__' here, for
    # bootstrapping reason.
    # These operators are special cased by
    # callop.w_CALL and itemop.w_GETITEM, depending on whether w_functype.kind
    # is 'plain' or 'generic'.
    @staticmethod
    def op_CALL(
        vm: "SPyVM", wam_func: "W_MetaArg", *got_args_wam: "W_MetaArg"
    ) -> "W_OpSpec":
        """
        Return an OpSpec which directly calls this function.
        """
        from spy.vm.opspec import W_OpSpec

        w_func = wam_func.w_blueval
        assert isinstance(w_func, W_Func)
        assert w_func.w_functype.kind != "metafunc"

        args_wam = list(got_args_wam)
        if isinstance(w_func, W_ASTFunc):
            args_wam = w_func._fill_defaults_maybe(vm, args_wam)
        return W_OpSpec(w_func, args_wam, is_direct_call=True)

    @staticmethod
    def op_METACALL(
        vm: "SPyVM", wam_func: "W_MetaArg", *args_wam: "W_MetaArg"
    ) -> "W_OpSpec":
        """
        Call this function and use the return value as the OpSpec
        """
        from spy.vm.opspec import W_MetaArg, W_OpSpec
        from spy.vm.typechecker import typecheck_opspec

        w_func = wam_func.w_blueval
        assert isinstance(w_func, W_Func)
        assert w_func.w_functype.kind == "metafunc"

        # Now we want to call the metafunc to get the opspec to return.  Note
        # that we cannot just vm.fast_call() it, because we don't know whether
        # the metafunc has the right signature. Instead, we do a full
        # OpSpec/typecheck/OpImpl dance, to raise proper TypeErrors if needed.
        # This is a bit of code duplication with callop.w_CALL, but too bad.
        meta_args_wam = [W_MetaArg.from_w_obj(vm, wam) for wam in args_wam]
        w_meta_opspec = W_OpSpec(w_func, meta_args_wam)
        w_meta_opimpl = typecheck_opspec(
            vm,
            w_meta_opspec,
            meta_args_wam,
            dispatch="single",
            errmsg="cannot call objects of type `{0}`",
        )
        w_opspec = w_meta_opimpl._execute(vm, meta_args_wam)

        if not isinstance(w_opspec, W_OpSpec):
            w_T = vm.dynamic_type(w_opspec)
            got = w_T.fqn.human_name(vm)
            msg = (
                f"wrong metafunc return type: expected `operator::OpSpec`, got `{got}`"
            )
            err = SPyError("W_TypeError", msg)
            err.add("error", "this is a metafunc", wam_func.loc)
            err.add("note", "metafunc defined here", w_func.def_loc)
            raise err

        if w_opspec.is_null():
            name = w_func.fqn.human_symbol_name(vm)
            human_arg_types = [wam.w_static_T.fqn.human_name(vm) for wam in args_wam]
            err = SPyError(
                "W_TypeError",
                f"`{name}` does not support arguments of type "
                + ", ".join(f"`{t}`" for t in human_arg_types),
            )
            for wam in args_wam:
                t = wam.w_static_T.fqn.human_name(vm)
                if wam.loc:
                    err.add("error", f"this is `{t}`", wam.loc)
            err.add("note", "metafunc defined here", w_func.def_loc)
            raise err

        # if we return a simple opspec, it will be called with arguments
        # [wam_func, *args_wam]. But what we want is to call it with just
        # *args_wam. This is the equivalent of passing "list(args_wam)" in
        # op_CALL.
        if w_opspec.is_simple():
            w_opspec._args_wam = list(args_wam)

        return w_opspec


# =========== W_ASTFunc and compilation passes ========
#
# Each W_ASTFunc is created by a certain pass and has corresponding stage. The
# various passes create new versions of the function. Once a function has been lowered
# it becomes "invalid", and we set the `w_replaced_by` field.


class W_ASTFunc(W_Func):
    funcdef: ast.FuncDef
    closure: CLOSURE
    defaults_w: list[W_Object]

    # types of local variables: present only after redshifting
    locals_types_w: Optional[dict[str, W_Type]]

    # if the function has been lowered, this contains the NEW function, and the current
    # one becomes invalid
    stage: LoweringStage
    w_replaced_by: Optional["W_ASTFunc"]

    # set by the @force_inline decorator
    is_force_inline: bool

    # autogenerated by the compiler
    is_autogen: bool

    def __init__(
        self,
        w_functype: W_FuncType,
        fqn: FQN,
        funcdef: ast.FuncDef,
        closure: CLOSURE,
        defaults_w: list[W_Object],
        *,
        stage: LoweringStage,
        locals_types_w: Optional[dict[str, W_Type]] = None,
        is_force_inline: bool = False,
        is_autogen: bool = False,
        is_pure: bool = False,
    ) -> None:
        self.w_functype = w_functype
        self.fqn = fqn
        self.def_loc = funcdef.prototype_loc
        self.funcdef = funcdef
        self.closure = closure
        self.defaults_w = defaults_w
        self.locals_types_w = locals_types_w
        self.w_replaced_by = None
        self.is_force_inline = is_force_inline
        self.is_autogen = is_autogen
        self._is_pure = is_pure
        self.w_origin = None

        # stage is almost always the same as funcdef.stage. The only time it's different
        # is when we temporarily set it to "redshiting".
        assert stage == funcdef.stage
        self.stage = stage

        # sanity check
        if self.stage in ("parsed", "astcompiled", "redshifting"):
            assert self.locals_types_w is None
        else:
            assert self.locals_types_w is not None

    @property
    def is_valid(self) -> bool:
        """
        A function is valid if it has not been replaced by something else.
        """
        return self.w_replaced_by is None

    def replace_with(self, w_func: "W_ASTFunc") -> None:
        assert self.fqn == w_func.fqn
        assert self.w_replaced_by is None
        self.w_replaced_by = w_func

    def get_most_lowered_version(self) -> "W_ASTFunc":
        w_func = self
        while w_func.w_replaced_by is not None:
            w_func = w_func.w_replaced_by
        return w_func

    def __repr__(self) -> str:
        extras = []
        if self.color == "blue":
            extras.append("blue")
        state = self.stage
        if state not in ("parsed", "redshifting"):
            extras.append(state)
        if not self.is_valid:
            extras.append("invalid")

        if extras:
            extra = " (" + ", ".join(extras) + ")"
        else:
            extra = ""
        return f"<spy function '{self.fqn}'{extra}>"

    def raw_call(self, vm: "SPyVM", args_w: Sequence[W_Object]) -> W_Object:
        from spy.vm.astframe import ASTFrame

        frame = ASTFrame(vm, self, args_w)
        return frame.run(args_w)

    def _fill_defaults_maybe(
        self, vm: "SPyVM", got_args_wam: list["W_MetaArg"]
    ) -> list["W_MetaArg"]:
        """
        If got_args_wam is not long enough and we have default values, add them.
        """
        from spy.vm.opspec import W_MetaArg

        if not self.defaults_w:
            return got_args_wam

        n_params = len(self.w_functype.params)
        n_got = len(got_args_wam)
        n_defaults = len(self.defaults_w)
        n_missing = n_params - n_got

        if n_missing <= 0 or n_missing > n_defaults:
            return got_args_wam

        # defaults align to the end of the param list
        args_wam = list(got_args_wam)
        start = n_defaults - n_missing
        defaults_w = self.defaults_w[start:]
        default_locs = [d.loc for d in self.funcdef.defaults[start:]]
        for w_default, loc in zip(defaults_w, default_locs):
            wam = W_MetaArg.from_w_obj(vm, w_default, loc=loc)
            args_wam.append(wam)
        return args_wam


class W_BuiltinFunc(W_Func):
    """
    Builtin functions are implemented by calling an interp-level function
    (written in Python).
    """

    pyfunc: Callable

    def __init__(
        self,
        w_functype: W_FuncType,
        fqn: FQN,
        pyfunc: Callable,
        *,
        is_pure: bool = False,
    ) -> None:
        self.w_functype = w_functype
        self.fqn = fqn
        self.def_loc = Loc.from_pyfunc(pyfunc)
        # _pyfunc should NEVER be called directly, because it bypasses the
        # bluecache
        self._pyfunc = pyfunc
        self._is_pure = is_pure
        self.w_origin = None

    def __repr__(self) -> str:
        return f"<spy function '{self.fqn}' (builtin)>"

    def raw_call(self, vm: "SPyVM", args_w: Sequence[W_Object]) -> W_Object:
        from spy.vm.b import TYPES, B

        w_res = self._pyfunc(vm, *args_w)
        if w_res is None and self.w_functype.w_restype is TYPES.w_NoneType:
            return vm.wrap(None)
        return w_res
