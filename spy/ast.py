# ================== IMPORTANT: .spyc versioning =================
# Update importing.SPYC_VERSION in case of any significant change
# ================================================================

import ast as py_ast
import dataclasses
import re
import typing
from abc import abstractmethod
from dataclasses import dataclass, field
from typing import (
    TYPE_CHECKING,
    Any,
    Iterator,
    Optional,
    Sequence,
    dataclass_transform,
    no_type_check,
)

from spy.analyze.sym import Color, FrameInfo, ImportRef, Scope, Symbol, VarKind
from spy.fqn import FQN
from spy.location import Loc
from spy.util import extend

if TYPE_CHECKING:
    from spy.errors import SPyError
    from spy.vm.object import W_Object, W_Type
    from spy.vm.vm import SPyVM

# ==== Compilation pipeline and invariants ====
#
# The compilation pipeline consists of a series of passes, and the AST serves as the
# shared IR for all of them. Intermediate passes transform an AST into "the next one"
# and set the corresponding LoweringStage.
#
# The pipeline is as follows, showing artifacts and --passes-->

LoweringStage = typing.Literal[
    # source code
    # -- parse -->
    "parsed",  # Module AST
    # -- astcompile -->
    "astcompiled",  # Module AST
    # -- doppler -->
    "redshifting",  # temporary transient state
    "redshifted",  # FuncDef AST
    # -- linearize -->
    "linearized",  # FuncDef AST
    # -- C Backend -->
    # C code
]

# These are needed to label variour lowering transformation during the pipeline. We keep
# track of them inside ast.ResugaredStmt and ast.ResugaredExpr, and they can be
# selectively enabled/disabled by using --pretty on the CLI. They are a SUBSET of
# backend.spy.PrettyRule.

ResugaringRule = typing.Literal[
    "inlined-call",
    "metafunc",
    "for",
    "aug",
    "list",
    "dict",
    "tuple",
    "fstring",
    "unpack",
]

# --- Typed vs untyped ASTs ---
#
# Moreover, The Expr class has an optional field w_T which indicates the type of the
# expression:
#
#   - AST trees are said UNTYPED when all their Exprs have w_T == None.
#   - AST trees are said TYPED when all their Exprs have w_T != None.
#   - It is a logical error to have AST trees which mix typed and untyped nodes.
#
# The parser produces UNTYPED ASTs. The redshift pass produces TYPED ASTS.
# ================================


ClassKind = typing.Literal["class", "struct"]
FuncKind = typing.Literal["plain", "generic", "metafunc"]
FuncParamKind = typing.Literal["simple", "var_positional"]
ScopingRules = typing.Literal["strict", "pythonic"]


@extend(py_ast.AST)
class AST:
    """
    monkey patch py_ast.AST to add a loc property. See also the comments in
    stubs/_ast.pyi
    """

    _loc: None = None

    @property
    def loc(self) -> Loc:
        if self._loc is not None:
            return self._loc
        raise ValueError(f"{self.__class__.__name__} does not have a location")

    @no_type_check
    def compute_all_locs(self, filename: str, src: str) -> None:
        """
        Compute .loc for itself and all its descendants.

        src should be the preprocessed source (as passed to ast.parse). Python
        reports col_offset/end_col_offset as UTF-8 byte offsets of that
        source, so we need it to convert back to character offsets.

        See test_parser::test_loc_with_unicode_chars.
        """
        # Build a per-line byte->char offset converter from the preprocessed source.
        # For lines that contain only ASCII the mapping is identity; for lines with
        # multi-byte chars we decode the UTF-8 prefix to find the char position.
        lines_bytes: list[bytes] = []
        for line in src.splitlines(keepends=True):
            lines_bytes.append(line.encode("utf-8"))

        def byte_to_char(lineno: int, byte_col: int) -> int:
            # lineno is 1-based; lines_bytes is 0-based
            if not lines_bytes or lineno > len(lines_bytes):
                return byte_col
            lb = lines_bytes[lineno - 1]
            # decode only the prefix up to byte_col to get the char count
            return len(lb[:byte_col].decode("utf-8"))

        for py_node in py_ast.walk(self):  # type: ignore
            if hasattr(py_node, "lineno"):
                assert py_node.end_lineno is not None
                assert py_node.end_col_offset is not None
                loc = Loc(
                    filename=filename,
                    line_start=py_node.lineno,
                    line_end=py_node.end_lineno,
                    col_start=byte_to_char(py_node.lineno, py_node.col_offset),
                    col_end=byte_to_char(py_node.end_lineno, py_node.end_col_offset),
                )
                py_node._loc = loc

    @typing.no_type_check
    def pp(self, *, hl=None) -> None:
        import spy.ast_dump

        spy.ast_dump.pprint(self, hl=hl)


