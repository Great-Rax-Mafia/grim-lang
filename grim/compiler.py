"""Transpilation pipeline: .grm sources -> single C translation unit."""

import os
from typing import Dict, List, Optional, Set, Tuple

from .ast import Loc
from .codegen import generate
from .errors import GrimError
from .lexer import Lexer
from .parser import Parser, collect_imports, collect_struct_names
from .sema import Analyzer


def _norm_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _import_search_dirs() -> List[str]:
    """Directories searched after the importing file's own directory."""
    dirs: List[str] = []
    env = os.environ.get("GRIM_INCLUDE_PATH", "")
    for part in env.split(os.pathsep):
        if part:
            dirs.append(os.path.expanduser(part))
    default = "/usr/include/grim"
    if default not in dirs:
        dirs.append(default)
    return dirs


def _resolve_imports(sources: Dict[str, str]) -> Dict[str, Set[str]]:
    """Expand imports in *sources* in place, in dependency order.

    The source mapping is used both for real files and for in-memory sources
    (the test suite builds programs from strings), so an import is satisfied
    from the mapping first and only then from the filesystem.
    """
    index = {_norm_path(name): name for name in sources}
    ordered: Dict[str, str] = {}
    seen = set()
    stack_keys: List[str] = []
    stack_names: List[str] = []
    edges: Dict[str, Set[str]] = {}

    def load(importer: str, import_path: str, loc: Loc) -> Tuple[str, str]:
        if os.path.isabs(import_path):
            targets = [os.path.normpath(import_path)]
        else:
            # Relative to the importing file first, then include directories.
            targets = [os.path.normpath(os.path.join(os.path.dirname(importer), import_path))]
            for root in _import_search_dirs():
                targets.append(os.path.normpath(os.path.join(root, import_path)))

        # A bare `import arena` is accepted as shorthand for arena.grm.
        candidates: List[str] = []
        for target in targets:
            options = [target]
            if not target.endswith(".grm"):
                options.append(target + ".grm")
            for candidate in options:
                if candidate not in candidates:
                    candidates.append(candidate)

        for candidate in candidates:
            key = _norm_path(candidate)
            if key in index:
                display = index[key]
                return display, sources[display]

        for candidate in candidates:
            if not os.path.isfile(candidate):
                continue
            try:
                with open(candidate, "r", encoding="utf-8") as fh:
                    text = fh.read()
            except OSError as exc:
                raise GrimError(
                    f"cannot import '{import_path}': {exc.strerror or exc}", loc
                )
            display = os.path.normpath(candidate)
            sources[display] = text
            index[_norm_path(display)] = display
            return display, text

        raise GrimError(f"cannot import '{import_path}': file not found", loc)

    def visit(display: str, text: str, loc: Optional[Loc]) -> None:
        key = _norm_path(display)
        if key in stack_keys:
            start = stack_keys.index(key)
            chain = stack_names[start:] + [display]
            raise GrimError("circular import: " + " -> ".join(chain), loc)
        if key in seen:
            return

        stack_keys.append(key)
        stack_names.append(display)
        try:
            tokens = Lexer(text, display).tokenize()
            for import_path, import_loc in collect_imports(tokens):
                imported_display, imported_text = load(display, import_path, import_loc)
                edges.setdefault(display, set()).add(imported_display)
                visit(imported_display, imported_text, import_loc)
        finally:
            stack_keys.pop()
            stack_names.pop()

        seen.add(key)
        ordered[display] = text

    for name, text in list(sources.items()):
        visit(name, text, None)

    sources.clear()
    sources.update(ordered)
    return edges


def transpile(sources: Dict[str, str]) -> str:
    """Transpile one or more GrimLang sources (a unity build) to C.

    Imported files are loaded recursively and added to *sources*; the mapping
    is reordered so imported declarations precede the files that import them.
    """
    imports = _resolve_imports(sources)
    imported = set()
    for targets in imports.values():
        imported.update(targets)
    roots = set(sources.keys()) - imported

    all_items: List[object] = []
    struct_names = set()
    token_streams = []
    for filename, text in sources.items():
        tokens = Lexer(text, filename).tokenize()
        struct_names |= collect_struct_names(tokens)
        token_streams.append(tokens)

    for tokens in token_streams:
        parser = Parser(tokens, struct_names)
        all_items.extend(parser.parse_module())

    analyzer = Analyzer(all_items, imports, roots).run()
    return generate(analyzer)
