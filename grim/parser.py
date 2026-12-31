"""Recursive-descent parser for GrimLang."""

from typing import List, Optional, Set, Tuple

from . import ast
from .errors import GrimError
from .lexer import Token

PRIMITIVES = {
    "i8",
    "i16",
    "i32",
    "i64",
    "u8",
    "u16",
    "u32",
    "u64",
    "f16",
    "f32",
    "f64",
    "bool",
    "char",
    "string",
    "void",
    "nullptr",
    "cstr",
}

ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="}

BINARY_PRECEDENCE = {
    "||": 1,
    "&&": 2,
    "|": 3,
    "^": 4,
    "&": 5,
    "==": 6,
    "!=": 6,
    "<": 7,
    "<=": 7,
    ">": 7,
    ">=": 7,
    "<<": 8,
    ">>": 8,
    "+": 9,
    "-": 9,
    "*": 10,
    "/": 10,
    "%": 10,
}


def collect_struct_names(tokens: List[Token]) -> Set[str]:
    names: Set[str] = set()
    for i, tok in enumerate(tokens):
        if tok.kind == "kw" and tok.value in ("struct", "enum") and i + 1 < len(tokens):
            nxt = tokens[i + 1]
            if nxt.kind == "ident":
                names.add(nxt.value)
    return names


# Characters that may appear in an unquoted import path. Quoted paths can
# contain anything (including spaces); bare paths are the convenient short form.
_BARE_PATH_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_./~-+@%"
)


def _is_bare_path_token(tok: Token) -> bool:
    if tok.kind in ("ident", "int"):
        return True
    if tok.kind == "punct":
        return bool(tok.value) and all(ch in _BARE_PATH_CHARS for ch in tok.value)
    return False


def _read_import_path(tokens: List[Token], i: int) -> Tuple[Optional[str], int]:
    """Read a quoted or bare import path starting at token index *i*.

    Bare paths end at ';' or at the end of the line, which keeps the common
    ``import arena.grm`` spelling working without swallowing the next
    declaration.
    """
    if i >= len(tokens):
        return None, i
    tok = tokens[i]
    if tok.kind == "str":
        return tok.value, i + 1
    if not _is_bare_path_token(tok):
        return None, i

    line = tok.line
    parts: List[str] = []
    while i < len(tokens):
        cur = tokens[i]
        if cur.kind == "eof":
            break
        if cur.kind == "punct" and cur.value == ";":
            break
        if cur.line != line:
            break
        if not _is_bare_path_token(cur):
            break
        parts.append(cur.raw or str(cur.value))
        i += 1
    return ("".join(parts) or None), i


def collect_imports(tokens: List[Token]) -> List[Tuple[str, ast.Loc]]:
    """Find top-level import statements without building a full AST."""
    imports: List[Tuple[str, ast.Loc]] = []
    depth = 0
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.kind == "punct" and tok.value in ("(", "[", "{"):
            depth += 1
        elif tok.kind == "punct" and tok.value in (")", "]", "}"):
            depth = max(0, depth - 1)
        elif depth == 0 and tok.kind == "kw" and tok.value == "import":
            path, i = _read_import_path(tokens, i + 1)
            if path:
                imports.append((path, tok.loc()))
            if i < len(tokens) and tokens[i].kind == "punct" and tokens[i].value == ";":
                i += 1
            continue
        i += 1
    return imports