del AST


def _parse_stage_spec(spec: str) -> frozenset[LoweringStage]:
    """
    Parse a state spec string like "parsed", "<= redshifted", ">= astcompiled".
    """
    ALL_STATES = typing.get_args(LoweringStage)
    m = re.fullmatch(r"(==|<=|>=|<|>)?\s*(\w+)", spec.strip())
    if not m:
        raise ValueError(f"Invalid state spec: {spec!r}")
    op = m.group(1) or "=="
    state: LoweringStage = m.group(2)  # type: ignore
    if state not in ALL_STATES:
        raise ValueError(f"Invalid LoweringStage: {state!r}")

    i = ALL_STATES.index(state)
    if op == "==":
        return frozenset([state])
    elif op == "<":
        return frozenset(ALL_STATES[:i])
    elif op == "<=":
        return frozenset(ALL_STATES[: i + 1])
    elif op == ">":
        return frozenset(ALL_STATES[i + 1 :])
    elif op == ">=":
        return frozenset(ALL_STATES[i:])
    else:
        assert False


@dataclass_transform(field_specifiers=(dataclasses.field,), eq_default=False)
def astnode(cls_or_stage_spec: Any) -> Any:
    """
    Decorator to create dataclasses for AST nodes.

    We want all nodes to compare by *identity* and be hashable, because e.g. we
    put them in dictionaries inside the typechecker.

    An optional stage spec restricts which LoweringStages the node is valid in:
        @astnode("parsed")          -- only at 'parsed'
        @astnode("<= redshifted")   -- at any stage up to and including 'redshifted'
        @astnode(">= astcompiled")  -- at 'astcompiled' or later
    """
    if isinstance(cls_or_stage_spec, str):
        spec = cls_or_stage_spec
        valid_stages = _parse_stage_spec(spec)

        def decorator(cls: Any) -> Any:
            cls2 = dataclass(eq=False)(cls)
            cls2._valid_stages = valid_stages
            return cls2

        return decorator

    else:
        cls = cls_or_stage_spec
        return dataclass(eq=False)(cls)


