"""AST node definitions for GrimLang."""

from dataclasses import dataclass, field
from typing import Any, List, Optional, Union


@dataclass
class Loc:
    file: str
    line: int
    col: int

    def __str__(self) -> str:
        return f"{self.file}:{self.line}:{self.col}"


# ---------------------------------------------------------------- type syntax


@dataclass
class TypeExpr:
    """A type as written in source: a base name, generic args, pointer stars."""

    base: str
    pointers: int
    loc: Loc
    args: List["TypeExpr"] = field(default_factory=list)


@dataclass
class FuncTypeExpr:
    """A function-pointer type: fn(param_types): return_type."""

    params: List[TypeExpr]
    ret: Optional[TypeExpr]
    loc: Loc


# --------------------------------------------------------------- declarations


@dataclass
class ImportDecl:
    path: str
    loc: Loc


@dataclass
class StructDecl:
    name: str
    fields: List["FieldDecl"]
    loc: Loc
    type_params: List[str] = field(default_factory=list)


@dataclass
class FieldDecl:
    type: TypeExpr
    name: str
    array_size: Optional["Expr"]
    loc: Loc
    is_indexed: bool = False


@dataclass
class EnumMember:
    name: str
    value: Optional["Expr"]
    loc: Loc


@dataclass
class EnumDecl:
    name: str
    members: List[EnumMember]
    loc: Loc


@dataclass
class Param:
    type: TypeExpr
    name: str
    default: Optional["Expr"]
    loc: Loc
    is_const: bool = False


@dataclass
class FnDecl:
    name: str
    params: List[Param]
    ret: Optional[TypeExpr]
    body: "Block"
    loc: Loc
    type_params: List[str] = field(default_factory=list)


@dataclass
class ExternFnDecl:
    name: str
    params: List[Param]
    ret: Optional[TypeExpr]
    loc: Loc


@dataclass
class VarDecl:
    type: TypeExpr
    name: str
    is_const: bool
    init: Optional[Any]  # Expr or InitList
    array_size: Optional["Expr"]
    loc: Loc


# ------------------------------------------------------------------ statements


@dataclass
class Block:
    stmts: List[Any]
    loc: Loc


@dataclass
class ExprStmt:
    expr: "Expr"
    loc: Loc


@dataclass
class VarDeclStmt:
    decl: VarDecl
    loc: Loc


@dataclass
class VarDeclGroupStmt:
    decls: List[VarDecl]
    loc: Loc


@dataclass
class If:
    cond: "Expr"
    then: "Stmt"
    otherwise: Optional["Stmt"]
    loc: Loc


@dataclass
class SwitchCase:
    expr: Optional["Expr"]  # None for default
    body: List["Stmt"]
    loc: Loc


@dataclass
class Switch:
    expr: "Expr"
    cases: List[SwitchCase]
    loc: Loc


@dataclass
class While:
    cond: "Expr"
    body: "Stmt"
    loc: Loc


@dataclass
class For:
    init: Optional[Any]  # VarDeclStmt / ExprStmt
    cond: Optional["Expr"]
    step: Optional["Expr"]
    body: "Stmt"
    loc: Loc


@dataclass
class Return:
    value: Optional["Expr"]
    loc: Loc


@dataclass
class Break:
    loc: Loc


@dataclass
class Continue:
    loc: Loc


@dataclass
class EmptyStmt:
    loc: Loc


@dataclass
class Defer:
    stmt: Any
    loc: Loc


Stmt = Any


# ---------------------------------------------------------------- initializers


@dataclass
class InitEntry:
    name: Optional[str]  # None for positional
    value: Any  # Expr or InitList
    loc: Loc


@dataclass
class InitList:
    entries: List[InitEntry]
    loc: Loc


# ----------------------------------------------------------------- expressions


@dataclass
class IntLit:
    value: int
    loc: Loc


@dataclass
class FloatLit:
    value: float
    text: str
    loc: Loc
    suffix: str = ""


@dataclass
class StringLit:
    value: str
    loc: Loc


@dataclass
class CStrLit:
    value: str
    loc: Loc


@dataclass
class CharLit:
    value: int
    loc: Loc


@dataclass
class BoolLit:
    value: bool
    loc: Loc


@dataclass
class NullLit:
    loc: Loc


@dataclass
class Ident:
    name: str
    loc: Loc


@dataclass
class Field:
    base: "Expr"
    name: str
    loc: Loc


@dataclass
class Index:
    base: "Expr"
    index: "Expr"
    loc: Loc


@dataclass
class Call:
    name: str
    args: List["Expr"]
    loc: Loc


@dataclass
class CallExpr:
    callee: "Expr"
    args: List["Expr"]
    loc: Loc


@dataclass
class MethodCall:
    recv: "Expr"
    name: str
    args: List["Expr"]
    loc: Loc


@dataclass
class Unary:
    op: str
    operand: "Expr"
    loc: Loc


@dataclass
class Postfix:
    op: str
    operand: "Expr"
    loc: Loc


@dataclass
class Binary:
    op: str
    left: "Expr"
    right: "Expr"
    loc: Loc


@dataclass
class Assign:
    op: str
    target: "Expr"
    value: "Expr"
    loc: Loc


@dataclass
class Ternary:
    cond: "Expr"
    then: "Expr"
    otherwise: "Expr"
    loc: Loc


@dataclass
class Sizeof:
    type_expr: Optional[TypeExpr]
    expr: Optional["Expr"]
    loc: Loc


@dataclass
class Cast:
    type_expr: TypeExpr
    expr: "Expr"
    loc: Loc


Expr = Any

# A top-level module item, as returned by Parser.parse_module and consumed
# by sema.Analyzer. Defined explicitly (not just an annotation) so that
# List[ast.Node] evaluates on Python versions that resolve annotations
# eagerly at class-definition time.
Node = Union[ImportDecl, StructDecl, EnumDecl, FnDecl, ExternFnDecl, VarDecl]
