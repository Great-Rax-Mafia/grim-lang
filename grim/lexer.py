"""Lexer for GrimLang."""

from dataclasses import dataclass
from typing import Any, List

from .ast import Loc
from .errors import GrimError

KEYWORDS = {
    "import",
    "extern",
    "struct",
    "enum",
    "fn",
    "cstr",
    "if",
    "else",
    "switch",
    "case",
    "default",
    "while",
    "for",
    "return",
    "defer",
    "break",
    "continue",
    "sizeof",
    "true",
    "false",
    "null",
    "nullptr",
}

# Longest first so that greedy matching is correct.
PUNCTUATION = [
    "<<=",
    ">>=",
    "==",
    "!=",
    "<=",
    ">=",
    "&&",
    "||",
    "+=",
    "-=",
    "*=",
    "/=",
    "%=",
    "&=",
    "|=",
    "^=",
    "<<",
    ">>",
    "++",
    "--",
    "->",
    "+",
    "-",
    "*",
    "/",
    "%",
    "=",
    "<",
    ">",
    "!",
    "&",
    "|",
    "^",
    "~",
    "?",
    ":",
    ";",
    ",",
    ".",
    "@",
    "(",
    ")",
    "{",
    "}",
    "[",
    "]",
]

SIMPLE_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
    '"': '"',
    "'": "'",
}


@dataclass
class Token:
    kind: str
    value: Any
    line: int
    col: int
    file: str
    raw: str = ""

    def loc(self) -> Loc:
        return Loc(self.file, self.line, self.col)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Token({self.kind},{self.value!r},{self.line}:{self.col})"