@astnode
class Node:
    loc: Loc = field(repr=False)

    def pp(self, hl: Any = None, vm: Optional["SPyVM"] = None) -> None:
        import spy.ast_dump

        spy.ast_dump.pprint(self, hl=hl, vm=vm)

    @typing.no_type_check
    def ppc(self) -> None:
        """
        Like .pp(), but also copies the output in the clipboard. Useful for
        copy&paste expected output into your editor.
        """
        import spy.ast_dump

        spy.ast_dump.pprint(self, copy_to_clipboard=True)

    def replace(self, **kwargs: Any) -> Any:
        return dataclasses.replace(self, **kwargs)

    def walk(self, cls: Optional[type] = None) -> Iterator["Node"]:
        if cls is None or isinstance(self, cls):
            yield self
        for node in self.get_children():
            yield from node.walk(cls)

    def walk_postorder(self, cls: Optional[type] = None) -> Iterator["Node"]:
        for node in self.get_children():
            yield from node.walk_postorder(cls)
        if cls is None or isinstance(self, cls):
            yield self

    def get_children(self) -> Iterator["Node"]:
        for f in self.__dataclass_fields__.values():
            value = getattr(self, f.name)
            if isinstance(value, Node):
                yield value
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, Node):
                        yield item

    def find(self, cls: type, src: Optional[str] = None) -> "Node":
        """
        Recursively walk the node to find the matching children.

        The matching node much be of type `cls`, and point to the given `src` (if
        specified).
        """
        for children in self.walk(cls):
            if src is None or children.loc.get_src() == src:
                return children
        raise KeyError(f"Cannot find node {cls} with src `{src}`")

    def shortrepr(self) -> Optional[str]:
        """
        Return a short string to append to the class name, use by
        spy/backend/html.py to generate labels for the interactive nodes.

        Return None to use just the class name.
        """
        return None

    def assert_fully_typed(self, extra_msg: str = "") -> None:
        """
        Check that all Expr descendants (including self, if it is an Expr)
        have a non-None w_T. Raise an Exception otherwise.
        """
        for node in self.walk(Expr):
            assert isinstance(node, Expr)
            if node.w_T is None:
                msg = f"Node `{node.__class__.__name__}` is untyped"
                if extra_msg:
                    msg = f"{msg}: {extra_msg}"
                raise Exception(msg)

    def assert_valid_at(self, state: LoweringStage) -> None:
        """
        Check that self and all its descendants are valid at the given
        LoweringStage, i.e. that every descendant annotated with @astnode(spec)
        claims `state` among the ones it supports.
        """
        assert state != "redshifting", "redshifting is a transient state"
        for node in self.walk():
            valid_states = getattr(type(node), "_valid_stages", None)
            if valid_states is not None and state not in valid_states:
                cls = node.__class__.__name__
                raise Exception(f"Node `ast.{cls}` is not valid at state '{state}'")

            # in ">parsed" state, .scope and .frameinfo must be not-None
            if state != "parsed":
                if isinstance(node, Block) and node.scope is None:
                    raise Exception(f"Block.scope is None at state '{state}'")
                if hasattr(node, "_frameinfo") and node._frameinfo is None:
                    cls = node.__class__.__name__
                    raise Exception(f"{cls}.frameinfo is None at state '{state}'")
                if isinstance(node, Module) and node._implicit_imports is None:
                    raise Exception(
                        f"Module.implicit_imports is None at state '{state}'"
                    )

    def visit(self, prefix: str, visitor: Any, *args: Any) -> None:
        """
        Generic visitor algorithm.

        For each node of class Foo, we try to locate and call a method called
        {prefix}_Foo on the visitor object:

          - if it exists, it is called. It is responsibility of the method to
            visit its children, if wanted

          - if it doesn't exist, we recursively visit its children
        """
        cls = self.__class__.__name__
        methname = f"{prefix}_{cls}"
        meth = getattr(visitor, methname, None)
        if meth:
            meth(self, *args)
        else:
            for node in self.get_children():
                node.visit(prefix, visitor, *args)


@astnode
class Module(Node):
    stage: LoweringStage
    filename: str
    docstring: Optional[str]
    scoping_rules: ScopingRules
    decls: list["Decl"]
    # None when "parsed', present when ">= astcompiled"
    _frameinfo: Optional[FrameInfo] = field(repr=False, default=None)
    _implicit_imports: Optional[set[str]] = field(repr=False, default=None)

    @property
    def frameinfo(self) -> FrameInfo:
        assert self._frameinfo is not None, "frameinfo not set (still at parsed stage?)"
        return self._frameinfo

    @property
    def implicit_imports(self) -> set[str]:
        assert self._implicit_imports is not None, (
            "implicit_imports not set (still at parsed stage?)"
        )
        return self._implicit_imports

    def get_funcdef(self, name: str) -> "FuncDef":
        """
        Search for the FuncDef with the given name.
        """
        for decl in self.decls:
            if isinstance(decl, GlobalFuncDef) and decl.funcdef.name == name:
                return decl.funcdef
        raise KeyError(name)

    def get_generic_funcdef(self, name: str) -> "GenericFuncDef":
        """
        Search for the GenericFuncDef with the given name.
        """
        for decl in self.decls:
            if isinstance(decl, GlobalGenericFuncDef) and decl.funcdef.name == name:
                return decl.funcdef
        raise KeyError(name)

    def get_classdef(self, name: str) -> "ClassDef":
        """
        Search for the ClassDef with the given name.
        """
        for decl in self.decls:
            if isinstance(decl, GlobalClassDef) and decl.classdef.name == name:
                return decl.classdef
        raise KeyError(name)

    def get_generic_classdef(self, name: str) -> "GenericClassDef":
        """
        Search for the GenericClassDef with the given name.
        """
        for decl in self.decls:
            if isinstance(decl, GlobalGenericClassDef) and decl.classdef.name == name:
                return decl.classdef
        raise KeyError(name)