class Parser:
    def __init__(self, tokens: List[Token], struct_names: Set[str]):
        self.tokens = tokens
        self.pos = 0
        self.struct_names = struct_names
        self.type_params: Set[str] = set()

    # ------------------------------------------------------------- utilities

    def peek(self, offset: int = 0) -> Token:
        j = self.pos + offset
        if j >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[j]

    def at(self, value: str) -> bool:
        tok = self.peek()
        return tok.kind in ("punct", "kw") and tok.value == value

    def at_kind(self, kind: str) -> bool:
        return self.peek().kind == kind

    def advance(self) -> Token:
        tok = self.peek()
        if tok.kind != "eof":
            self.pos += 1
        return tok

    def match(self, value: str) -> bool:
        if self.at(value):
            self.advance()
            return True
        return False

    def expect(self, value: str) -> Token:
        tok = self.peek()
        if tok.kind not in ("punct", "kw") or tok.value != value:
            raise GrimError(f"expected '{value}', found {self._describe(tok)}", tok.loc())
        return self.advance()

    def expect_ident(self, what: str = "identifier") -> Token:
        tok = self.peek()
        if tok.kind != "ident":
            raise GrimError(f"expected {what}, found {self._describe(tok)}", tok.loc())
        return self.advance()

    @staticmethod
    def _describe(tok: Token) -> str:
        if tok.kind == "eof":
            return "end of file"
        if tok.kind in ("str", "char", "cstr"):
            return f"{tok.kind} literal"
        return f"'{tok.value}'"

    @staticmethod
    def _loc(tok: Token) -> ast.Loc:
        return tok.loc()

    # ------------------------------------------------------------------ types

    def is_type_start(self, tok: Optional[Token] = None) -> bool:
        tok = tok or self.peek()
        if tok.kind not in ("ident", "kw"):
            return False
        return (
            tok.value in PRIMITIVES
            or tok.value in self.struct_names
            or tok.value in self.type_params
            or tok.value == "fn"
        )

    def parse_type_params(self) -> List[str]:
        if not self.match("<"):
            return []
        names: List[str] = []
        while not self.at(">"):
            tok = self.peek()
            if tok.kind == "eof":
                raise GrimError("unterminated type parameter list", tok.loc())
            names.append(self.expect_ident("type parameter").value)
            if not self.match(","):
                break
        self.expect(">")
        return names

    def parse_type_close(self):
        tok = self.peek()
        if tok.kind == "punct" and tok.value == ">":
            self.advance()
            return
        if tok.kind == "punct" and tok.value == ">>":
            self.advance()
            synthetic = Token("punct", ">", tok.line, tok.col + 1, tok.file, ">")
            self.tokens.insert(self.pos, synthetic)
            return
        raise GrimError(f"expected '>', found {self._describe(tok)}", tok.loc())

    def parse_type(self) -> ast.TypeExpr:
        tok = self.peek()
        if not self.is_type_start(tok):
            if tok.kind == "ident":
                raise GrimError(f"unknown type '{tok.value}'", tok.loc())
            raise GrimError(f"expected a type, found {self._describe(tok)}", tok.loc())
        if tok.kind == "kw" and tok.value == "fn":
            self.advance()
            self.expect("(")
            params: List[ast.TypeExpr] = []
            if not self.at(")"):
                while True:
                    params.append(self.parse_type())
                    if not self.match(","):
                        break
            self.expect(")")
            ret = None
            if self.match(":"):
                ret = self.parse_type()
            return ast.FuncTypeExpr(params, ret, tok.loc())
        self.advance()
        args: List[ast.TypeExpr] = []
        if self.at("<"):
            self.advance()
            while not self.at(">"):
                args.append(self.parse_type())
                if not self.match(","):
                    break
            self.parse_type_close()
        pointers = 0
        while self.at("*"):
            self.advance()
            pointers += 1
        return ast.TypeExpr(tok.value, pointers, tok.loc(), args)

    def looks_like_decl(self) -> bool:
        if not self.is_type_start():
            return False
        save = self.pos
        saved_tokens = self.tokens
        self.tokens = list(saved_tokens)
        try:
            self.parse_type()
            if self.match("!"):
                pass
            return self.peek().kind == "ident"
        except GrimError:
            return False
        finally:
            self.pos = save
            self.tokens = saved_tokens

    # ----------------------------------------------------------------- module

    def parse_module(self) -> List[ast.Node]:
        items: List[ast.Node] = []
        while self.peek().kind != "eof":
            tok = self.peek()
            if tok.kind == "kw" and tok.value == "import":
                items.append(self.parse_import())
            elif tok.kind == "kw" and tok.value == "extern":
                items.append(self.parse_extern())
            elif tok.kind == "kw" and tok.value == "struct":
                items.append(self.parse_struct())
            elif tok.kind == "kw" and tok.value == "enum":
                items.append(self.parse_enum())
            elif tok.kind == "kw" and tok.value == "fn":
                if self.peek(1).kind == "punct" and self.peek(1).value == "(":
                    items.extend(self.parse_var_decl())
                else:
                    items.append(self.parse_fn())
            elif self.looks_like_decl():
                items.extend(self.parse_var_decl())
            elif tok.kind == "ident":
                self.parse_type()  # raises a useful unknown-type error
                raise GrimError("expected a variable name in declaration", tok.loc())
            else:
                raise GrimError(
                    "expected 'import', 'extern', 'struct', 'enum', 'fn', or a declaration, "
                    f"found {self._describe(tok)}",
                    tok.loc(),
                )
        return items

    def parse_import(self) -> ast.ImportDecl:
        start = self.expect("import")
        path, new_pos = _read_import_path(self.tokens, self.pos)
        if not path:
            raise GrimError("expected an import path after 'import'", start.loc())
        self.pos = new_pos
        self.match(";")
        return ast.ImportDecl(path, self._loc(start))

    def parse_struct(self) -> ast.StructDecl:
        start = self.expect("struct")
        name_tok = self.expect_ident("struct name")
        if name_tok.value in PRIMITIVES:
            raise GrimError(f"cannot redefine built-in type '{name_tok.value}'", name_tok.loc())
        type_params = self.parse_type_params()
        saved_params = self.type_params
        self.type_params = saved_params | set(type_params)
        try:
            self.expect("{")
            fields: List[ast.FieldDecl] = []
            while not self.at("}"):
                if self.peek().kind == "eof":
                    raise GrimError("unterminated struct declaration", start.loc())
                fields.append(self.parse_field())
            self.expect("}")
        finally:
            self.type_params = saved_params
        self.expect(";")
        return ast.StructDecl(name_tok.value, fields, self._loc(start), type_params)

    def parse_enum(self) -> ast.EnumDecl:
        start = self.expect("enum")
        name_tok = self.expect_ident("enum name")
        if name_tok.value in PRIMITIVES:
            raise GrimError(f"cannot redefine built-in type '{name_tok.value}'", name_tok.loc())
        self.expect("{")
        members: List[ast.EnumMember] = []
        while not self.at("}"):
            if self.peek().kind == "eof":
                raise GrimError("unterminated enum declaration", start.loc())
            member_tok = self.expect_ident("enum member")
            value = None
            if self.match("="):
                value = self.parse_expr()
            members.append(ast.EnumMember(member_tok.value, value, self._loc(member_tok)))
            if not self.match(","):
                break
            if self.at("}"):
                break
        self.expect("}")
        self.expect(";")
        return ast.EnumDecl(name_tok.value, members, self._loc(start))

    def parse_field(self) -> ast.FieldDecl:
        is_indexed = self.match("@")
        ty = self.parse_type()
        name_tok = self.expect_ident("field name")
        array_size = None
        if self.match("["):
            array_size = self.parse_expr()
            self.expect("]")
        self.expect(";")
        return ast.FieldDecl(
            ty, name_tok.value, array_size, self._loc(name_tok), is_indexed
        )

    def parse_params(self, allow_defaults: bool = True) -> List[ast.Param]:
        self.expect("(")
        params: List[ast.Param] = []
        if not self.at(")"):
            while True:
                ptype = self.parse_type()
                is_const = self.match("!")
                pname = self.expect_ident("parameter name")
                default = None
                if self.match("="):
                    if not allow_defaults:
                        raise GrimError(
                            "extern functions cannot have default arguments",
                            self._loc(pname),
                        )
                    default = self.parse_expr()
                params.append(ast.Param(
                    ptype, pname.value, default, self._loc(pname), is_const
                ))
                if not self.match(","):
                    break
        self.expect(")")
        return params

    def parse_return_type(self) -> Optional[ast.TypeExpr]:
        if self.match(":"):
            return self.parse_type()
        return None

    def parse_fn(self) -> ast.FnDecl:
        start = self.expect("fn")
        name_tok = self.expect_ident("function name")
        if name_tok.value in PRIMITIVES:
            raise GrimError(f"cannot redefine built-in type '{name_tok.value}'", name_tok.loc())
        type_params = self.parse_type_params()
        saved_params = self.type_params
        self.type_params = saved_params | set(type_params)
        try:
            params = self.parse_params()
            ret = self.parse_return_type()
            body = self.parse_block()
        finally:
            self.type_params = saved_params
        return ast.FnDecl(name_tok.value, params, ret, body, self._loc(start), type_params)

    def parse_extern(self) -> ast.ExternFnDecl:
        start = self.expect("extern")
        self.expect("fn")
        name_tok = self.expect_ident("function name")
        if name_tok.value in PRIMITIVES:
            raise GrimError(f"cannot redefine built-in type '{name_tok.value}'", name_tok.loc())
        if self.at("<"):
            raise GrimError("generic extern functions are not supported", self.peek().loc())
        params = self.parse_params(allow_defaults=False)
        ret = self.parse_return_type()
        self.expect(";")
        return ast.ExternFnDecl(name_tok.value, params, ret, self._loc(start))

    def parse_var_decl(self) -> List[ast.VarDecl]:
        ty = self.parse_type()
        is_const = self.match("!")
        decls: List[ast.VarDecl] = []
        while True:
            name_tok = self.expect_ident("variable name")
            array_size = None
            if self.match("["):
                array_size = self.parse_expr()
                self.expect("]")
            init = None
            if self.match("="):
                if self.at("{"):
                    init = self.parse_init_list()
                else:
                    init = self.parse_expr()
            decls.append(ast.VarDecl(
                ty, name_tok.value, is_const, init, array_size, self._loc(name_tok)
            ))
            if not self.match(","):
                break
        self.expect(";")
        return decls

    # ------------------------------------------------------------ initializers

    def parse_init_list(self) -> ast.InitList:
        start = self.expect("{")
        entries: List[ast.InitEntry] = []
        if not self.at("}"):
            while True:
                entry_loc = self._loc(self.peek())
                name = None
                if self.at(".") and self.peek(1).kind == "ident" and self.peek(2).value == "=":
                    self.advance()
                    name = self.advance().value
                    self.expect("=")
                if self.at("{"):
                    value = self.parse_init_list()
                else:
                    value = self.parse_expr()
                entries.append(ast.InitEntry(name, value, entry_loc))
                if not self.match(","):
                    break
                if self.at("}"):
                    break
        self.expect("}")
        return ast.InitList(entries, self._loc(start))

    # -------------------------------------------------------------- statements

    def parse_block(self) -> ast.Block:
        start = self.expect("{")
        stmts: List[ast.Stmt] = []
        while not self.at("}"):
            if self.peek().kind == "eof":
                raise GrimError("unterminated block", start.loc())
            stmts.append(self.parse_stmt())
        self.expect("}")
        return ast.Block(stmts, self._loc(start))

    def parse_stmt(self) -> ast.Stmt:
        tok = self.peek()
        if tok.kind == "kw":
            if tok.value == "if":
                return self.parse_if()
            if tok.value == "switch":
                return self.parse_switch()
            if tok.value == "while":
                return self.parse_while()
            if tok.value == "for":
                return self.parse_for()
            if tok.value == "return":
                self.advance()
                value = None
                if not self.at(";"):
                    value = self.parse_expr()
                self.expect(";")
                return ast.Return(value, tok.loc())
            if tok.value == "defer":
                self.advance()
                if self.at(";"):
                    return ast.Defer(ast.EmptyStmt(tok.loc()), tok.loc())
                return ast.Defer(self.parse_stmt(), tok.loc())
            if tok.value == "break":
                self.advance()
                self.expect(";")
                return ast.Break(tok.loc())
            if tok.value == "continue":
                self.advance()
                self.expect(";")
                return ast.Continue(tok.loc())
            if tok.value in ("struct", "fn", "extern"):
                if not (
                    tok.value == "fn"
                    and self.peek(1).kind == "punct"
                    and self.peek(1).value == "("
                ):
                    raise GrimError(
                        f"'{tok.value}' declarations are only allowed at the top level", tok.loc()
                    )
        if self.at("{"):
            return self.parse_block()
        if self.match(";"):
            return ast.EmptyStmt(tok.loc())
        if self.looks_like_decl():
            decls = self.parse_var_decl()
            if len(decls) == 1:
                return ast.VarDeclStmt(decls[0], decls[0].loc)
            return ast.VarDeclGroupStmt(decls, decls[0].loc)
        if tok.kind == "ident" and self.peek(1).kind == "ident":
            # Two identifiers in a row cannot start an expression, so this is
            # almost certainly a declaration with a misspelled type.
            self.parse_type()
        expr = self.parse_expr()
        self.expect(";")
        return ast.ExprStmt(expr, tok.loc())

    def parse_switch(self) -> ast.Switch:
        start = self.expect("switch")
        self.expect("(")
        expr = self.parse_expr()
        self.expect(")")
        self.expect("{")
        cases: List[ast.SwitchCase] = []
        while not self.at("}"):
            if self.peek().kind == "eof":
                raise GrimError("unterminated switch statement", start.loc())
            if self.match("case"):
                case_tok = self.tokens[self.pos - 1]
                label = self.parse_expr()
                self.expect(":")
                body: List[ast.Stmt] = []
                while not self.at("case") and not self.at("default") and not self.at("}"):
                    if self.peek().kind == "eof":
                        raise GrimError("unterminated switch case", case_tok.loc())
                    body.append(self.parse_stmt())
                cases.append(ast.SwitchCase(label, body, case_tok.loc()))
            elif self.match("default"):
                default_tok = self.tokens[self.pos - 1]
                self.expect(":")
                body = []
                while not self.at("case") and not self.at("default") and not self.at("}"):
                    if self.peek().kind == "eof":
                        raise GrimError("unterminated switch default", default_tok.loc())
                    body.append(self.parse_stmt())
                cases.append(ast.SwitchCase(None, body, default_tok.loc()))
            else:
                raise GrimError(
                    "expected 'case' or 'default' in switch", self.peek().loc()
                )
        self.expect("}")
        return ast.Switch(expr, cases, self._loc(start))

    def parse_if(self) -> ast.If:
        start = self.expect("if")
        self.expect("(")
        cond = self.parse_expr()
        self.expect(")")
        then = self.parse_stmt()
        otherwise = None
        if self.match("else"):
            otherwise = self.parse_stmt()
        return ast.If(cond, then, otherwise, self._loc(start))

    def parse_while(self) -> ast.While:
        start = self.expect("while")
        self.expect("(")
        cond = self.parse_expr()
        self.expect(")")
        body = self.parse_stmt()
        return ast.While(cond, body, self._loc(start))

    def parse_for(self) -> ast.For:
        start = self.expect("for")
        self.expect("(")
        init = None
        if self.match(";"):
            pass
        elif self.looks_like_decl():
            decls = self.parse_var_decl()
            if len(decls) == 1:
                init = ast.VarDeclStmt(decls[0], decls[0].loc)
            else:
                init = ast.VarDeclGroupStmt(decls, decls[0].loc)
        else:
            itok = self.peek()
            expr = self.parse_expr()
            self.expect(";")
            init = ast.ExprStmt(expr, itok.loc())
        cond = None
        if not self.at(";"):
            cond = self.parse_expr()
        self.expect(";")
        step = None
        if not self.at(")"):
            step = self.parse_expr()
        self.expect(")")
        body = self.parse_stmt()
        return ast.For(init, cond, step, body, self._loc(start))

    # ------------------------------------------------------------- expressions

    def parse_expr(self) -> ast.Expr:
        return self.parse_assignment()

    def parse_assignment(self) -> ast.Expr:
        left = self.parse_ternary()
        if self.peek().kind == "punct" and self.peek().value in ASSIGN_OPS:
            op_tok = self.advance()
            right = self.parse_assignment()
            return ast.Assign(op_tok.value, left, right, self._loc(op_tok))
        return left

    def parse_ternary(self) -> ast.Expr:
        cond = self.parse_binary(1)
        if self.at("?"):
            q = self.advance()
            then = self.parse_assignment()
            self.expect(":")
            otherwise = self.parse_assignment()
            return ast.Ternary(cond, then, otherwise, self._loc(q))
        return cond

    def parse_binary(self, min_prec: int) -> ast.Expr:
        left = self.parse_unary()
        while True:
            tok = self.peek()
            if tok.kind != "punct":
                break
            prec = BINARY_PRECEDENCE.get(tok.value)
            if prec is None or prec < min_prec:
                break
            self.advance()
            right = self.parse_binary(prec + 1)
            left = ast.Binary(tok.value, left, right, self._loc(tok))
        return left

    def parse_unary(self) -> ast.Expr:
        tok = self.peek()
        if tok.kind == "kw" and tok.value == "sizeof":
            return self.parse_sizeof()
        parenthesized_nil = (
            self.peek(1).kind == "kw"
            and self.peek(1).value == "nullptr"
            and self.peek(2).kind == "punct"
            and self.peek(2).value == ")"
        )
        if (
            tok.kind == "punct"
            and tok.value == "("
            and self.is_type_start(self.peek(1))
            and not parenthesized_nil
        ):
            self.advance()
            ty = self.parse_type()
            self.expect(")")
            operand = self.parse_unary()
            return ast.Cast(ty, operand, self._loc(tok))
        if tok.kind == "punct" and tok.value in ("+", "-", "!", "~", "&", "*", "++", "--"):
            self.advance()
            operand = self.parse_unary()
            return ast.Unary(tok.value, operand, self._loc(tok))
        return self.parse_postfix()

    def parse_sizeof(self) -> ast.Expr:
        start = self.advance()
        self.expect("(")
        if self.is_type_start():
            save = self.pos
            saved_tokens = self.tokens
            self.tokens = list(saved_tokens)
            ok = False
            try:
                ty = self.parse_type()
                if self.at(")"):
                    self.advance()
                    ok = True
                    return ast.Sizeof(ty, None, self._loc(start))
            except GrimError:
                pass
            finally:
                if not ok:
                    self.pos = save
                    self.tokens = saved_tokens
        expr = self.parse_expr()
        self.expect(")")
        return ast.Sizeof(None, expr, self._loc(start))

    def parse_postfix(self) -> ast.Expr:
        expr = self.parse_primary()
        while True:
            tok = self.peek()
            if self.at("."):
                self.advance()
                name_tok = self.expect_ident("member name")
                if self.at("("):
                    args = self.parse_args()
                    expr = ast.MethodCall(expr, name_tok.value, args, self._loc(name_tok))
                else:
                    expr = ast.Field(expr, name_tok.value, self._loc(name_tok))
            elif self.at("["):
                bracket = self.advance()
                index = self.parse_expr()
                self.expect("]")
                expr = ast.Index(expr, index, self._loc(bracket))
            elif self.at("("):
                paren = self.peek()
                args = self.parse_args()
                expr = ast.CallExpr(expr, args, self._loc(paren))
            elif tok.kind == "punct" and tok.value in ("++", "--"):
                self.advance()
                expr = ast.Postfix(tok.value, expr, self._loc(tok))
            else:
                break
        return expr

    def parse_args(self) -> List[ast.Expr]:
        self.expect("(")
        args: List[ast.Expr] = []
        if not self.at(")"):
            while True:
                args.append(self.parse_expr())
                if not self.match(","):
                    break
        self.expect(")")
        return args

    def parse_primary(self) -> ast.Expr:
        tok = self.peek()
        if tok.kind == "int":
            self.advance()
            return ast.IntLit(tok.value, self._loc(tok))
        if tok.kind == "float":
            self.advance()
            suffix = tok.raw[-1] if tok.raw and tok.raw[-1] in "fFlL" else ""
            return ast.FloatLit(tok.value, tok.raw, self._loc(tok), suffix)
        if tok.kind == "str":
            self.advance()
            return ast.StringLit(tok.value, self._loc(tok))
        if tok.kind == "cstr":
            self.advance()
            return ast.CStrLit(tok.value, self._loc(tok))
        if tok.kind == "char":
            self.advance()
            return ast.CharLit(tok.value, self._loc(tok))
        if tok.kind == "kw":
            if tok.value in ("true", "false"):
                self.advance()
                return ast.BoolLit(tok.value == "true", self._loc(tok))
            if tok.value in ("null", "nullptr"):
                self.advance()
                return ast.NullLit(self._loc(tok))
        if tok.kind == "ident":
            self.advance()
            if self.at("("):
                args = self.parse_args()
                return ast.Call(tok.value, args, self._loc(tok))
            return ast.Ident(tok.value, self._loc(tok))
        if self.at("("):
            self.advance()
            expr = self.parse_expr()
            self.expect(")")
            return expr
        if self.at("{"):
            return self.parse_init_list()
        raise GrimError(f"expected an expression, found {self._describe(tok)}", tok.loc())
