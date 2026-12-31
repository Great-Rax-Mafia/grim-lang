"""Semantic type model and C mapping."""

from dataclasses import dataclass
from typing import Optional

C_KEYWORDS = {
    "auto", "break", "case", "char", "const", "continue", "default", "do",
    "double", "else", "enum", "extern", "float", "for", "goto", "if",
    "inline", "int", "long", "register", "restrict", "return", "short",
    "signed", "sizeof", "static", "struct", "switch", "typedef", "union",
    "unsigned", "void", "volatile", "while", "_Alignas", "_Alignof",
    "_Atomic", "_Bool", "_Complex", "_Generic", "_Imaginary", "_Noreturn",
    "_Static_assert", "_Thread_local", "bool", "true", "false", "NULL",
}

# Names generated C code relies on. User identifiers that collide get a suffix.
RUNTIME_NAMES = {
    "string", "grim_bool", "grim_char",
    "i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64",
    "f16", "f32", "f64", "main",
}


def c_ident(name: str) -> str:
    if name in C_KEYWORDS or name in RUNTIME_NAMES:
        return "grim_kw_" + name
    return name


@dataclass(frozen=True)
class Type:
    pass


@dataclass(frozen=True)
class PrimType(Type):
    name: str


@dataclass(frozen=True)
class StructType(Type):
    name: str
    args: tuple = ()
    template: Optional[str] = None


@dataclass(frozen=True)
class EnumType(Type):
    name: str


@dataclass(frozen=True)
class TypeVar(Type):
    name: str


@dataclass(frozen=True)
class FuncType(Type):
    params: tuple
    ret: Type


@dataclass(frozen=True)
class PointerType(Type):
    inner: Type


@dataclass(frozen=True)
class ArrayType(Type):
    inner: Type
    count: int


VOID = PrimType("void")
BOOL = PrimType("bool")
CHAR = PrimType("char")
STRING = PrimType("string")

PRIMS = {
    name: PrimType(name)
    for name in (
        "i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64",
        "f16", "f32", "f64", "bool", "char", "string", "void",
    )
}

C_PRIM = {
    "i8": "i8", "i16": "i16", "i32": "i32", "i64": "i64",
    "u8": "u8", "u16": "u16", "u32": "u32", "u64": "u64",
    "f16": "f16", "f32": "f32", "f64": "f64",
    "bool": "grim_bool", "char": "grim_char", "string": "string",
    "void": "void",
}

SIZES = {
    "i8": 1, "i16": 2, "i32": 4, "i64": 8,
    "u8": 1, "u16": 2, "u32": 4, "u64": 8,
    "f16": 2, "f32": 4, "f64": 8,
    "bool": 1, "char": 4, "string": 24,
}

_INT_RANK = {
    "bool": 0, "i8": 1, "u8": 1, "i16": 2, "u16": 2,
    "i32": 3, "u32": 3, "i64": 4, "u64": 4, "char": 3,
}
_FLOAT_RANK = {"f16": 1, "f32": 2, "f64": 3}


def is_prim(t: Type) -> bool:
    return isinstance(t, PrimType)


def is_void(t: Type) -> bool:
    return t == VOID


def is_pointer(t: Type) -> bool:
    return isinstance(t, PointerType)


def is_array(t: Type) -> bool:
    return isinstance(t, ArrayType)


def is_struct_like(t: Type) -> bool:
    return isinstance(t, StructType) or t == STRING


def is_float(t: Type) -> bool:
    return isinstance(t, PrimType) and t.name in _FLOAT_RANK


def is_enum(t: Type) -> bool:
    return isinstance(t, EnumType)


def is_func(t: Type) -> bool:
    return isinstance(t, FuncType)


def is_integer(t: Type) -> bool:
    return isinstance(t, PrimType) and t.name in _INT_RANK


def is_arithmetic(t: Type) -> bool:
    return is_integer(t) or is_float(t)


def is_scalar(t: Type) -> bool:
    return is_arithmetic(t) or is_pointer(t) or is_enum(t) or is_func(t)


def contains_type_var(t: Type) -> bool:
    if isinstance(t, TypeVar):
        return True
    if isinstance(t, PointerType):
        return contains_type_var(t.inner)
    if isinstance(t, ArrayType):
        return contains_type_var(t.inner)
    if isinstance(t, StructType):
        return any(contains_type_var(a) for a in t.args)
    if isinstance(t, FuncType):
        return contains_type_var(t.ret) or any(
            contains_type_var(p) for p in t.params
        )
    return False