class Decl(Node):
    pass


@astnode
class GlobalFuncDef(Decl):
    funcdef: "FuncDef"


@astnode
class GlobalGenericFuncDef(Decl):
    funcdef: "GenericFuncDef"


@astnode
class GlobalVarDef(Decl):
    vardef: "VarDef"


@astnode
class GlobalClassDef(Decl):
    classdef: "ClassDef"


@astnode
class GlobalGenericClassDef(Decl):
    classdef: "GenericClassDef"


@astnode
class Import(Decl):
    loc_asname: Loc
    ref: ImportRef
    asname: str

    def shortrepr(self) -> Optional[str]:
        return self.asname


# ====== Expr hierarchy ======


@astnode
class Expr(Node):
    """
    Operator precedence table, see
    https://docs.python.org/3/reference/expressions.html#operator-precedence

    PREC  OPERATOR
    17    (expr...),  [expr...], {key: value...}, {expr...}
    16    x[index], x[index:index], x(arguments...), x.attribute
    15    await x
    14    **
    13    +x, -x, ~x
    12    *, @, /, //, %
    11    +, -
    10    <<, >>
     9    &
     8    ^
     7    |
     6    in, not in, is, is not, <, <=, >, >=, !=, ==
     5    not x
     4    and
     3    or
     2    if – else
     1    lambda
     0    :=
    """

    # precedence must be overridden by subclasses. The weird type comment is
    # needed to make mypy happy
    precedence = "<Expr.precedence not set>"  # type: int # type: ignore

    # the type of the expression: present only in TYPED ASTs.
    w_T: Optional["W_Type"] = field(default=None, kw_only=True)


# === Name family ====
# Name is a generic name lookup, which is astcompiled into more specific variants


@astnode("parsed")
class Name(Expr):
    precedence = 100  # the highest
    id: str

    def shortrepr(self) -> Optional[str]:
        return self.id


@astnode(">= astcompiled")
class NameLocalDirect(Expr):
    precedence = 100  # the highest
    sym: Symbol


@astnode(">= astcompiled")
class NameLocalCell(Expr):
    precedence = 100  # the highest
    sym: Symbol


@astnode(">= astcompiled")
class NameOuterDirect(Expr):
    precedence = 100  # the highest
    sym: Symbol


@astnode(">= astcompiled")
class NameOuterCell(Expr):
    precedence = 100  # the highest
    sym: Symbol
    fqn: Optional[FQN]


@astnode(">= astcompiled")
class NameImportRef(Expr):
    precedence = 100  # the highest
    sym: Symbol


@astnode(">= astcompiled")
class PoisonExpr(Expr):
    """
    Poison node that carries a pre-built SPyError, to enable lazy static errors.

    The error is constructed by ScopeAnalyzer (scope.py), which has all the
    diagnostic context (declaration sites, help messages, ...).  astcompile puts
    it in the expression slot where the offending name/assignment was; the error
    is only raised if/when the expression is actually evaluated (so a static
    error in a never-called red function never fires).
    """

    precedence = 100
    err: "SPyError"


# === /Name family ===


@astnode
class Auto(Expr):
    precedence = 100  # the highest

    def as_typed_node(self) -> "Auto":
        from spy.vm.b import B

        assert self.w_T is None
        return self.replace(w_T=B.w_type)


@astnode
class Literal(Expr):
    precedence = 100  # the highest
    value: object

    def __post_init__(self) -> None:
        assert type(self.value) is not str, "use StrLiteral instead"

    def shortrepr(self) -> Optional[str]:
        return str(self.value)


