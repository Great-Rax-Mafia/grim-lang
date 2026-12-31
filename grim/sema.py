"""Semantic analysis for GrimLang."""

from collections import defaultdict
import copy
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import ast
from .errors import GrimError
from .parser import PRIMITIVES
from .types import (
    BOOL,
    CHAR,
    PRIMS,
    SIZES,
    STRING,
    VOID,
    ArrayType,
    EnumType,
    FuncType,
    PointerType,
    PrimType,
    StructType,
    Type,
    TypeVar,
    can_assign,
    conversion_cost,
    c_ident,
    is_arithmetic,
    is_enum,
    is_float,
    is_func,
    is_integer,
    is_pointer,
    is_scalar,
    is_struct_like,
    contains_type_var,
    is_void,
    mangle_code,
    promote_numeric,
    sizeof_type,
    type_name,
)

U32 = PRIMS["u32"]
U64_T = PRIMS["u64"]
I32 = PRIMS["i32"]
I64 = PRIMS["i64"]
VOID_PTR = PointerType(VOID)
CSTR = PointerType(PRIMS["u8"])


@dataclass
class FieldInfo:
    name: str
    ty: Type
    decl: Optional[ast.FieldDecl]
    c_name: str


@dataclass
class StructInfo:
    name: str
    fields: List[FieldInfo]
    decl: ast.StructDecl
    field_map: Dict[str, FieldInfo] = field(default_factory=dict)
    type_params: List[str] = field(default_factory=list)
    type_args: tuple = ()
    generic_base: Optional[str] = None
    file: str = ""
    indexed_field: Optional[FieldInfo] = None


@dataclass
class EnumInfo:
    name: str
    members: Dict[str, int]
    member_order: List[str]
    decl: ast.EnumDecl
    ty: EnumType
    file: str = ""


@dataclass
class ParamInfo:
    name: str
    ty: Type
    default: Optional[Any]
    decl: Optional[ast.Param]
    c_name: str
    is_const: bool = False


@dataclass
class FnInfo:
    name: str
    params: List[ParamInfo]
    ret: Type
    c_name: str
    decl: Optional[Any]  # FnDecl or ExternFnDecl
    is_builtin: bool = False
    required: int = 0
    is_extern: bool = False
    generic: bool = False
    type_env: Dict[str, Type] = field(default_factory=dict)
    body_resolved: bool = False
    file: str = ""

    def signature(self) -> str:
        parts = []
        for p in self.params:
            text = f"{type_name(p.ty)} {p.name}".strip()
            if p.default is not None:
                text += " = ..."
            parts.append(text)
        return f"{self.name}({', '.join(parts)}) -> {type_name(self.ret)}"


@dataclass
class FnTemplate:
    name: str
    type_params: List[str]
    params: List[ParamInfo]
    ret: Type
    required: int
    decl: ast.FnDecl
    file: str = ""

    def signature(self) -> str:
        parts = []
        for p in self.params:
            parts.append(f"{type_name(p.ty)} {p.name}".strip())
        return f"{self.name}({', '.join(parts)}) -> {type_name(self.ret)}"


@dataclass
class VarInfo:
    name: str
    ty: Optional[Type]
    is_const: bool
    init: Optional[Any]
    decl: Optional[ast.VarDecl]
    is_global: bool
    scope: Optional["Scope"] = None
    c_name: str = ""
    in_progress: bool = False
    const_done: bool = False
    const_value: Optional[int] = None
    file: str = ""


class Scope:
    def __init__(self, parent: Optional["Scope"] = None):
        self.parent = parent
        self.vars: Dict[str, VarInfo] = {}

    def lookup(self, name: str) -> Optional[VarInfo]:
        scope: Optional[Scope] = self
        while scope is not None:
            if name in scope.vars:
                return scope.vars[name]
            scope = scope.parent
        return None

    def declare(self, var: VarInfo, loc: ast.Loc):
        if var.name in self.vars:
            raise GrimError(f"'{var.name}' is already declared in this scope", loc)
        self.vars[var.name] = var


def _c_div(a: int, b: int) -> int:
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def _c_mod(a: int, b: int) -> int:
    return a - _c_div(a, b) * b