def type_name(t: Type) -> str:
    if isinstance(t, PrimType):
        return t.name
    if isinstance(t, StructType):
        if t.args:
            base = t.template or t.name
            return f"{base}<{', '.join(type_name(a) for a in t.args)}>"
        return t.name
    if isinstance(t, EnumType):
        return t.name
    if isinstance(t, FuncType):
        params = ", ".join(type_name(p) for p in t.params)
        return f"fn({params}): {type_name(t.ret)}"
    if isinstance(t, TypeVar):
        return t.name
    if isinstance(t, PointerType):
        return type_name(t.inner) + "*"
    if isinstance(t, ArrayType):
        return f"{type_name(t.inner)}[{t.count}]"
    return "?"


def c_type(t: Type) -> str:
    if isinstance(t, PrimType):
        return C_PRIM[t.name]
    if isinstance(t, StructType):
        return c_ident(t.name)
    if isinstance(t, EnumType):
        return c_ident(t.name)
    if isinstance(t, FuncType):
        return "grim_fnptr_" + mangle_code(t)
    if isinstance(t, PointerType):
        return c_type(t.inner) + "*"
    if isinstance(t, ArrayType):
        return c_type(t.inner)
    raise TypeError(f"cannot map type {t!r}")


def split_array(t: Type):
    dims = []
    while isinstance(t, ArrayType):
        dims.append(t.count)
        t = t.inner
    return t, dims


def mangle_code(t: Type) -> str:
    if isinstance(t, PrimType):
        return t.name
    if isinstance(t, StructType):
        return "S" + t.name
    if isinstance(t, EnumType):
        return "E" + t.name
    if isinstance(t, FuncType):
        params = "_".join(mangle_code(p) for p in t.params) or "void"
        return "F" + mangle_code(t.ret) + "__" + params
    if isinstance(t, TypeVar):
        return "T" + t.name
    if isinstance(t, PointerType):
        return "P" + mangle_code(t.inner)
    if isinstance(t, ArrayType):
        return f"A{t.count}_" + mangle_code(t.inner)
    return "X"


def can_assign(dst: Type, src: Type) -> bool:
    if dst == src:
        return True
    if isinstance(dst, PointerType) and isinstance(src, PointerType):
        if is_void(dst.inner) or is_void(src.inner):
            return True
        return False
    if isinstance(dst, PointerType) and isinstance(src, ArrayType):
        if is_void(dst.inner) or dst.inner == src.inner:
            return True
        return False
    if isinstance(dst, FuncType):
        return isinstance(src, PointerType) and is_void(src.inner)
    if is_arithmetic(dst) and is_arithmetic(src):
        return True
    return False


def conversion_cost(dst: Type, src: Type):
    """Cost of implicitly converting src to dst, or None if impossible."""
    if dst == src:
        return 0
    if isinstance(dst, PointerType) and isinstance(src, PointerType):
        if is_void(dst.inner) or is_void(src.inner):
            return 1
        return None
    if isinstance(dst, PointerType) and isinstance(src, ArrayType):
        if is_void(dst.inner) or dst.inner == src.inner:
            return 1
        return None
    if isinstance(dst, FuncType):
        return 1 if isinstance(src, PointerType) and is_void(src.inner) else None
    if is_arithmetic(dst) and is_arithmetic(src):
        return 2
    return None


def promote_numeric(a: Type, b: Type) -> Type:
    """Approximate C's usual arithmetic conversions."""
    if is_float(a) or is_float(b):
        best = "f16"
        for t in (a, b):
            if is_float(t) and _FLOAT_RANK[t.name] > _FLOAT_RANK[best]:
                best = t.name
        return PRIMS[best]
    if not (is_integer(a) and is_integer(b)):
        return PRIMS["i32"]
    an = a.name
    bn = b.name
    # char/bool promote to i32 in C
    if an in ("char", "bool"):
        an = "i32"
    if bn in ("char", "bool"):
        bn = "i32"
    ar, br = _INT_RANK[an], _INT_RANK[bn]
    if ar > br:
        return PRIMS[an]
    if br > ar:
        return PRIMS[bn]
    # same rank: prefer unsigned
    if an.startswith("u") or bn.startswith("u"):
        return PRIMS["u" + str(SIZES[an] * 8)]
    return PRIMS[an]


def sizeof_type(t: Type):
    """Size in bytes, or None when it depends on C struct layout."""
    if isinstance(t, PrimType):
        return SIZES.get(t.name)
    if isinstance(t, PointerType):
        return 8
    if isinstance(t, ArrayType):
        inner = sizeof_type(t.inner)
        return None if inner is None else inner * t.count
    if isinstance(t, EnumType):
        return 4
    if isinstance(t, FuncType):
        return 8
    return None