@astnode
class StrLiteral(Expr):
    """
    Like Literal, but for strings.

    The reason we have a specialized node is that we want to use it for fields
    than MUST be strings, like GetAttr.attr or Assign.target.
    """

    precedence = 100  # the highest
    value: str

    def shortrepr(self) -> Optional[str]:
        return repr(self.value)

    def as_typed_node(self) -> "StrLiteral":
        from spy.vm.b import B

        assert self.w_T is None
        return self.replace(w_T=B.w_str)


@astnode
class BytesLiteral(Expr):
    """
    Like Literal, but for bytes objects (b"..." literals).
    """

    precedence = 100  # the highest
    value: bytes

    def shortrepr(self) -> Optional[str]:
        return repr(self.value)


@astnode("parsed")
class JoinedStr(Expr):
    """
    An f-string, e.g. f"hello {name}".
    """

    precedence = 17
    items: list["StrLiteral | FormattedExpr"]


@astnode("parsed")
class FormattedExpr(Expr):
    """
    A single `{x}` part inside a JoinedStr.

    The full syntax is: `{value!conversion:format_spec}`

    `conversion` is None or one of 's', 'r', 'a'.

    `format_spec` is itself a JoinedStr because it can contain nested interpolations,
    e.g. f"{x:{width}}".
    """

    precedence = 100  # the highest
    value: Expr
    conversion: Optional[str]
    format_spec: Optional["JoinedStr"]


@astnode
class GetItem(Expr):
    precedence = 16
    value: Expr
    args: list[Expr]


@astnode("parsed")
class List(Expr):
    precedence = 17
    items: list[Expr]


@astnode
class Tuple(Expr):
    precedence = 17
    items: list[Expr]


@astnode("parsed")
class KeyValuePair(Node):
    key: Expr
    value: Expr


@astnode("parsed")
class Dict(Expr):
    precedence = 17
    items: list[KeyValuePair]


@astnode
class Call(Expr):
    precedence = 16
    func: Expr
    args: list[Expr]


@astnode
class Slice(Expr):
    precedence = 16
    start: Expr
    stop: Expr
    step: Expr


@astnode
class CallMethod(Expr):
    precedence = 17  # higher than GetAttr
    target: Expr
    method: StrLiteral
    args: list[Expr]


@astnode
class GetAttr(Expr):
    precedence = 16
    value: Expr
    attr: StrLiteral


@astnode("<= astcompiled")
class BinOp(Expr):
    op: str
    left: Expr
    right: Expr
    # fmt: off
    _precedence = {
        "|":   7,
        "^":   8,
        "&":   9,
        "<<": 10,
        ">>": 10,
        "+":  11,
        "-":  11,
        "*":  12,
        "/":  12,
        "//": 12,
        "%":  12,
        "@":  12,
        "**": 14,
    }
    _associativity = {
        "|":  "L",
        "^":  "L",
        "&":  "L",
        "<<": "L",
        ">>": "L",
        "+":  "L",
        "-":  "L",
        "*":  "L",
        "/":  "L",
        "//": "L",
        "%":  "L",
        "@":  "L",
        "**": "R",
    }
    # fmt: on

    @property
    def precedence(self) -> int:
        return self._precedence[self.op]

    # this is just to make mypy happy
    @precedence.setter
    def precedence(self, newval: int) -> None:
        raise TypeError("readonly attribute")

    @property
    def associativity(self) -> str:
        return self._associativity[self.op]

    @associativity.setter
    def associativity(self, newval: str) -> None:
        raise TypeError("readonly attribute")

    def shortrepr(self) -> Optional[str]:
        return self.op


# eventually this should allow chained comparisons, but for now we support
# only binary ones
@astnode("<= astcompiled")
class CmpOp(Expr):
    op: str
    left: Expr
    right: Expr
    # fmt: off
    _precedence = {
        "==":  6,
        "!=":  6,
        "<":   6,
        "<=":  6,
        ">":   6,
        ">=":  6,
        "is":  6,
        "in":  6,
        "is not": 6,
        "not in": 6,
    }
    # fmt: on

    @property
    def precedence(self) -> int:
        return self._precedence[self.op]

    # this is just to make mypy happy
    @precedence.setter
    def precedence(self, newval: int) -> None:
        raise TypeError("readonly attribute")

    def shortrepr(self) -> Optional[str]:
        return self.op


