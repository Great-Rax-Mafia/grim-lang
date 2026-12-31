#!/usr/bin/env python3
"""Optional raylib binding smoke test (skips if raylib is unavailable)."""

import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GRIMC = os.path.join(ROOT, "grimc")
BINDING = os.path.join(ROOT, "bindings", "raylib.grm")


def main() -> int:
    if shutil.which("pkg-config") is None:
        print("skip raylib-smoke: pkg-config not found")
        return 0
    check = subprocess.run(
        ["pkg-config", "--exists", "raylib"], capture_output=True
    )
    if check.returncode != 0:
        print("skip raylib-smoke: raylib not found")
        return 0

    os.makedirs("/tmp/opencode", exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="grim-raylib-", dir="/tmp/opencode")
    try:
        source = os.path.join(tmp, "smoke.grm")
        with open(source, "w", encoding="utf-8") as fh:
            fh.write(
                f'import "{BINDING}";\n'
                "\n"
                "fn main() {\n"
                "    Vector2 a = { 1.0, 2.0 };\n"
                "    Vector2 b = { 3.0, 4.0 };\n"
                "    Vector2 c = Vector2Add(a, b);\n"
                "    println(c.x, \" \", c.y);\n"
                "    println(Vector2Length(c));\n"
                "    println(ColorToInt(MAROON));\n"
                "\n"
                "    Image img = GenImageColor(4, 4, RED);\n"
                "    ImageDrawPixel(&img, 1, 1, BLUE);\n"
                "    Color px = GetImageColor(img, 1, 1);\n"
                "    println(img.width, \" \", px.b);\n"
                "    UnloadImage(img);\n"
                "    println(ComputeCRC32(c\"abc\", 3));\n"
                "}\n"
            )
        proc = subprocess.run(
            [GRIMC, "--run", source, "--pkg-config", "raylib"],
            capture_output=True,
            text=True,
        )
        expected = "4 6\n7.2111\n-1105119233\n4 241\n891568578\n"
        if proc.returncode != 0:
            print(f"FAIL raylib-smoke: exit {proc.returncode}")
            print(proc.stderr)
            return 1
        if proc.stdout != expected:
            print("FAIL raylib-smoke: stdout mismatch")
            print(f"expected: {expected!r}")
            print(f"actual:   {proc.stdout!r}")
            return 1
        print("ok   raylib-smoke")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