class Analyzer:
    def __init__(self, items: List[ast.Node],
                 imports: Optional[Dict[str, set]] = None,
                 roots: Optional[set] = None):
        self.items = items
        self.imports = imports or {}
        self.roots = roots or set()
        self._visible_cache: Dict[str, set] = {}
        self.func_types: set = set()
        self.current_file: Optional[str] = None
        self.in_defer = False
        self.defer_loop_base = 0
        self.breakable_depth = 0
        self.defer_breakable_base = 0
        self.structs: Dict[str, StructInfo] = {}
        self.struct_names = set()
        self.enums: Dict[str, EnumInfo] = {}
        self.enum_names = set()
        self.functions: Dict[str, List[FnInfo]] = defaultdict(list)
        self.fn_templates: Dict[str, List[FnTemplate]] = defaultdict(list)
        self.fn_instances: Dict[Tuple[int, tuple], FnInfo] = {}
        self.builtins: Dict[str, List[FnInfo]] = defaultdict(list)
        self.generic_structs: Dict[str, ast.StructDecl] = {}
        self.struct_instances: Dict[Tuple[str, tuple], StructInfo] = {}
        self.type_env: Dict[str, Type] = {}
        self.globals: Dict[str, VarInfo] = {}
        self.global_order: List[VarInfo] = []
        self.main_fn: Optional[FnInfo] = None
        self.current_fn: Optional[FnInfo] = None
        self.loop_depth = 0
        self.global_scope = Scope(None)

    # ---------------------------------------------------------------- helpers

    @staticmethod
    def error(message: str, loc: ast.Loc):
        raise GrimError(message, loc)

    def visible_files(self, file: str) -> set:
        cached = self._visible_cache.get(file)
        if cached is not None:
            return cached
        starts = {file}
        if file in self.roots:
            # Root files in a unity build act as one import group.
            starts |= self.roots
        seen = set()
        stack = list(starts)
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            stack.extend(self.imports.get(current, set()))
        self._visible_cache[file] = seen
        return seen

    def is_visible(self, file: str) -> bool:
        if not file or self.current_file is None:
            return True
        return file in self.visible_files(self.current_file)

    def visible_function_list(self, name: str) -> List[FnInfo]:
        return [
            fn for fn in self.functions.get(name, [])
            if self.is_visible(fn.file) and not fn.generic
        ]

    @staticmethod
    def function_pointer_type(fn: FnInfo) -> FuncType:
        return FuncType(tuple(p.ty for p in fn.params), fn.ret)

    @staticmethod
    def function_matches_type(fn: FnInfo, ft: FuncType) -> bool:
        if fn.ret != ft.ret or len(fn.params) != len(ft.params):
            return False
        return all(
            p.ty == expected for p, expected in zip(fn.params, ft.params)
        )

    def resolve_function_value(
        self, name: str, expected: Optional[Type], loc: ast.Loc
    ) -> Optional[FnInfo]:
        candidates = self.visible_function_list(name)
        if not candidates:
            return None
        if expected is None:
            if len(candidates) == 1:
                return candidates[0]
            self.error(
                f"function '{name}' is overloaded; a function-pointer type is required",
                loc,
            )
        if not isinstance(expected, FuncType):
            return None
        matches = [
            fn for fn in candidates if self.function_matches_type(fn, expected)
        ]
        if not matches:
            self.error(
                f"no function '{name}' matches function type {type_name(expected)}",
                loc,
            )
        if len(matches) > 1:
            self.error(
                f"ambiguous function value '{name}' for {type_name(expected)}",
                loc,
            )
        return matches[0]

    def bare_function_name(self, expr: Any, scope: Scope) -> Optional[str]:
        if isinstance(expr, ast.Ident):
            if self.lookup_var(scope, expr.name) is not None:
                return None
            if expr.name in self.builtins:
                return None
            if self.visible_function_list(expr.name):
                return expr.name
            return None
        if (
            isinstance(expr, ast.Unary)
            and expr.op == "&"
            and isinstance(expr.operand, ast.Ident)
        ):
            return self.bare_function_name(expr.operand, scope)
        return None

    def is_bare_function_value(self, expr: Any, scope: Scope) -> bool:
        return self.bare_function_name(expr, scope) is not None

    def function_value_matches(self, expr: Any, scope: Scope, ft: Type) -> bool:
        if not isinstance(ft, FuncType):
            return False
        name = self.bare_function_name(expr, scope)
        if name is None:
            return False
        return any(
            self.function_matches_type(fn, ft)
            for fn in self.visible_function_list(name)
        )

    def lookup_var(self, scope: Optional[Scope], name: str) -> Optional[VarInfo]:
        if scope is not None:
            var = scope.lookup(name)
            if var is not None:
                return var
        var = self.globals.get(name)
        if var is not None and self.is_visible(var.file):
            return var
        return None

    def candidates(self, name: str) -> List[FnInfo]:
        user = [
            fn for fn in self.functions.get(name, [])
            if self.is_visible(fn.file)
        ]
        user_sigs = {tuple(p.ty for p in f.params) for f in user}
        result = list(user)
        for fn in self.builtins.get(name, []):
            if tuple(p.ty for p in fn.params) not in user_sigs:
                result.append(fn)
        return result

    def check_decl_name(self, name: str, loc: ast.Loc, what: str = "identifier"):
        if name in PRIMITIVES:
            self.error(f"cannot use built-in type name '{name}' as a {what}", loc)
        if name in self.struct_names or name in self.enum_names:
            self.error(f"cannot use type name '{name}' as a {what}", loc)
        if name.startswith("grim_"):
            self.error(
                f"names starting with 'grim_' are reserved for the runtime ({what} '{name}')",
                loc,
            )

    # ------------------------------------------------------------- type utils

    def resolve_type_expr(self, te: Any) -> Type:
        if isinstance(te, ast.FuncTypeExpr):
            params = tuple(self.resolve_type_expr(p) for p in te.params)
            ret = self.resolve_type_expr(te.ret) if te.ret is not None else VOID
            for p in params:
                if is_void(p):
                    self.error(
                        "function type parameters cannot have type void (use void*)",
                        te.loc,
                    )
            ft = FuncType(params, ret)
            if not contains_type_var(ft):
                self.func_types.add(ft)
            return ft
        if te.base in self.type_env:
            if te.args:
                self.error(f"type parameter '{te.base}' cannot take type arguments", te.loc)
            base = self.type_env[te.base]
        elif te.base == "nullptr":
            if te.pointers:
                self.error("'nullptr' is already a pointer type", te.loc)
            if te.args:
                self.error("'nullptr' cannot take type arguments", te.loc)
            base: Type = VOID_PTR
        elif te.base == "cstr":
            if te.pointers:
                self.error("'cstr' is already a pointer type", te.loc)
            if te.args:
                self.error("'cstr' cannot take type arguments", te.loc)
            base: Type = CSTR
        elif te.base in PRIMITIVES:
            if te.args:
                self.error(f"primitive type '{te.base}' cannot take type arguments", te.loc)
            base: Type = PRIMS[te.base]
        elif te.base in self.enums:
            info = self.enums[te.base]
            if not self.is_visible(info.file):
                self.error(f"type '{te.base}' is not visible", te.loc)
            if te.args:
                self.error(f"enum type '{te.base}' cannot take type arguments", te.loc)
            base = info.ty
        elif te.base in self.generic_structs:
            template = self.generic_structs[te.base]
            if not self.is_visible(template.loc.file):
                self.error(f"type '{te.base}' is not visible", te.loc)
            if not te.args:
                self.error(f"generic type '{te.base}' requires type arguments", te.loc)
            args = tuple(self.resolve_type_expr(a) for a in te.args)
            if any(contains_type_var(a) for a in args):
                base = StructType(te.base, args, te.base)
            else:
                base = self.instantiate_struct(te.base, args, te.loc)
        elif te.base in self.structs:
            if not self.is_visible(self.structs[te.base].file):
                self.error(f"type '{te.base}' is not visible", te.loc)
            if te.args:
                self.error(f"type '{te.base}' is not generic", te.loc)
            base = StructType(te.base)
        else:
            self.error(f"unknown type '{te.base}'", te.loc)
            raise AssertionError
        for _ in range(te.pointers):
            base = PointerType(base)
        return base

    def instantiate_struct(self, base_name: str, args: Tuple[Type, ...],
                           loc: ast.Loc) -> StructType:
        template = self.generic_structs[base_name]
        if len(args) != len(template.type_params):
            self.error(
                f"type '{base_name}' expects {len(template.type_params)} type "
                f"argument(s), got {len(args)}",
                loc,
            )
        key = base_name + "__" + "_".join(mangle_code(a) for a in args)
        if key in self.structs:
            return StructType(key, args, base_name)
        info = StructInfo(
            key, [], template,
            type_params=list(template.type_params), type_args=args,
            generic_base=base_name, file=template.loc.file,
        )
        self.structs[key] = info
        saved_env = self.type_env
        saved_file = self.current_file
        self.type_env = dict(zip(template.type_params, args))
        self.current_file = template.loc.file
        try:
            self.populate_struct_fields(info)
        finally:
            self.type_env = saved_env
            self.current_file = saved_file
        return StructType(key, args, base_name)

    def populate_struct_fields(self, info: StructInfo):
        seen = set()
        fields: List[FieldInfo] = []
        indexed_field: Optional[FieldInfo] = None
        for fdecl in info.decl.fields:
            if fdecl.name.startswith("grim_"):
                self.error(
                    "names starting with 'grim_' are reserved for the runtime",
                    fdecl.loc,
                )
            if fdecl.name in seen:
                self.error(f"duplicate field '{fdecl.name}' in struct '{info.name}'",
                           fdecl.loc)
            seen.add(fdecl.name)
            ty = self.resolve_decl_type(fdecl.type, fdecl.array_size, None)
            if is_void(ty):
                self.error("struct fields cannot have type void", fdecl.loc)
            if fdecl.is_indexed:
                if indexed_field is not None:
                    self.error(
                        f"struct '{info.name}' may have at most one indexed field",
                        fdecl.loc,
                    )
                if not isinstance(ty, (PointerType, ArrayType)):
                    self.error(
                        "an indexed field must have a pointer or fixed-array type",
                        fdecl.loc,
                    )
                if isinstance(ty, PointerType) and is_void(ty.inner):
                    self.error("an indexed field cannot be void*", fdecl.loc)
                indexed_field = FieldInfo(fdecl.name, ty, fdecl, c_ident(fdecl.name))
            finfo = FieldInfo(fdecl.name, ty, fdecl, c_ident(fdecl.name))
            fields.append(finfo)
            info.field_map[fdecl.name] = finfo
        if not fields:
            self.error(f"struct '{info.name}' must have at least one field", info.decl.loc)
        info.fields = fields
        info.indexed_field = indexed_field

    def resolve_decl_type(
        self, te: ast.TypeExpr, array_size: Optional[ast.Expr], scope: Optional[Scope]
    ) -> Type:
        ty = self.resolve_type_expr(te)
        if array_size is not None:
            if is_void(ty):
                self.error("cannot declare an array of void", te.loc)
            count = self.const_int(array_size, scope, "array size")
            if count <= 0:
                self.error("array size must be greater than zero", array_size.loc)
            ty = ArrayType(ty, count)
        return ty

    def const_int(self, expr: ast.Expr, scope: Optional[Scope], what: str) -> int:
        value = self.eval_const(expr, scope)
        if value is None or not isinstance(value, int):
            self.error(f"{what} must be a constant integer expression", expr.loc)
        return value

    def eval_const(self, expr: Any, scope: Optional[Scope]) -> Optional[Any]:
        if isinstance(expr, ast.IntLit):
            return expr.value
        if isinstance(expr, ast.CharLit):
            return expr.value
        if isinstance(expr, ast.BoolLit):
            return 1 if expr.value else 0
        if isinstance(expr, ast.Unary):
            value = self.eval_const(expr.operand, scope)
            if value is None:
                return None
            if expr.op == "+":
                return value
            if expr.op == "-":
                return -value
            if expr.op == "~":
                return ~value
            return None
        if isinstance(expr, ast.Cast):
            value = self.eval_const(expr.expr, scope)
            if value is None:
                return None
            ty = self.resolve_type_expr(expr.type_expr)
            if is_integer(ty):
                if ty.name == "bool":
                    return 1 if value != 0 else 0
                bits = SIZES[ty.name] * 8
                mask = (1 << bits) - 1
                value &= mask
                if ty.name.startswith("i") and value >= (1 << (bits - 1)):
                    value -= 1 << bits
                return value
            return value
        if isinstance(expr, ast.Binary):
            a = self.eval_const(expr.left, scope)
            if a is None:
                return None
            b = self.eval_const(expr.right, scope)
            if b is None:
                return None
            try:
                if expr.op == "+":
                    return a + b
                if expr.op == "-":
                    return a - b
                if expr.op == "*":
                    return a * b
                if expr.op == "/":
                    if b == 0:
                        self.error("division by zero in constant expression", expr.loc)
                    return _c_div(a, b)
                if expr.op == "%":
                    if b == 0:
                        self.error("division by zero in constant expression", expr.loc)
                    return _c_mod(a, b)
                if expr.op == "<<":
                    return a << b
                if expr.op == ">>":
                    return a >> b
                if expr.op == "&":
                    return a & b
                if expr.op == "|":
                    return a | b
                if expr.op == "^":
                    return a ^ b
            except (ValueError, OverflowError):
                return None
            return None
        if isinstance(expr, ast.Field) and isinstance(expr.base, ast.Ident):
            info = self.enums.get(expr.base.name)
            if info is not None and self.is_visible(info.file):
                return info.members.get(expr.name)
            return None
        if isinstance(expr, ast.Ident):
            var = self.lookup_var(scope, expr.name)
            if var is None or not var.is_const or var.init is None:
                return None
            return self.const_value_of(var)
        if isinstance(expr, ast.Sizeof):
            if expr.type_expr is None:
                return None
            ty = self.resolve_type_expr(expr.type_expr)
            size = sizeof_type(ty)
            if size is None:
                self.error(
                    "sizeof of this type is not available in a constant expression",
                    expr.loc,
                )
            return size
        return None

    def const_value_of(self, var: VarInfo) -> Optional[int]:
        if var.const_done:
            return var.const_value
        if var.in_progress:
            self.error(f"circular constant definition involving '{var.name}'",
                       var.decl.loc if var.decl else ast.Loc("?", 0, 0))
        var.in_progress = True
        value = self.eval_const(var.init, var.scope)
        var.in_progress = False
        var.const_done = True
        var.const_value = value if isinstance(value, int) else None
        return var.const_value

    # --------------------------------------------------------------- builtins

    def add_builtin(self, name: str, ret: Type, params: List[Type], c_name: str):
        pinfos = [
            ParamInfo(f"a{i}", ty, None, None, c_ident(f"a{i}"))
            for i, ty in enumerate(params)
        ]
        fn = FnInfo(name, pinfos, ret, c_name, None, True, len(pinfos))
        self.builtins[name].append(fn)

    def register_builtins(self):
        pvoid = VOID_PTR
        self.add_builtin("alloc", pvoid, [U64_T], "grim_alloc")
        self.add_builtin("malloc", pvoid, [U64_T], "grim_malloc_raw")
        self.add_builtin("realloc", pvoid, [pvoid, U64_T], "grim_reallocate")
        self.add_builtin("free", VOID, [pvoid], "grim_free")
        self.add_builtin("memcpy", VOID, [pvoid, pvoid, U64_T], "grim_memcpy")
        self.add_builtin("file_open", pvoid, [STRING, STRING], "grim_file_open")
        self.add_builtin("file_read_all", STRING, [pvoid], "grim_file_read_all")
        self.add_builtin("file_write", BOOL, [pvoid, STRING], "grim_file_write")
        self.add_builtin("file_close", VOID, [pvoid], "grim_file_close")
        self.add_builtin("string_to_cstr", CSTR, [STRING], "grim_string_to_cstr")

        string_ptr = PointerType(STRING)
        self.add_builtin("set", VOID, [string_ptr, STRING], "grim_string_set")
        self.add_builtin("append", VOID, [string_ptr, STRING], "grim_string_append")
        self.add_builtin("clear", VOID, [string_ptr], "grim_string_clear")
        self.add_builtin("clone", STRING, [string_ptr], "grim_string_clone")
        self.add_builtin("equals", BOOL, [string_ptr, STRING], "grim_string_equals")
        self.add_builtin("length", U64_T, [string_ptr], "grim_string_length")
        self.add_builtin("substring", STRING, [string_ptr, U64_T, U64_T], "grim_string_substring")
        self.add_builtin("to_cstr", CSTR, [string_ptr], "grim_string_to_cstr_ref")

        ints = ["i8", "i16", "i32", "i64"]
        uints = ["u8", "u16", "u32", "u64"]
        floats = ["f16", "f32", "f64"]
        for label, newline in (("print", False), ("println", True)):
            base = "grim_println_" if newline else "grim_print_"
            for ty_name in ints:
                self.add_builtin(label, VOID, [PRIMS[ty_name]], base + "i64")
            for ty_name in uints:
                self.add_builtin(label, VOID, [PRIMS[ty_name]], base + "u64")
            for ty_name in floats:
                self.add_builtin(label, VOID, [PRIMS[ty_name]], base + "f64")
            self.add_builtin(label, VOID, [BOOL], base + "bool")
            self.add_builtin(label, VOID, [CHAR], base + "char")
            self.add_builtin(label, VOID, [STRING], base + "string")
            self.add_builtin(label, VOID, [pvoid], base + "ptr")
        for info in self.enums.values():
            self.add_builtin("print", VOID, [info.ty], "grim_print_i64")
            self.add_builtin("println", VOID, [info.ty], "grim_println_i64")

    # ----------------------------------------------------------------- passes

    def run(self) -> "Analyzer":
        self.collect_enums()
        self.collect_structs()
        self.collect_globals()
        self.resolve_struct_fields()
        self.check_struct_cycles()
        self.collect_functions()
        self.resolve_global_types()
        self.register_builtins()
        self.resolve_defaults()
        self.resolve_globals_init()
        self.resolve_function_bodies()
        return self

    def collect_enums(self):
        for item in self.items:
            if not isinstance(item, ast.EnumDecl):
                continue
            if item.name in PRIMITIVES:
                self.error(f"cannot redefine built-in type '{item.name}'", item.loc)
            if item.name.startswith("grim_"):
                self.error("names starting with 'grim_' are reserved for the runtime", item.loc)
            if item.name in self.enums or item.name in self.structs or item.name in self.generic_structs:
                self.error(f"enum '{item.name}' is already defined", item.loc)
            if not item.members:
                self.error(f"enum '{item.name}' must have at least one member", item.loc)
            members: Dict[str, int] = {}
            order: List[str] = []
            next_value = 0
            for member in item.members:
                if member.name in members:
                    self.error(
                        f"duplicate enum member '{member.name}' in enum '{item.name}'",
                        member.loc,
                    )
                if member.value is not None:
                    value = self.eval_const(member.value, None)
                    if value is None or not isinstance(value, int):
                        self.error("enum member value must be a constant integer expression",
                                   member.value.loc)
                    next_value = value
                value = next_value
                if value < -(2**31) or value > 2**31 - 1:
                    self.error("enum member value does not fit in i32", member.loc)
                members[member.name] = value
                order.append(member.name)
                next_value += 1
            info = EnumInfo(
                item.name, members, order, item, EnumType(item.name), item.loc.file
            )
            self.enums[item.name] = info
            self.enum_names.add(item.name)

    def collect_structs(self):
        for item in self.items:
            if not isinstance(item, ast.StructDecl):
                continue
            if item.name in PRIMITIVES:
                self.error(f"cannot redefine built-in type '{item.name}'", item.loc)
            if item.name.startswith("grim_"):
                self.error("names starting with 'grim_' are reserved for the runtime", item.loc)
            if item.name in self.structs or item.name in self.generic_structs:
                self.error(f"struct '{item.name}' is already defined", item.loc)
            if item.name in self.enum_names:
                self.error(f"type '{item.name}' is already defined as an enum", item.loc)
            if item.type_params:
                if len(set(item.type_params)) != len(item.type_params):
                    self.error(f"duplicate type parameter in struct '{item.name}'", item.loc)
                for tp in item.type_params:
                    if tp in PRIMITIVES or tp in self.struct_names or tp in self.enum_names or tp.startswith("grim_"):
                        self.error(f"invalid type parameter name '{tp}'", item.loc)
                self.generic_structs[item.name] = item
            else:
                self.structs[item.name] = StructInfo(
                    item.name, [], item, file=item.loc.file
                )
            self.struct_names.add(item.name)

    def collect_globals(self):
        for item in self.items:
            if not isinstance(item, ast.VarDecl):
                continue
            self.check_decl_name(item.name, item.loc, "variable name")
            if item.name in self.globals:
                self.error(f"global '{item.name}' is already defined", item.loc)
            var = VarInfo(
                item.name, None, item.is_const, item.init, item, True,
                scope=None, c_name=c_ident(item.name), file=item.loc.file,
            )
            self.globals[item.name] = var
            self.global_order.append(var)

    def resolve_struct_fields(self):
        for info in list(self.structs.values()):
            saved_file = self.current_file
            self.current_file = info.file
            try:
                self.populate_struct_fields(info)
            finally:
                self.current_file = saved_file

    def _value_dependency(self, ty: Type) -> Optional[str]:
        if isinstance(ty, StructType):
            return ty.name
        if isinstance(ty, ArrayType):
            return self._value_dependency(ty.inner)
        return None

    def check_struct_cycles(self):
        state: Dict[str, int] = {}

        def visit(name: str, stack: List[str]):
            if state.get(name) == 2:
                return
            if state.get(name) == 1:
                cycle = " -> ".join(stack + [name])
                self.error(f"struct layout cycle: {cycle}", self.structs[name].decl.loc)
            state[name] = 1
            for finfo in self.structs[name].fields:
                dep = self._value_dependency(finfo.ty)
                if dep is not None:
                    visit(dep, stack + [name])
            state[name] = 2

        for name in self.structs:
            visit(name, [])

    def collect_fn_template(self, item: ast.FnDecl):
        saved_file = self.current_file
        self.current_file = item.loc.file
        try:
            return self._collect_fn_template(item)
        finally:
            self.current_file = saved_file

    def _collect_fn_template(self, item: ast.FnDecl):
        if item.name == "main":
            self.error("'main' cannot be generic", item.loc)
        if len(set(item.type_params)) != len(item.type_params):
            self.error("duplicate type parameter", item.loc)
        saved_env = self.type_env
        self.type_env = {tp: TypeVar(tp) for tp in item.type_params}
        try:
            ret = self.resolve_type_expr(item.ret) if item.ret is not None else VOID
            params: List[ParamInfo] = []
            seen = set()
            saw_default = False
            for pdecl in item.params:
                self.check_decl_name(pdecl.name, pdecl.loc, "parameter name")
                if pdecl.name in seen:
                    self.error(f"duplicate parameter '{pdecl.name}'", pdecl.loc)
                seen.add(pdecl.name)
                pty = self.resolve_type_expr(pdecl.type)
                if is_void(pty):
                    self.error("parameters cannot have type void (use void*)", pdecl.loc)
                if pdecl.default is not None:
                    saw_default = True
                elif saw_default:
                    self.error("required parameters cannot follow default parameters",
                               pdecl.loc)
                params.append(ParamInfo(
                    pdecl.name, pty, pdecl.default, pdecl,
                    c_ident(pdecl.name), pdecl.is_const,
                ))
        finally:
            self.type_env = saved_env
        required = len([p for p in params if p.default is None])
        tmpl = FnTemplate(
            item.name, list(item.type_params), params, ret, required, item,
            file=item.loc.file,
        )
        self.fn_templates[item.name].append(tmpl)

    def instantiate_function(self, tmpl: FnTemplate,
                             type_args: Tuple[Type, ...]) -> FnInfo:
        key = (id(tmpl), type_args)
        if key in self.fn_instances:
            return self.fn_instances[key]
        if len(type_args) != len(tmpl.type_params):
            self.error(
                f"generic function '{tmpl.name}' expects {len(tmpl.type_params)} "
                f"type argument(s), got {len(type_args)}",
                tmpl.decl.loc,
            )
        env = dict(zip(tmpl.type_params, type_args))
        clone = copy.deepcopy(tmpl.decl)
        saved_env = self.type_env
        saved_file = self.current_file
        self.type_env = env
        self.current_file = tmpl.file
        try:
            ret = self.resolve_type_expr(clone.ret) if clone.ret is not None else VOID
            params: List[ParamInfo] = []
            for pdecl in clone.params:
                pty = self.resolve_type_expr(pdecl.type)
                params.append(ParamInfo(
                    pdecl.name, pty, pdecl.default, pdecl,
                    c_ident(pdecl.name), pdecl.is_const,
                ))
            codes = [mangle_code(p.ty) for p in params]
            type_codes = "_".join(mangle_code(a) for a in type_args)
            c_name = (
                "grim_fn_" + tmpl.name + "__g_" + type_codes + "__" +
                ("_".join(codes) if codes else "void")
            )
            fn = FnInfo(
                tmpl.name, params, ret, c_name, clone, False, tmpl.required,
                is_extern=False, generic=True, type_env=dict(env),
                file=tmpl.file,
            )
            self.fn_instances[key] = fn
            self.functions[tmpl.name].append(fn)
            self.resolve_defaults_for_fn(fn)
        finally:
            self.type_env = saved_env
            self.current_file = saved_file
        return fn

    def collect_functions(self):
        for item in self.items:
            is_extern = isinstance(item, ast.ExternFnDecl)
            if not isinstance(item, (ast.FnDecl, ast.ExternFnDecl)):
                continue
            if item.name.startswith("grim_"):
                self.error("names starting with 'grim_' are reserved for the runtime", item.loc)
            if isinstance(item, ast.FnDecl) and item.type_params:
                self.collect_fn_template(item)
                continue
            saved_file = self.current_file
            self.current_file = item.loc.file
            try:
                ret = self.resolve_type_expr(item.ret) if item.ret is not None else VOID
            except Exception:
                self.current_file = saved_file
                raise
            params: List[ParamInfo] = []
            seen = set()
            saw_default = False
            for pdecl in item.params:
                self.check_decl_name(pdecl.name, pdecl.loc, "parameter name")
                if pdecl.name in seen:
                    self.error(f"duplicate parameter '{pdecl.name}'", pdecl.loc)
                seen.add(pdecl.name)
                pty = self.resolve_type_expr(pdecl.type)
                if is_void(pty):
                    self.error("parameters cannot have type void (use void*)", pdecl.loc)
                if pdecl.default is not None:
                    saw_default = True
                elif saw_default:
                    self.error("required parameters cannot follow default parameters",
                               pdecl.loc)
                params.append(ParamInfo(
                    pdecl.name, pty, pdecl.default, pdecl,
                    c_ident(pdecl.name), pdecl.is_const,
                ))
            key = tuple(p.ty for p in params)
            for other in self.functions.get(item.name, []):
                if tuple(p.ty for p in other.params) == key:
                    self.error(
                        f"duplicate function signature: {other.signature()}", item.loc
                    )
                if is_extern and other.is_extern:
                    self.error(f"duplicate extern function '{item.name}'", item.loc)
            self.current_file = saved_file
            required = len([p for p in params if p.default is None])
            if item.name == "main":
                if is_extern:
                    self.error("'main' cannot be an extern function", item.loc)
                if self.main_fn is not None:
                    self.error("only one 'main' function is allowed", item.loc)
                if params:
                    self.error("'main' must not take parameters", item.loc)
                if ret not in (VOID, I32):
                    self.error("'main' must return void or i32", item.loc)
                c_name = "grim_user_main"
            elif is_extern:
                c_name = item.name
            else:
                codes = [mangle_code(p.ty) for p in params]
                c_name = "grim_fn_" + item.name + "__" + (
                    "_".join(codes) if codes else "void"
                )
            fn = FnInfo(
                item.name, params, ret, c_name, item, False, required,
                is_extern=is_extern, file=item.loc.file,
            )
            item.fn_info = fn
            self.functions[item.name].append(fn)
            if item.name == "main":
                self.main_fn = fn

    def resolve_global_types(self):
        for var in self.global_order:
            decl = var.decl
            saved_file = self.current_file
            self.current_file = var.file
            try:
                var.ty = self.resolve_decl_type(decl.type, decl.array_size, self.global_scope)
            finally:
                self.current_file = saved_file
            if is_void(var.ty):
                self.error("variables cannot have type void", decl.loc)
            if var.is_const and decl.init is None:
                self.error(f"constant '{decl.name}' must be initialized", decl.loc)

    def resolve_defaults(self):
        for fns in list(self.functions.values()):
            for fn in fns:
                self.resolve_defaults_for_fn(fn)

    def resolve_defaults_for_fn(self, fn: FnInfo):
        saved_env = self.type_env
        saved_file = self.current_file
        self.type_env = fn.type_env
        self.current_file = fn.file
        try:
            for p in fn.params:
                if p.default is None:
                    continue
                default_scope = Scope(None)
                if isinstance(p.default, ast.InitList):
                    self.check_init(p.ty, p.default, default_scope)
                    p.default_ty = p.ty
                    continue
                ty = self.infer(p.default, default_scope, p.ty)
                p.default_ty = ty
                if not can_assign(p.ty, ty):
                    self.error(
                        f"default value for '{p.name}' has type {type_name(ty)}, "
                        f"expected {type_name(p.ty)}",
                        p.default.loc,
                    )
        finally:
            self.type_env = saved_env
            self.current_file = saved_file

    # ------------------------------------------------------------ init lists

    def check_init(self, ty: Type, init: Any, scope: Scope):
        if isinstance(init, ast.InitList):
            self.check_init_list(ty, init, scope)
            return
        value_ty = self.infer(init, scope, ty)
        if not can_assign(ty, value_ty):
            self.error(
                f"cannot initialize {type_name(ty)} with {type_name(value_ty)}",
                init.loc,
            )

    def check_init_list(self, ty: Type, init: ast.InitList, scope: Scope):
        init.ty = ty
        if isinstance(ty, ArrayType):
            if len(init.entries) > ty.count:
                self.error(
                    f"too many initializers for array of {ty.count} elements", init.loc
                )
            for entry in init.entries:
                if entry.name is not None:
                    self.error("array initializers cannot use field designators", entry.loc)
                self.check_init(ty.inner, entry.value, scope)
            return
        if ty == STRING or isinstance(ty, PrimType):
            self.error(f"initializer list is not valid for {type_name(ty)}", init.loc)
        info = self.structs[ty.name]
        seen = set()
        positional = True
        position = 0
        for entry in init.entries:
            if entry.name is not None:
                positional = False
                if entry.name not in info.field_map:
                    self.error(
                        f"struct '{ty.name}' has no field named '{entry.name}'", entry.loc
                    )
                if entry.name in seen:
                    self.error(f"field '{entry.name}' initialized twice", entry.loc)
                seen.add(entry.name)
                finfo = info.field_map[entry.name]
                self.check_init(finfo.ty, entry.value, scope)
            else:
                if not positional:
                    self.error(
                        "positional initializers cannot follow designated initializers",
                        entry.loc,
                    )
                if position >= len(info.fields):
                    self.error(f"too many initializers for struct '{ty.name}'", entry.loc)
                finfo = info.fields[position]
                position += 1
                self.check_init(finfo.ty, entry.value, scope)

    # --------------------------------------------------------------- globals

    def resolve_globals_init(self):
        for var in self.global_order:
            if var.decl.init is None:
                continue
            saved_file = self.current_file
            self.current_file = var.file
            try:
                self.check_init(var.ty, var.decl.init, self.global_scope)
            finally:
                self.current_file = saved_file

    # -------------------------------------------------------------- functions

    def resolve_function_bodies(self):
        while True:
            pending = [
                fn
                for fns in list(self.functions.values())
                for fn in list(fns)
                if not fn.is_extern and not fn.body_resolved
            ]
            if not pending:
                break
            for fn in pending:
                if fn.body_resolved:
                    continue
                self.current_fn = fn
                saved_env = self.type_env
                saved_file = self.current_file
                self.type_env = fn.type_env
                self.current_file = fn.file
                try:
                    scope = Scope(None)
                    for p in fn.params:
                        pvar = VarInfo(
                            p.name, p.ty, p.is_const, None, None, False, scope,
                            p.c_name,
                        )
                        scope.declare(pvar, p.decl.loc if p.decl else fn.decl.loc)
                    self.resolve_block(fn.decl.body, scope, new_scope=False)
                    fn.body_resolved = True
                finally:
                    self.current_fn = None
                    self.type_env = saved_env
                    self.current_file = saved_file

    def resolve_block(self, block: ast.Block, scope: Scope, new_scope: bool = True):
        inner = Scope(scope) if new_scope else scope
        for stmt in block.stmts:
            self.resolve_stmt(stmt, inner)

    def resolve_stmt(self, stmt: Any, scope: Scope):
        if isinstance(stmt, ast.Block):
            self.resolve_block(stmt, scope)
            return
        if isinstance(stmt, ast.Defer):
            if self.in_defer:
                self.error("nested 'defer' is not allowed", stmt.loc)
            if isinstance(stmt.stmt, (ast.VarDeclStmt, ast.VarDeclGroupStmt)):
                self.error(
                    "a deferred statement cannot be a variable declaration",
                    stmt.loc,
                )
            saved_in_defer = self.in_defer
            saved_base = self.defer_loop_base
            saved_break_base = self.defer_breakable_base
            self.in_defer = True
            self.defer_loop_base = self.loop_depth
            self.defer_breakable_base = self.breakable_depth
            try:
                self.resolve_stmt(stmt.stmt, scope)
            finally:
                self.in_defer = saved_in_defer
                self.defer_loop_base = saved_base
                self.defer_breakable_base = saved_break_base
            return
        if isinstance(stmt, ast.VarDeclStmt):
            self.declare_local(stmt.decl, scope)
            return
        if isinstance(stmt, ast.VarDeclGroupStmt):
            for decl in stmt.decls:
                self.declare_local(decl, scope)
            return
        if isinstance(stmt, ast.ExprStmt):
            self.infer(stmt.expr, scope)
            return
        if isinstance(stmt, ast.If):
            cty = self.infer(stmt.cond, scope)
            if not is_scalar(cty):
                self.error("if condition must be a scalar value", stmt.cond.loc)
            self.resolve_stmt(stmt.then, Scope(scope))
            if stmt.otherwise is not None:
                self.resolve_stmt(stmt.otherwise, Scope(scope))
            return
        if isinstance(stmt, ast.While):
            cty = self.infer(stmt.cond, scope)
            if not is_scalar(cty):
                self.error("while condition must be a scalar value", stmt.cond.loc)
            self.loop_depth += 1
            self.breakable_depth += 1
            try:
                self.resolve_stmt(stmt.body, Scope(scope))
            finally:
                self.breakable_depth -= 1
                self.loop_depth -= 1
            return
        if isinstance(stmt, ast.For):
            for_scope = Scope(scope)
            if stmt.init is not None:
                if isinstance(stmt.init, ast.VarDeclStmt):
                    if isinstance(stmt.init.decl.init, ast.InitList):
                        self.error(
                            "initializer lists are not supported in a for-loop initializer",
                            stmt.init.decl.loc,
                        )
                    self.declare_local(stmt.init.decl, for_scope)
                elif isinstance(stmt.init, ast.VarDeclGroupStmt):
                    for decl in stmt.init.decls:
                        if isinstance(decl.init, ast.InitList):
                            self.error(
                                "initializer lists are not supported in a for-loop initializer",
                                decl.loc,
                            )
                        self.declare_local(decl, for_scope)
                else:
                    self.infer(stmt.init.expr, for_scope)
            if stmt.cond is not None:
                cty = self.infer(stmt.cond, for_scope)
                if not is_scalar(cty):
                    self.error("for condition must be a scalar value", stmt.cond.loc)
            if stmt.step is not None:
                self.infer(stmt.step, for_scope)
            self.loop_depth += 1
            self.breakable_depth += 1
            try:
                self.resolve_stmt(stmt.body, Scope(for_scope))
            finally:
                self.breakable_depth -= 1
                self.loop_depth -= 1
            return
        if isinstance(stmt, ast.Switch):
            switch_ty = self.infer(stmt.expr, scope)
            if not (isinstance(switch_ty, EnumType) or is_integer(switch_ty)):
                self.error(
                    "switch expression must be an integer or enum, got "
                    f"{type_name(switch_ty)}",
                    stmt.expr.loc,
                )
            has_default = False
            seen: set = set()
            self.breakable_depth += 1
            try:
                for clause in stmt.cases:
                    if clause.expr is None:
                        if has_default:
                            self.error("duplicate default clause in switch", clause.loc)
                        has_default = True
                    else:
                        value = self.resolve_case_label(clause.expr, switch_ty, scope)
                        clause.value = value
                        if value in seen:
                            self.error(
                                f"duplicate switch case value {value}", clause.loc
                            )
                        seen.add(value)
                    case_scope = Scope(scope)
                    for body_stmt in clause.body:
                        self.resolve_stmt(body_stmt, case_scope)
            finally:
                self.breakable_depth -= 1
            if isinstance(switch_ty, EnumType) and not has_default:
                info = self.enums[switch_ty.name]
                missing = [
                    name for name in info.member_order
                    if info.members[name] not in seen
                ]
                if missing:
                    self.error(
                        f"switch on enum '{switch_ty.name}' is not exhaustive; "
                        f"missing cases: {', '.join(missing)}",
                        stmt.loc,
                    )
            return
        if isinstance(stmt, ast.Return):
            if self.in_defer:
                self.error("cannot return from inside a deferred statement", stmt.loc)
            ret = self.current_fn.ret if self.current_fn else VOID
            if stmt.value is None:
                if not is_void(ret):
                    self.error(
                        f"function must return a value of type {type_name(ret)}",
                        stmt.loc,
                    )
            else:
                if is_void(ret):
                    self.error("void function cannot return a value", stmt.loc)
                if isinstance(stmt.value, ast.InitList):
                    self.check_init(ret, stmt.value, scope)
                    return
                vty = self.infer(stmt.value, scope, ret)
                if not can_assign(ret, vty):
                    self.error(
                        f"cannot return {type_name(vty)} from a function returning "
                        f"{type_name(ret)}",
                        stmt.value.loc,
                    )
            return
        if isinstance(stmt, ast.Break):
            if self.breakable_depth == 0:
                self.error("'break' outside of a loop or switch", stmt.loc)
            if self.in_defer and self.breakable_depth <= self.defer_breakable_base:
                self.error("cannot leave a deferred block", stmt.loc)
            return
        if isinstance(stmt, ast.Continue):
            if self.loop_depth == 0:
                self.error("'continue' outside of a loop", stmt.loc)
            if self.in_defer and self.loop_depth <= self.defer_loop_base:
                self.error("cannot leave a deferred block", stmt.loc)
            return
        if isinstance(stmt, ast.EmptyStmt):
            return
        self.error("internal error: unknown statement", getattr(stmt, "loc", None))

    def resolve_case_label(self, expr: ast.Expr, switch_ty: Type, scope: Scope) -> int:
        if isinstance(switch_ty, EnumType):
            self.infer(expr, scope, switch_ty)
            value = getattr(expr, "enum_value", None)
            if value is None or getattr(expr, "enum_type", None) != switch_ty:
                self.error(
                    "enum switch case must be a constant member of the switch enum",
                    expr.loc,
                )
            return value
        ty = self.infer(expr, scope)
        if not is_integer(ty):
            self.error("switch case must be an integer constant", expr.loc)
        value = self.eval_const(expr, scope)
        if value is None or not isinstance(value, int):
            self.error("switch case must be a constant integer expression", expr.loc)
        return value

    def declare_local(self, decl: ast.VarDecl, scope: Scope):
        self.check_decl_name(decl.name, decl.loc, "variable name")
        ty = self.resolve_decl_type(decl.type, decl.array_size, scope)
        if is_void(ty):
            self.error("variables cannot have type void", decl.loc)
        if decl.is_const and decl.init is None:
            self.error(f"constant '{decl.name}' must be initialized", decl.loc)
        if decl.init is not None:
            self.check_init(ty, decl.init, scope)
        var = VarInfo(
            decl.name, ty, decl.is_const, decl.init, decl, False,
            scope, c_ident(decl.name),
        )
        decl.ty = ty
        decl.var = var
        scope.declare(var, decl.loc)

    # ------------------------------------------------------------ expressions

    def enum_member_value(self, ty: Type, name: str) -> Optional[int]:
        if not isinstance(ty, EnumType):
            return None
        info = self.enums.get(ty.name)
        if info is None or not self.is_visible(info.file):
            return None
        return info.members.get(name)

    def is_bare_enum_member(self, expr: Any, scope: Scope) -> bool:
        if not isinstance(expr, ast.Ident):
            return False
        if self.lookup_var(scope, expr.name) is not None:
            return False
        if expr.name in self.builtins:
            return False
        if any(self.is_visible(fn.file) for fn in self.functions.get(expr.name, [])):
            return False
        return any(
            self.is_visible(info.file) and expr.name in info.members
            for info in self.enums.values()
        )

    def infer(self, expr: Any, scope: Scope, expected: Optional[Type] = None) -> Type:
        ty = self._infer(expr, scope, expected)
        expr.ty = ty
        return ty

    def _infer(self, expr: Any, scope: Scope, expected: Optional[Type] = None) -> Type:
        if isinstance(expr, ast.IntLit):
            ty = I32 if -(2**31) <= expr.value < 2**31 else I64
            expr.ty = ty
            expr.lvalue = False
            return ty
        if isinstance(expr, ast.FloatLit):
            expr.ty = PRIMS["f32"] if expr.suffix in ("f", "F") else PRIMS["f64"]
            expr.lvalue = False
            return expr.ty
        if isinstance(expr, ast.StringLit):
            expr.ty = STRING
            expr.lvalue = False
            return STRING
        if isinstance(expr, ast.CStrLit):
            expr.ty = CSTR
            expr.lvalue = False
            return CSTR
        if isinstance(expr, ast.CharLit):
            expr.ty = CHAR
            expr.lvalue = False
            return CHAR
        if isinstance(expr, ast.BoolLit):
            expr.ty = BOOL
            expr.lvalue = False
            return BOOL
        if isinstance(expr, ast.NullLit):
            expr.ty = VOID_PTR
            expr.lvalue = False
            return VOID_PTR
        if isinstance(expr, ast.Ident):
            var = self.lookup_var(scope, expr.name)
            if var is None:
                function_names = self.visible_function_list(expr.name)
                if isinstance(expected, FuncType) and function_names:
                    fn = self.resolve_function_value(expr.name, expected, expr.loc)
                    if fn is not None:
                        expr.func_info = fn
                        expr.ty = expected
                        expr.lvalue = False
                        expr.readonly = True
                        return expected
                if expr.name in self.builtins or any(
                    self.is_visible(fn.file) for fn in self.functions.get(expr.name, [])
                ):
                    self.error(
                        f"function '{expr.name}' must be called, not used as a value",
                        expr.loc,
                    )
                value = self.enum_member_value(expected, expr.name) if expected else None
                if value is not None:
                    expr.enum_type = expected
                    expr.enum_value = value
                    expr.lvalue = False
                    expr.readonly = True
                    return expected
                self.error(f"unknown identifier '{expr.name}'", expr.loc)
            if var.ty is None:
                self.error(f"type of '{expr.name}' is not known yet", expr.loc)
            expr.var = var
            expr.lvalue = True
            expr.readonly = var.is_const
            return var.ty
        if isinstance(expr, ast.Field):
            if isinstance(expr.base, ast.Ident) and expr.base.name in self.enums:
                info = self.enums[expr.base.name]
                if not self.is_visible(info.file):
                    self.error(f"type '{info.name}' is not visible", expr.base.loc)
                if expr.name not in info.members:
                    self.error(
                        f"enum '{info.name}' has no member named '{expr.name}'",
                        expr.loc,
                    )
                expr.enum_type = info.ty
                expr.enum_value = info.members[expr.name]
                expr.ty = info.ty
                expr.lvalue = False
                expr.readonly = True
                return info.ty
            return self.infer_field(expr, scope)
        if isinstance(expr, ast.Index):
            base_ty = self.infer(expr.base, scope)
            idx_ty = self.infer(expr.index, scope)
            if not is_integer(idx_ty):
                self.error("index must be an integer", expr.index.loc)
            if isinstance(base_ty, ArrayType):
                expr.ty = base_ty.inner
                expr.lvalue = getattr(expr.base, "lvalue", False)
                expr.readonly = getattr(expr.base, "readonly", False)
                return expr.ty
            if isinstance(base_ty, StructType):
                info = self.structs.get(base_ty.name)
                if info is not None and info.indexed_field is not None:
                    field = info.indexed_field
                    if isinstance(field.ty, PointerType):
                        elem = field.ty.inner
                        expr.lvalue = True
                        expr.readonly = False
                    else:
                        elem = field.ty.inner
                        expr.lvalue = getattr(expr.base, "lvalue", False)
                        expr.readonly = getattr(expr.base, "readonly", False)
                    expr.ty = elem
                    expr.index_field = field
                    return expr.ty
                self.error(f"type {type_name(base_ty)} cannot be indexed", expr.base.loc)
            if isinstance(base_ty, PointerType):
                expr.ty = base_ty.inner
                expr.lvalue = True
                expr.readonly = False
                return expr.ty
            if base_ty == STRING:
                expr.ty = CHAR
                expr.lvalue = getattr(expr.base, "lvalue", False)
                expr.readonly = getattr(expr.base, "readonly", False)
                expr.string_access = True
                return CHAR
            self.error(f"type {type_name(base_ty)} cannot be indexed", expr.base.loc)
        if isinstance(expr, ast.Unary):
            return self.infer_unary(expr, scope, expected)
        if isinstance(expr, ast.Postfix):
            ty = self.infer(expr.operand, scope)
            if getattr(expr.operand, "readonly", False):
                self.error("cannot modify a constant value", expr.loc)
            if not getattr(expr.operand, "lvalue", False):
                self.error("operand of ++/-- must be an lvalue", expr.loc)
            if not (is_arithmetic(ty) or is_pointer(ty)):
                self.error("operand of ++/-- must be numeric or a pointer", expr.loc)
            expr.ty = ty
            return ty
        if isinstance(expr, ast.Binary):
            return self.infer_binary(expr, scope)
        if isinstance(expr, ast.Assign):
            return self.infer_assign(expr, scope)
        if isinstance(expr, ast.Ternary):
            cty = self.infer(expr.cond, scope)
            if not is_scalar(cty):
                self.error("conditional expression test must be scalar", expr.cond.loc)
            aty = self.infer(expr.then, scope, expected)
            bty = self.infer(expr.otherwise, scope, expected)
            if can_assign(aty, bty):
                expr.ty = aty
            elif can_assign(bty, aty):
                expr.ty = bty
            else:
                self.error(
                    f"incompatible conditional branches: {type_name(aty)} and "
                    f"{type_name(bty)}",
                    expr.loc,
                )
            expr.lvalue = False
            return expr.ty
        if isinstance(expr, ast.Cast):
            target = self.resolve_type_expr(expr.type_expr)
            if is_void(target):
                self.error("cannot cast to void", expr.loc)
            src = self.infer(expr.expr, scope, target if isinstance(target, EnumType) else None)
            if is_struct_like(target) or is_struct_like(src):
                self.error(
                    f"cannot cast between {type_name(src)} and {type_name(target)}",
                    expr.loc,
                )
            if not (is_scalar(target) and is_scalar(src)):
                self.error(
                    f"cannot cast {type_name(src)} to {type_name(target)}", expr.loc
                )
            expr.ty = target
            expr.cast_ty = target
            expr.lvalue = False
            expr.readonly = False
            return target
        if isinstance(expr, ast.Sizeof):
            if expr.type_expr is not None:
                ty = self.resolve_type_expr(expr.type_expr)
                if is_void(ty):
                    self.error("cannot take sizeof(void)", expr.loc)
            else:
                ty = self.infer(expr.expr, scope)
                if is_void(ty):
                    self.error("cannot take sizeof(void)", expr.loc)
            expr.ty = U64_T
            expr.sizeof_ty = ty
            expr.lvalue = False
            return expr.ty
        if isinstance(expr, ast.Call):
            var = self.lookup_var(scope, expr.name)
            if var is not None and isinstance(var.ty, FuncType):
                ty = self.resolve_funcptr_call(expr, var, expr.args, scope)
                expr.ty = ty
                expr.lvalue = False
                return ty
            if expr.name in ("print", "println") and len(expr.args) != 1:
                self.resolve_variadic_print(expr, expr.name, expr.args, scope)
                expr.ty = VOID
                expr.lvalue = False
                return VOID
            self.resolve_call(expr, expr.name, expr.args, scope, None)
            expr.ty = expr.fn_info.ret
            expr.lvalue = False
            return expr.ty
        if isinstance(expr, ast.MethodCall):
            recv_ty = self.infer(expr.recv, scope)
            struct_ty = None
            recv_is_ptr = False
            if isinstance(recv_ty, PointerType) and is_struct_like(recv_ty.inner):
                struct_ty = recv_ty.inner
                recv_is_ptr = True
            elif is_struct_like(recv_ty):
                struct_ty = recv_ty
            if struct_ty is not None and struct_ty != STRING:
                info = self.structs.get(struct_ty.name)
                finfo = info.field_map.get(expr.name) if info is not None else None
                if finfo is not None and isinstance(finfo.ty, FuncType):
                    self.resolve_funcptr_args(expr, finfo.ty, expr.args, scope)
                    expr.is_funcptr_field = True
                    expr.funcptr_field = finfo
                    expr.recv_is_pointer = recv_is_ptr
                    expr.ty = finfo.ty.ret
                    expr.lvalue = False
                    return expr.ty
            self.resolve_call(expr, expr.name, expr.args, scope, expr.recv)
            expr.ty = expr.fn_info.ret
            expr.lvalue = False
            return expr.ty
        if isinstance(expr, ast.CallExpr):
            callee_ty = self.infer(expr.callee, scope)
            if not isinstance(callee_ty, FuncType):
                self.error(
                    f"type {type_name(callee_ty)} is not callable", expr.callee.loc
                )
            self.resolve_funcptr_args(expr, callee_ty, expr.args, scope)
            expr.ty = callee_ty.ret
            expr.lvalue = False
            return expr.ty
        if isinstance(expr, ast.InitList):
            self.error("initializer list is not valid in this context", expr.loc)
        self.error(f"internal error: unknown expression {type(expr).__name__}",
                   getattr(expr, "loc", None))

    def infer_field(self, expr: ast.Field, scope: Scope) -> Type:
        base_ty = self.infer(expr.base, scope)
        is_ptr = isinstance(base_ty, PointerType)
        if is_ptr:
            inner = base_ty.inner
            if not is_struct_like(inner):
                self.error(
                    f"cannot access field '{expr.name}' on {type_name(base_ty)}",
                    expr.base.loc,
                )
            struct_ty = inner
        else:
            if not is_struct_like(base_ty):
                self.error(
                    f"cannot access field '{expr.name}' on {type_name(base_ty)}",
                    expr.base.loc,
                )
            struct_ty = base_ty
        expr.base_is_pointer = is_ptr
        if struct_ty == STRING:
            if expr.name == "data":
                field_ty = PointerType(CHAR)
            elif expr.name == "len":
                self.error("string length is internal; use .length() instead", expr.loc)
            elif expr.name == "cap":
                self.error("string capacity is internal; use .length() instead", expr.loc)
            else:
                self.error(f"string has no field named '{expr.name}'", expr.loc)
            expr.ty = field_ty
            expr.lvalue = True if is_ptr else getattr(expr.base, "lvalue", False)
            # The raw buffer pointer is exposed for low-level reading, but the
            # runtime owns it; assigning it would defeat string management.
            expr.readonly = True
            return field_ty
        info = self.structs[struct_ty.name]
        finfo = info.field_map.get(expr.name)
        if finfo is None:
            self.error(f"struct '{struct_ty.name}' has no field named '{expr.name}'",
                       expr.loc)
        expr.field_info = finfo
        expr.struct_info = info
        expr.ty = finfo.ty
        expr.lvalue = True if is_ptr else getattr(expr.base, "lvalue", False)
        expr.readonly = False if is_ptr else getattr(expr.base, "readonly", False)
        return finfo.ty

    def infer_unary(
        self, expr: ast.Unary, scope: Scope, expected: Optional[Type] = None
    ) -> Type:
        op = expr.op
        if op == "&":
            fname = self.bare_function_name(expr.operand, scope)
            if fname is not None:
                fn = self.resolve_function_value(
                    fname, expected if isinstance(expected, FuncType) else None, expr.loc
                )
                if fn is not None:
                    result_ty = (
                        expected if isinstance(expected, FuncType)
                        else self.function_pointer_type(fn)
                    )
                    self.infer(expr.operand, scope, result_ty)
                    expr.ty = result_ty
                    expr.lvalue = False
                    expr.readonly = False
                    return result_ty
            ty = self.infer(expr.operand, scope)
            if not getattr(expr.operand, "lvalue", False):
                self.error("operand of '&' must be an lvalue", expr.loc)
            expr.ty = PointerType(ty)
            expr.lvalue = False
            expr.readonly = False
            return expr.ty
        if op == "*":
            ty = self.infer(expr.operand, scope)
            if not isinstance(ty, PointerType):
                self.error(f"cannot dereference {type_name(ty)}", expr.loc)
            if is_void(ty.inner):
                self.error("cannot dereference void*", expr.loc)
            expr.ty = ty.inner
            expr.lvalue = True
            expr.readonly = False
            return expr.ty
        ty = self.infer(expr.operand, scope)
        if op == "!":
            if not is_scalar(ty):
                self.error("operand of '!' must be scalar", expr.loc)
            expr.ty = BOOL
            return BOOL
        if op in ("++", "--"):
            if getattr(expr.operand, "readonly", False):
                self.error("cannot modify a constant value", expr.loc)
            if not getattr(expr.operand, "lvalue", False):
                self.error(f"operand of '{op}' must be an lvalue", expr.loc)
            if not (is_arithmetic(ty) or is_pointer(ty)):
                self.error(f"operand of '{op}' must be numeric or a pointer", expr.loc)
            expr.ty = ty
            return ty
        if op in ("+", "-"):
            if not is_arithmetic(ty):
                self.error(f"operand of unary '{op}' must be numeric", expr.loc)
            expr.ty = ty if is_float(ty) else promote_numeric(ty, I32)
            return expr.ty
        if op == "~":
            if not is_integer(ty):
                self.error("operand of '~' must be an integer", expr.loc)
            expr.ty = promote_numeric(ty, I32)
            return expr.ty
        self.error(f"internal error: unknown unary operator {op}", expr.loc)
        raise AssertionError

    def infer_binary(self, expr: ast.Binary, scope: Scope) -> Type:
        op = expr.op
        left_bare = self.is_bare_enum_member(expr.left, scope)
        if op in ("==", "!=") and left_bare and not self.is_bare_enum_member(expr.right, scope):
            b = self.infer(expr.right, scope)
            a = self.infer(expr.left, scope, b if isinstance(b, EnumType) else None)
        else:
            a = self.infer(expr.left, scope)
            b = self.infer(
                expr.right, scope,
                a if isinstance(a, (EnumType, FuncType)) else None,
            )
        if op in ("&&", "||"):
            if not is_scalar(a) or not is_scalar(b):
                self.error(f"operands of '{op}' must be scalar", expr.loc)
            expr.ty = BOOL
            return BOOL
        if op in ("==", "!=", "<", "<=", ">", ">="):
            if a == STRING or b == STRING:
                self.error(
                    "strings cannot be compared with operators; use .equals(...)",
                    expr.loc,
                )
            if isinstance(a, FuncType) or isinstance(b, FuncType):
                if op not in ("==", "!="):
                    self.error(
                        f"cannot compare {type_name(a)} and {type_name(b)}", expr.loc
                    )
                same_func = (
                    isinstance(a, FuncType) and isinstance(b, FuncType) and a == b
                )
                null_compare = (
                    (isinstance(a, FuncType) and isinstance(b, PointerType) and is_void(b.inner))
                    or (isinstance(b, FuncType) and isinstance(a, PointerType) and is_void(a.inner))
                )
                if not (same_func or null_compare):
                    self.error(
                        f"cannot compare {type_name(a)} and {type_name(b)}", expr.loc
                    )
            elif isinstance(a, EnumType) or isinstance(b, EnumType):
                if not (isinstance(a, EnumType) and isinstance(b, EnumType) and a == b):
                    self.error(
                        f"cannot compare {type_name(a)} and {type_name(b)}", expr.loc
                    )
            elif is_arithmetic(a) and is_arithmetic(b):
                pass
            elif isinstance(a, PointerType) and isinstance(b, PointerType):
                pass
            else:
                self.error(
                    f"cannot compare {type_name(a)} and {type_name(b)}", expr.loc
                )
            expr.ty = BOOL
            return BOOL
        if op == "+":
            if a == STRING and b == STRING:
                expr.ty = STRING
                expr.string_concat = True
                return STRING
            if isinstance(a, PointerType) and is_integer(b):
                expr.ty = a
                return a
            if is_integer(a) and isinstance(b, PointerType):
                expr.ty = b
                return b
        if op == "-":
            if isinstance(a, PointerType) and isinstance(b, PointerType):
                expr.ty = I64
                return I64
            if isinstance(a, PointerType) and is_integer(b):
                expr.ty = a
                return a
        if op in ("+", "-", "*", "/"):
            if not is_arithmetic(a) or not is_arithmetic(b):
                self.error(
                    f"invalid operands for '{op}': {type_name(a)} and {type_name(b)}",
                    expr.loc,
                )
            expr.ty = promote_numeric(a, b)
            return expr.ty
        if op == "%":
            if not is_integer(a) or not is_integer(b):
                self.error("operands of '%' must be integers", expr.loc)
            expr.ty = promote_numeric(a, b)
            return expr.ty
        if op in ("&", "|", "^"):
            if not is_integer(a) or not is_integer(b):
                self.error(f"operands of '{op}' must be integers", expr.loc)
            expr.ty = promote_numeric(a, b)
            return expr.ty
        if op in ("<<", ">>"):
            if not is_integer(a) or not is_integer(b):
                self.error(f"operands of '{op}' must be integers", expr.loc)
            expr.ty = promote_numeric(a, I32)
            return expr.ty
        self.error(f"internal error: unknown binary operator {op}", expr.loc)
        raise AssertionError

    def _check_compound(self, op: str, target_ty: Type, value_ty: Type, loc: ast.Loc):
        base_op = op[:-1]
        if base_op in ("+", "-", "*", "/"):
            if target_ty == STRING and value_ty == STRING and base_op == "+":
                return
            if not is_arithmetic(target_ty) or not is_arithmetic(value_ty):
                self.error(
                    f"invalid operands for '{op}': {type_name(target_ty)} and "
                    f"{type_name(value_ty)}",
                    loc,
                )
        elif base_op == "%":
            if not is_integer(target_ty) or not is_integer(value_ty):
                self.error(f"operands of '{op}' must be integers", loc)
        elif base_op in ("&", "|", "^"):
            if not is_integer(target_ty) or not is_integer(value_ty):
                self.error(f"operands of '{op}' must be integers", loc)
        elif base_op in ("<<", ">>"):
            if not is_integer(target_ty) or not is_integer(value_ty):
                self.error(f"operands of '{op}' must be integers", loc)

    def infer_assign(self, expr: ast.Assign, scope: Scope) -> Type:
        target_ty = self.infer(expr.target, scope)
        if not getattr(expr.target, "lvalue", False):
            self.error("left side of assignment is not an lvalue", expr.target.loc)
        if getattr(expr.target, "readonly", False):
            self.error("cannot assign to a constant value", expr.target.loc)
        if isinstance(expr.value, ast.InitList):
            if expr.op != "=":
                self.error(
                    "initializer lists can only be used with plain '='",
                    expr.value.loc,
                )
            self.check_init(target_ty, expr.value, scope)
            expr.ty = target_ty
            return target_ty
        value_ty = self.infer(
            expr.value, scope, target_ty if expr.op == "=" else None
        )
        if expr.op == "=":
            if not can_assign(target_ty, value_ty):
                self.error(
                    f"cannot assign {type_name(value_ty)} to {type_name(target_ty)}",
                    expr.value.loc,
                )
        else:
            self._check_compound(expr.op, target_ty, value_ty, expr.loc)
            if expr.op == "+=" and target_ty == STRING and value_ty == STRING:
                expr.string_assign = True
        expr.ty = target_ty
        return target_ty

    # ------------------------------------------------------------ call resolution

    def resolve_variadic_print(
        self, node: ast.Call, name: str, arg_nodes: List[ast.Expr], scope: Scope
    ):
        """print(...)/println(...) with zero or multiple arguments."""
        for arg in arg_nodes:
            ty = self.infer(arg, scope)
            if not (
                ty == STRING
                or is_arithmetic(ty)
                or is_enum(ty)
                or is_pointer(ty)
                or isinstance(ty, ArrayType)
            ):
                self.error(f"cannot print value of type {type_name(ty)}", arg.loc)
        node.resolved_args = list(arg_nodes)
        node.variadic_print = name
        node.print_newline = name == "println"
        node.recv_is_pointer = False
        node.is_method = False

    def resolve_funcptr_args(
        self, node: Any, ft: FuncType, arg_nodes: List[ast.Expr], scope: Scope
    ) -> None:
        if len(arg_nodes) != len(ft.params):
            self.error(
                f"function pointer expects {len(ft.params)} argument(s), "
                f"got {len(arg_nodes)}",
                node.loc,
            )
        for arg, expected in zip(arg_nodes, ft.params):
            if isinstance(arg, ast.InitList):
                self.check_init(expected, arg, scope)
                continue
            aty = self.infer(arg, scope, expected)
            if not can_assign(expected, aty):
                self.error(
                    f"cannot pass {type_name(aty)} to function pointer parameter "
                    f"of type {type_name(expected)}",
                    arg.loc,
                )
        node.resolved_args = list(arg_nodes)
        node.is_method = False

    def resolve_funcptr_call(
        self, node: ast.Call, var: VarInfo, arg_nodes: List[ast.Expr], scope: Scope
    ) -> Type:
        ft = var.ty
        if not isinstance(ft, FuncType):
            self.error(f"'{var.name}' is not a function pointer", node.loc)
        self.resolve_funcptr_args(node, ft, arg_nodes, scope)
        node.is_funcptr = True
        node.funcptr_var = var
        node.recv_is_pointer = False
        return ft.ret

    def infer_pattern(self, pattern: Type, actual: Type,
                      bindings: Dict[str, Type]) -> bool:
        if not contains_type_var(pattern):
            return True
        if isinstance(pattern, TypeVar):
            if pattern.name in bindings:
                return bindings[pattern.name] == actual
            bindings[pattern.name] = actual
            return True
        if isinstance(pattern, PointerType):
            return isinstance(actual, PointerType) and self.infer_pattern(
                pattern.inner, actual.inner, bindings
            )
        if isinstance(pattern, ArrayType):
            return (
                isinstance(actual, ArrayType)
                and pattern.count == actual.count
                and self.infer_pattern(pattern.inner, actual.inner, bindings)
            )
        if isinstance(pattern, FuncType):
            if not isinstance(actual, FuncType) or len(pattern.params) != len(actual.params):
                return False
            if not self.infer_pattern(pattern.ret, actual.ret, bindings):
                return False
            for pp, ap in zip(pattern.params, actual.params):
                if not self.infer_pattern(pp, ap, bindings):
                    return False
            return True
        if isinstance(pattern, StructType) and pattern.args:
            if not isinstance(actual, StructType):
                return False
            if (pattern.template or pattern.name) != (actual.template or actual.name):
                return False
            if len(pattern.args) != len(actual.args):
                return False
            for pa, aa in zip(pattern.args, actual.args):
                if not self.infer_pattern(pa, aa, bindings):
                    return False
            return True
        return pattern == actual

    def resolve_call(
        self,
        node: Any,
        name: str,
        arg_nodes: List[ast.Expr],
        scope: Scope,
        receiver: Optional[ast.Expr],
    ):
        recv_arg_ty: Optional[Type] = None
        recv_is_pointer = False
        if receiver is not None:
            recv_ty = self.infer(receiver, scope)
            if isinstance(recv_ty, PointerType) and is_struct_like(recv_ty.inner):
                recv_arg_ty = recv_ty
                recv_is_pointer = True
            elif is_struct_like(recv_ty):
                if not getattr(receiver, "lvalue", False):
                    self.error(
                        "method receiver must be an lvalue so its address can be taken",
                        receiver.loc,
                    )
                recv_arg_ty = PointerType(recv_ty)
                recv_is_pointer = False
            else:
                self.error(
                    f"type {type_name(recv_ty)} has no methods", receiver.loc
                )
        # Initializer-list and unqualified enum arguments have no type of
        # their own; they take the type of the matching parameter and are
        # checked after overload selection.
        offset = 1 if receiver is not None else 0
        arg_types: List[Optional[Type]] = []
        arg_bare: List[bool] = []
        arg_func: List[bool] = []
        for arg in arg_nodes:
            if isinstance(arg, ast.InitList):
                arg_types.append(None)
                arg_bare.append(False)
                arg_func.append(False)
            elif self.is_bare_enum_member(arg, scope):
                arg_types.append(None)
                arg_bare.append(True)
                arg_func.append(False)
            elif self.is_bare_function_value(arg, scope):
                arg_types.append(None)
                arg_bare.append(False)
                arg_func.append(True)
            else:
                arg_types.append(self.infer(arg, scope))
                arg_bare.append(False)
                arg_func.append(False)
        provided = list(arg_types)
        if recv_arg_ty is not None:
            provided.insert(0, recv_arg_ty)

        base_candidates = self.candidates(name)
        generic_candidates: List[FnInfo] = []
        for tmpl in self.fn_templates.get(name, []):
            if not self.is_visible(tmpl.file):
                continue
            if len(provided) > len(tmpl.params):
                continue
            bindings: Dict[str, Type] = {}
            matched = True
            for i, aty in enumerate(provided):
                if aty is None:
                    continue
                if not self.infer_pattern(tmpl.params[i].ty, aty, bindings):
                    matched = False
                    break
            if not matched:
                continue
            if any(tp not in bindings for tp in tmpl.type_params):
                continue
            type_args = tuple(bindings[tp] for tp in tmpl.type_params)
            generic_candidates.append(self.instantiate_function(tmpl, type_args))

        all_candidates = list(base_candidates)
        for candidate in generic_candidates:
            if not any(candidate is known for known in all_candidates):
                all_candidates.append(candidate)
        if receiver is not None:
            all_candidates = [
                fn for fn in all_candidates
                if fn.params and fn.params[0].ty == recv_arg_ty
            ]
        if not all_candidates:
            if receiver is not None:
                self.error(
                    f"no overload of '{name}' takes {type_name(recv_arg_ty)} as "
                    "its first argument",
                    node.loc,
                )
            self.error(f"unknown function '{name}'", node.loc)

        best: Optional[FnInfo] = None
        best_score: Optional[Tuple[int, int]] = None
        tied: List[FnInfo] = []
        for fn in all_candidates:
            nparams = len(fn.params)
            if len(provided) > nparams or len(provided) < fn.required:
                continue
            cost = 0
            ok = True
            for i, aty in enumerate(provided):
                param_ty = fn.params[i].ty
                if aty is None:
                    if i < offset:
                        ok = False
                        break
                    arg = arg_nodes[i - offset]
                    if isinstance(arg, ast.InitList):
                        if not isinstance(param_ty, (StructType, ArrayType)):
                            ok = False
                            break
                    elif arg_func[i - offset]:
                        if not self.function_value_matches(arg, scope, param_ty):
                            ok = False
                            break
                    else:
                        if not isinstance(param_ty, EnumType):
                            ok = False
                            break
                        if self.enum_member_value(param_ty, arg.name) is None:
                            ok = False
                            break
                    continue
                c = conversion_cost(param_ty, aty)
                if c is None:
                    ok = False
                    break
                cost += c
            if not ok:
                continue
            defaults_used = nparams - len(provided)
            score = (defaults_used, cost)
            if best_score is None or score < best_score:
                best = fn
                best_score = score
                tied = [fn]
            elif score == best_score:
                tied.append(fn)

        if best is None:
            sigs = "\n  ".join(fn.signature() for fn in all_candidates)
            shown_parts = []
            for i, t in enumerate(provided):
                if t is not None:
                    shown_parts.append(type_name(t))
                elif i < offset:
                    shown_parts.append(type_name(recv_arg_ty) if recv_arg_ty else "?")
                else:
                    arg = arg_nodes[i - offset]
                    if isinstance(arg, ast.InitList):
                        shown_parts.append("initializer list")
                    elif arg_func[i - offset]:
                        fn_name = self.bare_function_name(arg, scope) or "?"
                        shown_parts.append(f"function value '{fn_name}'")
                    else:
                        shown_parts.append(f"untyped enum member '{arg.name}'")
            shown = ", ".join(shown_parts)
            self.error(
                f"no overload of '{name}' matches arguments ({shown}); "
                f"candidates:\n  {sigs}",
                node.loc,
            )
        if len(tied) > 1:
            sigs = "\n  ".join(fn.signature() for fn in tied)
            self.error(f"ambiguous call to '{name}'; candidates:\n  {sigs}", node.loc)

        for i, arg in enumerate(arg_nodes):
            param_ty = best.params[i + offset].ty
            if isinstance(arg, ast.InitList):
                self.check_init(param_ty, arg, scope)
            elif arg_bare[i] or arg_func[i]:
                self.infer(arg, scope, param_ty)

        final_args = list(arg_nodes)
        for i in range(len(provided), len(best.params)):
            default = best.params[i].default
            if default is None:
                self.error(
                    f"missing argument '{best.params[i].name}' to '{name}'", node.loc
                )
            final_args.append(default)

        node.fn_info = best
        node.resolved_args = final_args
        node.recv_is_pointer = recv_is_pointer
        node.is_method = receiver is not None
        return best