@astnode
class And(Expr):
    precedence = 4
    left: Expr
    right: Expr


@astnode
class Or(Expr):
    precedence = 3
    left: Expr
    right: Expr


@astnode("<= astcompiled")
class UnaryOp(Expr):
    op: str
    value: Expr
    # fmt: off
    _precedence = {
        "not": 5,
        "+":  13,
        "-":  13,
        "~":  13,
    }
    # fmt: on

    @property
    def precedence(self) -> int:
        return self._precedence[self.op]

    # this is just to make mypy happy
    @precedence.setter
    def precedence(self, newval: int) -> None:
        raise TypeError("readonly attribute")

    def shortrepr(self) -> Optional[str]:
        return self.op


# ==== AssignExpr family ====


@astnode("parsed")
class AssignExpr(Expr):
    precedence = 0
    target: StrLiteral
    value: Expr


@astnode(">= astcompiled")
class AssignExprLocal(Expr):
    precedence = 0
    target: StrLiteral
    sym: Symbol
    value: Expr


@astnode(">= astcompiled")
class AssignExprCell(Expr):
    precedence = 0
    target: StrLiteral
    target_fqn: Optional[FQN]
    sym: Symbol
    value: Expr


# ====== Stmt hierarchy ======


@astnode
class Stmt(Node):
    pass


@astnode
class Block(Node):
    body: list["Stmt"]

    # the scope as computed by ScopeAnalyzer: this basically serves the role of "debug
    # info" for interactive name resolution (e.g. for spdb).
    # See also:
    #   - AbstractFrame.exec_Block
    #   - W_Traceback._from_py_frames
    #
    # None when "parsed', present when ">= astcompiled"
    scope: Optional[Scope] = field(repr=False, default=None, compare=False)


@astnode
class FuncArg(Node):
    name: str
    type: "Expr"
    kind: FuncParamKind
    _sym: Optional[Symbol] = None  # None when "parsed", present when ">= astcompiled"

    @property
    def sym(self) -> Symbol:
        assert self._sym is not None
        return self._sym

    def shortrepr(self) -> Optional[str]:
        return f"{self.name} {self.kind}"


@astnode
class FuncDef(Stmt):
    stage: LoweringStage
    color: Color
    kind: FuncKind
    name: str
    args: list[FuncArg]
    return_type: "Expr"
    defaults: list[Expr]
    docstring: Optional[str]
    scoping_rules: ScopingRules
    body: Block
    decorators: list["Expr"]

    # None when "parsed', present when ">= astcompiled"
    _sym: Optional[Symbol] = None
    _frameinfo: Optional[FrameInfo] = field(repr=False, default=None)

    @property
    def frameinfo(self) -> FrameInfo:
        assert self._frameinfo is not None, "frameinfo not set (still at parsed stage?)"
        return self._frameinfo

    @property
    def sym(self) -> Symbol:
        assert self._sym is not None
        return self._sym

    def shortrepr(self) -> Optional[str]:
        return f"{self.color} {self.name}"

    @property
    def prototype_loc(self) -> Loc:
        """
        Return the Loc which corresponds to the func prototype, i.e. from the
        'def' until the return type.
        """
        return Loc.combine(self.loc, self.return_type.loc)


@astnode("<= astcompiled")
class GenericFuncDef(Stmt):
    """
    If you have this:

        def add[T](x: T, y: T) -> T:
            return x + y

    Then GenericFuncDef represents the "outer" function. Its argument list contains "T".
    The "inner" funcdef is "def __impl(x: T, y: T) -> T: ..."
    """

    name: str
    args: list[FuncArg]
    inner: FuncDef
    _frameinfo: Optional[FrameInfo] = field(repr=False, default=None)

    @property
    def frameinfo(self) -> FrameInfo:
        assert self._frameinfo is not None, "frameinfo not set (still at parsed stage?)"
        return self._frameinfo

    def shortrepr(self) -> Optional[str]:
        return self.name


