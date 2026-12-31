"""Command line interface for grimc."""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional

from . import __version__
from .compiler import transpile
from .errors import GrimError, format_error

USAGE = """grimc - the GrimLang to C transpiler

usage: grimc [options] file.grm [more.grm ...]

options:
  -o, --output PATH   write C to PATH (default: <first input>.c, '-' for stdout)
      --exe PATH      compile the generated C to an executable at PATH
      --run           compile and run the program
      --cc NAME       C compiler to use (default: $CC or cc)
      --cflag FLAG    extra C compiler flag (repeatable)
      --ldflag FLAG   extra C linker flag (repeatable)
      --pkg-config PKG
                      add PKG's cflags/libs (repeatable)
      --keep          keep generated C when using --run
  -h, --help          show this help
      --version       show version
"""


def _default_output(first_input: str) -> str:
    root, _ = os.path.splitext(first_input)
    return root + ".c"


def _compile_c(
    c_path: str,
    exe_path: str,
    cc: str,
    cflags: List[str],
    ldflags: List[str],
) -> int:
    # Generated code can call libm (the f32/f64 math helpers are thin externs
    # over <math.h>, e.g. sqrtf/sqrt/powf). On Linux that is a separate -lm,
    # and forgetting it produces the opaque "DSO missing from command line"
    # error, so link it unless the caller already did.
    link_flags = list(ldflags)
    if "-lm" not in link_flags:
        link_flags.append("-lm")

    cmd = [
        cc,
        "-std=c11",
        "-O2",
        "-Wno-unused-function",
        "-Wno-unused-variable",
        *cflags,
        "-o",
        exe_path,
        c_path,
        *link_flags,
    ]
    proc = subprocess.run(cmd)
    return proc.returncode


def _pkg_config_flags(package: str, kind: str) -> Optional[List[str]]:
    try:
        proc = subprocess.run(
            ["pkg-config", kind, package],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        sys.stderr.write("grimc: pkg-config not found\n")
        return None
    if proc.returncode != 0:
        sys.stderr.write(
            f"grimc: pkg-config could not find '{package}'\n"
        )
        return None
    return shlex.split(proc.stdout)


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or "-h" in argv or "--help" in argv:
        sys.stdout.write(USAGE)
        return 0 if argv else 2
    if "--version" in argv:
        print(f"grimc {__version__}")
        return 0

    output: Optional[str] = None
    exe_path: Optional[str] = None
    run = False
    keep = False
    cc = os.environ.get("CC", "cc")
    cflags: List[str] = []
    ldflags: List[str] = []
    inputs: List[str] = []

    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-o", "--output"):
            i += 1
            if i >= len(argv):
                sys.stderr.write("grimc: missing path after -o\n")
                return 2
            output = argv[i]
        elif arg == "--exe":
            i += 1
            if i >= len(argv):
                sys.stderr.write("grimc: missing path after --exe\n")
                return 2
            exe_path = argv[i]
        elif arg == "--run":
            run = True
        elif arg == "--keep":
            keep = True
        elif arg == "--cc":
            i += 1
            if i >= len(argv):
                sys.stderr.write("grimc: missing name after --cc\n")
                return 2
            cc = argv[i]
        elif arg == "--cflag" or arg.startswith("--cflag="):
            if arg.startswith("--cflag="):
                cflags.append(arg.split("=", 1)[1])
            else:
                i += 1
                if i >= len(argv):
                    sys.stderr.write("grimc: missing flag after --cflag\n")
                    return 2
                cflags.append(argv[i])
        elif arg == "--ldflag" or arg.startswith("--ldflag="):
            if arg.startswith("--ldflag="):
                ldflags.append(arg.split("=", 1)[1])
            else:
                i += 1
                if i >= len(argv):
                    sys.stderr.write("grimc: missing flag after --ldflag\n")
                    return 2
                ldflags.append(argv[i])
        elif arg == "--pkg-config" or arg.startswith("--pkg-config="):
            if arg.startswith("--pkg-config="):
                package = arg.split("=", 1)[1]
            else:
                i += 1
                if i >= len(argv):
                    sys.stderr.write("grimc: missing package after --pkg-config\n")
                    return 2
                package = argv[i]
            cf = _pkg_config_flags(package, "--cflags")
            lf = _pkg_config_flags(package, "--libs")
            if cf is None or lf is None:
                return 2
            cflags.extend(cf)
            ldflags.extend(lf)
        elif arg.startswith("-") and arg != "-":
            sys.stderr.write(f"grimc: unknown option '{arg}'\n")
            return 2
        else:
            inputs.append(arg)
        i += 1

    if not inputs:
        sys.stderr.write("grimc: no input files\n")
        return 2

    sources: Dict[str, str] = {}
    for path in inputs:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                sources[path] = fh.read()
        except OSError as exc:
            sys.stderr.write(f"grimc: cannot read '{path}': {exc.strerror}\n")
            return 1

    try:
        c_code = transpile(sources)
    except GrimError as exc:
        sys.stderr.write(format_error(exc, sources) + "\n")
        return 1

    need_compile = run or exe_path is not None
    temp_dir: Optional[str] = None

    def ensure_temp_dir() -> str:
        nonlocal temp_dir
        if temp_dir is None:
            os.makedirs("/tmp/opencode", exist_ok=True)
            temp_dir = tempfile.mkdtemp(prefix="grimc-", dir="/tmp/opencode")
        return temp_dir

    # Decide where the generated C lives. With --run/--exe and no -o, keep the
    # intermediate out of the source tree unless --keep was requested.
    if output is None:
        if need_compile and not keep:
            c_path = os.path.join(ensure_temp_dir(), "program.c")
        else:
            c_path = _default_output(inputs[0])
    elif output == "-":
        sys.stdout.write(c_code)
        if not need_compile:
            return 0
        c_path = os.path.join(ensure_temp_dir(), "program.c")
    else:
        c_path = output

    try:
        if output != "-":
            parent = os.path.dirname(os.path.abspath(c_path))
            os.makedirs(parent, exist_ok=True)
            with open(c_path, "w", encoding="utf-8") as fh:
                fh.write(c_code)
    except OSError as exc:
        sys.stderr.write(f"grimc: cannot write '{c_path}': {exc.strerror}\n")
        return 1

    if not need_compile:
        return 0

    if shutil.which(cc) is None:
        sys.stderr.write(f"grimc: C compiler '{cc}' not found\n")
        return 1

    if exe_path is None:
        exe_path = os.path.join(ensure_temp_dir(), "program")

    rc = _compile_c(c_path, exe_path, cc, cflags, ldflags)
    if rc != 0:
        return rc

    if run:
        proc = subprocess.run([exe_path])
        return proc.returncode
    return 0