class Lexer:
    def __init__(self, text: str, filename: str):
        self.text = text
        self.filename = filename
        self.i = 0
        self.line = 1
        self.col = 1
        self.n = len(text)

    # ------------------------------------------------------------- utilities

    def _error(self, message: str, line: int = None, col: int = None):
        raise GrimError(message, Loc(self.filename, line or self.line, col or self.col))

    def _peek(self, offset: int = 0) -> str:
        j = self.i + offset
        return self.text[j] if j < self.n else ""

    def _advance(self) -> str:
        ch = self.text[self.i]
        self.i += 1
        if ch == "\n":
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return ch

    def _skip_space_and_comments(self):
        while self.i < self.n:
            ch = self._peek()
            if ch in " \t\r\n\v\f":
                self._advance()
            elif ch == "/" and self._peek(1) == "/":
                while self.i < self.n and self._peek() != "\n":
                    self._advance()
            elif ch == "/" and self._peek(1) == "*":
                start_line, start_col = self.line, self.col
                self._advance()
                self._advance()
                closed = False
                while self.i < self.n:
                    if self._peek() == "*" and self._peek(1) == "/":
                        self._advance()
                        self._advance()
                        closed = True
                        break
                    self._advance()
                if not closed:
                    self._error("unterminated block comment", start_line, start_col)
            else:
                return

    def _decode_escape(self) -> str:
        # Called after the backslash has been consumed.
        if self.i >= self.n:
            self._error("unterminated escape sequence")
        ch = self._advance()
        if ch in SIMPLE_ESCAPES:
            return SIMPLE_ESCAPES[ch]
        if ch == "x":
            return chr(self._read_hex(2, "\\x"))
        if ch == "u":
            if self._peek() == "{":
                self._advance()
                digits = ""
                while self.i < self.n and self._peek() != "}":
                    digits += self._advance()
                if self._peek() != "}":
                    self._error("unterminated \\u{...} escape")
                self._advance()
                if not digits or len(digits) > 6:
                    self._error("invalid \\u{...} escape")
                try:
                    return chr(int(digits, 16))
                except ValueError:
                    self._error("invalid \\u{...} escape")
            return chr(self._read_hex(4, "\\u"))
        self._error(f"unknown escape sequence '\\{ch}'")
        return ""

    def _read_hex(self, count: int, what: str) -> int:
        digits = ""
        for _ in range(count):
            if not self._peek() or self._peek() not in "0123456789abcdefABCDEF":
                self._error(f"invalid {what} escape")
            digits += self._advance()
        return int(digits, 16)

    # --------------------------------------------------------------- scanners

    def _read_number(self) -> Token:
        line, col = self.line, self.col
        start = self.i
        is_float = False
        if self._peek() == "0" and self._peek(1) and self._peek(1) in "xXbBoO":
            base_ch = self._peek(1).lower()
            self._advance()
            self._advance()
            digits = ""
            allowed = {
                "x": "0123456789abcdefABCDEF_",
                "b": "01_",
                "o": "01234567_",
            }[base_ch]
            while self._peek() and self._peek() in allowed:
                digits += self._advance()
            if not digits.replace("_", ""):
                self._error("expected digits after numeric base prefix", line, col)
            base = {"x": 16, "b": 2, "o": 8}[base_ch]
            value = int(digits.replace("_", ""), base)
            return Token("int", value, line, col, self.filename, self.text[start:self.i])

        # C decimal floating constants: .5, 5., 5.0, 1e3, .5e-2, 5.e+2, with
        # optional f/F (f32) or l/L (accepted as f64) suffixes.
        if self._peek() == ".":
            is_float = True
            self._advance()
            while self._peek().isdigit() or self._peek() == "_":
                self._advance()
        else:
            while self._peek().isdigit() or self._peek() == "_":
                self._advance()
            if self._peek() == "." and self._peek(1) != ".":
                is_float = True
                self._advance()
                while self._peek().isdigit() or self._peek() == "_":
                    self._advance()

        if self._peek() and self._peek() in "eE":
            is_float = True
            self._advance()
            if self._peek() and self._peek() in "+-":
                self._advance()
            if not self._peek().isdigit():
                self._error("invalid float exponent", line, col)
            while self._peek().isdigit() or self._peek() == "_":
                self._advance()

        suffix = ""
        if is_float and self._peek() and self._peek() in "fFlL":
            suffix = self._advance()

        raw = self.text[start:self.i]
        if is_float:
            value_text = raw.replace("_", "")
            if suffix:
                value_text = value_text[:-1]
            return Token(
                "float", float(value_text), line, col, self.filename, raw
            )
        return Token("int", int(raw.replace("_", ""), 10), line, col, self.filename, raw)

    def _read_string(self) -> Token:
        line, col = self.line, self.col
        start = self.i
        self._advance()  # opening quote
        chars: List[str] = []
        while True:
            if self.i >= self.n:
                self._error("unterminated string literal", line, col)
            ch = self._peek()
            if ch == '"':
                self._advance()
                break
            if ch == "\n":
                self._error("unterminated string literal", line, col)
            if ch == "\\":
                self._advance()
                chars.append(self._decode_escape())
            else:
                chars.append(self._advance())
        return Token("str", "".join(chars), line, col, self.filename, self.text[start:self.i])

    def _read_char(self) -> Token:
        line, col = self.line, self.col
        start = self.i
        self._advance()  # opening quote
        chars: List[str] = []
        while True:
            if self.i >= self.n:
                self._error("unterminated char literal", line, col)
            ch = self._peek()
            if ch == "'":
                self._advance()
                break
            if ch == "\n":
                self._error("unterminated char literal", line, col)
            if ch == "\\":
                self._advance()
                chars.append(self._decode_escape())
            else:
                chars.append(self._advance())
        if len(chars) != 1:
            self._error("char literal must contain exactly one character", line, col)
        return Token("char", ord(chars[0]), line, col, self.filename, self.text[start:self.i])

    def _read_cstr(self) -> Token:
        line, col = self.line, self.col
        start = self.i
        self._advance()  # leading 'c'
        lit = self._read_string()
        return Token(
            "cstr", lit.value, line, col, self.filename, self.text[start:self.i]
        )

    def _read_ident(self) -> Token:
        line, col = self.line, self.col
        start = self.i
        chars = []
        while self._peek() and (self._peek().isalnum() or self._peek() == "_"):
            chars.append(self._advance())
        word = "".join(chars)
        kind = "kw" if word in KEYWORDS else "ident"
        return Token(kind, word, line, col, self.filename, self.text[start:self.i])

    # ------------------------------------------------------------------ main

    def tokenize(self) -> List[Token]:
        tokens: List[Token] = []
        while True:
            self._skip_space_and_comments()
            if self.i >= self.n:
                tokens.append(Token("eof", "", self.line, self.col, self.filename))
                return tokens
            ch = self._peek()
            line, col = self.line, self.col
            if ch == "c" and self._peek(1) == '"':
                tokens.append(self._read_cstr())
                continue
            if ch.isalpha() or ch == "_":
                tokens.append(self._read_ident())
                continue
            if ch.isdigit() or (ch == "." and self._peek(1).isdigit()):
                tokens.append(self._read_number())
                continue
            if ch == '"':
                tokens.append(self._read_string())
                continue
            if ch == "'":
                tokens.append(self._read_char())
                continue
            matched = None
            for punct in PUNCTUATION:
                if self.text.startswith(punct, self.i):
                    matched = punct
                    break
            if matched is None:
                self._error(f"unexpected character {ch!r}")
            if matched == "->":
                self._error("GrimLang uses '.' for pointer member access, not '->'")
            for _ in range(len(matched)):
                self._advance()
            tokens.append(Token("punct", matched, line, col, self.filename, matched))