@astnode
class ClassDef(Stmt):
    body_loc: Loc
    name: str
    kind: ClassKind
    docstring: Optional[str]
    body: Block

    _sym: Optional[Symbol] = None  # None when "parsed", present when ">= astcompiled"
    _frameinfo: Optional[FrameInfo] = field(repr=False, default=None)

    @property
    def frameinfo(self) -> FrameInfo:
        assert self._frameinfo is not None, "frameinfo not set (still at parsed stage?)"
        return self._frameinfo

    @property
    def sym(self) -> Symbol:
        assert self._sym is not None
        return self._sym

    def shortrepr(self) -> Optional[str]:
        return f"{self.kind} {self.name}"


@astnode("<= astcompiled")
class GenericClassDef(Stmt):
    """
    If you have this:

        @struct
        class Point[T]:
            x: T
            y: T

    Then GenericClassDef represents the "outer" function. Its argument list contains "T".
    """

    name: str
    args: list[FuncArg]
    inner: ClassDef
    _frameinfo: Optional[FrameInfo] = field(repr=False, default=None)

    @property
    def frameinfo(self) -> FrameInfo:
        assert self._frameinfo is not None, "frameinfo not set (still at parsed stage?)"
        return self._frameinfo

    def shortrepr(self) -> Optional[str]:
        return self.name


@astnode
class Pass(Stmt):
    pass


@astnode
class Return(Stmt):
    value: Expr


@astnode
class VarDef(Stmt):
    kind: Optional[VarKind]
    name: StrLiteral
    type: Expr
    value: Optional[Expr]
    _sym: Optional[Symbol] = None  # None when "parsed", present when ">= astcompiled"

    @property
    def sym(self) -> Symbol:
        assert self._sym is not None
        return self._sym


@astnode
class StmtExpr(Stmt):
    """
    An expr used as a statement
    """

    value: Expr


# ==== Assign family ====


@astnode
class AssignTarget(Node):
    @abstractmethod
    def flatten(self) -> Iterator[StrLiteral]: ...


@astnode
class SingleTarget(AssignTarget):
    name: StrLiteral

    def flatten(self) -> Iterator[StrLiteral]:
        yield self.name


@astnode
class UnpackTarget(AssignTarget):
    targets: Sequence[AssignTarget]

    def flatten(self) -> Iterator[StrLiteral]:
        for target in self.targets:
            yield from target.flatten()


@astnode("parsed")
class Assign(Stmt):
    target: AssignTarget
    value: Expr


@astnode("parsed")
class AugAssign(Stmt):
    op: str
    target: StrLiteral
    value: Expr

    def shortrepr(self) -> Optional[str]:
        return self.op


@astnode(">= astcompiled")
class AssignLocal(Stmt):
    expr: AssignExprLocal

    @classmethod
    def make(cls, loc: Loc, sym: Symbol, value: "Expr", w_T: "W_Type") -> "AssignLocal":
        """
        Build a typed assignment to the local variable `sym`, as emitted by redshift
        and linearize.
        """
        target = StrLiteral(loc, sym.slot_name).as_typed_node()
        assign = AssignExprLocal(loc, target, sym, value, w_T=w_T)
        return cls(loc, assign)


@astnode(">= astcompiled")
class AssignCell(Stmt):
    expr: AssignExprCell


@astnode(">= astcompiled")
class AssignUnpack(Stmt):
    targets: Sequence[StrLiteral]
    value: NameLocalDirect


# ==== /Assign family ====


@astnode
class SetAttr(Stmt):
    target: Expr
    attr: StrLiteral
    value: Expr


@astnode("parsed")
class AugSetAttr(Stmt):
    target: Expr
    attr: StrLiteral
    op: str
    value: Expr


@astnode
class SetItem(Stmt):
    target: Expr
    args: list[Expr]
    value: Expr


@astnode("parsed")
class AugSetItem(Stmt):
    target: Expr
    args: list[Expr]
    op: str
    value: Expr


@astnode
class If(Stmt):
    test: Expr
    then: Block
    else_: Block
    # optional comment printed by the backends. Used to hold e.g. "unrolled #0"
    comment: Optional[str] = None

    @property
    def has_else(self) -> bool:
        return len(self.else_.body) > 0


@astnode
class While(Stmt):
    test: Expr
    body: Block


@astnode("parsed")
class For(Stmt):
    target: StrLiteral
    iter: Expr
    body: Block


