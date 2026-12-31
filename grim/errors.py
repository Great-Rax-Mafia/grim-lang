"""Error reporting helpers."""

from typing import Optional

from .ast import Loc


class GrimError(Exception):
    def __init__(self, message: str, loc: Optional[Loc] = None):
        super().__init__(message)
        self.message = message
        self.loc = loc


def format_error(err: GrimError, sources: dict) -> str:
    out = [f"error: {err.message}"]
    loc = err.loc
    if loc is None:
        return "\n".join(out)
    out.append(f"  --> {loc.file}:{loc.line}:{loc.col}")
    text = sources.get(loc.file)
    if text is not None:
        lines = text.splitlines()
        if 1 <= loc.line <= len(lines):
            line = lines[loc.line - 1]
            gutter = f"{loc.line:>4} | "
            out.append("       |")
            out.append(gutter + line)
            caret_col = max(loc.col, 1)
            out.append("       | " + " " * (caret_col - 1) + "^")
    return "\n".join(out)