@astnode("<= astcompiled")
class ForUnroll(Stmt):
    target: StrLiteral
    iter: Expr
    body: Block
    _target_sym: Optional[Symbol] = (
        None  # None when "parsed", present when "astcompiled"
    )

    @property
    def target_sym(self) -> Symbol:
        assert self._target_sym is not None
        return self._target_sym


@dataclass
class OpaqueStmt:
    """
    A way to hold a reference to a Stmt without being a Stmt.

    The goal is to be able to reference a Stmt without making it a child of its parent
    node and thus part of the AST: methods such as walk(), visit() and
    assert_valid_at() do not look inside it.

    Used by ResugaredStmt, so we can hold a reference to the surface but keep it
    invisible by default.
    """

    stmt: Stmt


@dataclass
class OpaqueExpr:
    """
    Like OpaqueStmt, but for an Expr. Used by ResugaredExpr.
    """

    expr: Expr


@astnode("<= redshifted")
class ResugaredStmt(Stmt):
    """
    A stmt which can be pretty printed.

    `rule` says which resugaring rule it applies (e.g. "for").
    `surface` keeps the pretty version
    `lowered` contains the lowered stmts produced by astcompile and/or redshift

    NOTE: `surface` is not the original node which come out of parsing. It keeps the
    original shape, but with compiled/redshifted children. Take for example a `For`:
        for i in x:
            <body>

    astcompile desugars it into a `While`; `lowered` contains something like:
        it = iter(<compiled_x>)
        while ...:
            <compiled_body>

    and `surface` contains something like this:
        for i in <compiled_x>:
            <compiled_body>

    Note that `compiled_x` and `compiled_body` are SHARED between the two, i.e. they
    point to the same object. Technically, because of AST is no longer a "tree" but it's
    a DAG.  The invariant that we keep is that it's still a tree as long as for each
    ResugaredStmt and ResugaredExpr, you consider one of the two children (i.e., either
    surface or lowered)
    """

    rule: ResugaringRule
    surface: OpaqueStmt
    lowered: list[Stmt]


@astnode("<= redshifted")
class ResugaredExpr(Expr):
    """
    An expr which can be pretty printed. It is the Expr version of ResugaredStmt.

    `rule` says which resugaring rule it applies (e.g. "inlined-call").
    `surface` keeps the pretty version.
    `lowered` is the expr which is actually evaluated. Its type is the type of the
    ResugaredExpr.

    See the docstring of ResugaredStmt.
    """

    # we cannot set any reasonable `precedence` here, because it depends on whether the
    # SPy backend will choose to print `surface` or `lowered`: SPyBackend does this
    # logic inside `precedence_of()`.
    precedence = -1
    rule: ResugaringRule
    surface: OpaqueExpr
    lowered: Expr


@astnode
class Raise(Stmt):
    exc: Expr


@astnode
class Assert(Stmt):
    test: Expr
    msg: Optional[Expr]


@astnode
class Break(Stmt):
    pass


@astnode
class Continue(Stmt):
    pass


@astnode
class Global(Stmt):
    names: list[str]


@astnode
class Nonlocal(Stmt):
    names: list[str]


@astnode(">= astcompiled")
class Const(Expr):
    """
    Hold a primitive wrapped constant.

    It's similar to ast.Literal, but the former is created only by the parser and
    carries a .value which is an arbitrary Python object, while Const carries a SPy
    *wrapped* object.

    ast.Const is produced during redshift and always has w_T set.
    """

    precedence = 100  # the highest
    w_val: "W_Object"

    def shortrepr(self) -> Optional[str]:
        return repr(self.w_val)


@astnode(">= astcompiled")
class FQNConst(Expr):
    precedence = 100  # the highest
    fqn: FQN


@astnode("<= redshifted")
class BlockExpr(Expr):
    """
    A block of stmts which evaluates to a single Expr.

    This Node is mostly produced by ASTFrame and Doppler as an internal IR node.

    For testing purposes, you can use the special __block__ function:

    myvar = __block__('''
            x = 1
            x += 3
            x
            ''')
    """

    precedence = 100
    body: list[Stmt]
    value: Expr
