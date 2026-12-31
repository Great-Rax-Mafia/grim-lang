#!/usr/bin/env python3
"""Compile and run GrimLang examples against the C transpiler."""

import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from grim.compiler import transpile
from grim.errors import GrimError, format_error

CASES = []
DISK_CASES = []
LINK_CASES = []


def case(name, files, expected, exit_code=0):
    CASES.append((name, files, expected, exit_code))


def disk_case(name, files, expected, exit_code=0):
    """Like case(), but only main.grm is loaded up front; imports hit disk."""
    DISK_CASES.append((name, files, expected, exit_code))


def link_case(name, files, expected, ldflags, exit_code=0):
    """Like case(), with extra linker flags (for example -lm)."""
    LINK_CASES.append((name, files, expected, exit_code, ldflags))


hello = """
fn main(): i32 {
    println("Hello, Grim!");
    return 0;
}
"""
case("hello", {"hello.grm": hello}, "Hello, Grim!\n")

zero_struct = """
struct Dog { string name; i32 age; };

fn main() {
    Dog d;
    println(d.age);
    println(d.name.length());
}
"""
case("zero-struct", {"a.grm": zero_struct}, "0\n0\n")

design_example = """
struct Dog { string name; i32 age; };
struct Human { string name; i32 age; };

fn SetAge(Human* h, i32 new_age = 0): void { h.age = new_age; }
fn SetAge(Dog* d, i32 new_age = 0): void { d.age = new_age; }

fn main(): i32 {
    Dog d;
    Human h;
    d.name.set("Rex");
    d.SetAge(5);
    h.SetAge(10);
    println(d.name);
    println(d.age);
    println(h.age);
    return 0;
}
"""
case("design-overloading-methods", {"a.grm": design_example}, "Rex\n5\n10\n")

defaults = """
fn add(i32 a, i32 b = 10): i32 { return a + b; }
fn main() {
    println(add(5));
    println(add(5, 2));
    println(add(1, add(1)));
}
"""
case("defaults", {"a.grm": defaults}, "15\n7\n12\n")

constants = """
i32! N = 3;
i32! M = N * 2;

fn main() {
    i32 arr[N];
    arr[0] = 1;
    arr[1] = 2;
    arr[2] = 3;
    println(N);
    println(M);
    println(arr[0] + arr[2]);
}
"""
case("constants", {"a.grm": constants}, "3\n6\n4\n")

pointers = """
struct Point { i32 x; i32 y; };

fn main() {
    Point* p = alloc(sizeof(Point));
    p.x = 3;
    p.y = 4;
    println(p.x + p.y);
    free(p);
}
"""
case("pointers-alloc", {"a.grm": pointers}, "7\n")

arrays = """
fn main() {
    i32 a[5] = { 1, 2, 3 };
    println(a[0] + a[2] + a[4]);
    i32 b[3] = { 10, 20, 30 };
    i32 sum = 0;
    for (i32 i = 0; i < 3; i++) {
        sum += b[i];
    }
    println(sum);
}
"""
case("arrays", {"a.grm": arrays}, "4\n60\n")

struct_init = """
struct V { i32 x; i32 y; };
struct Named { string name; i32 age; };

fn main() {
    V v = { 3, 4 };
    println(v.x * v.y);
    V w = { .y = 2 };
    println(w.x);
    println(w.y);
    Named n = { "Ada", 36 };
    println(n.name);
    println(n.age);
}
"""
case("struct-initializers", {"a.grm": struct_init}, "12\n0\n2\nAda\n36\n")

strings = """
fn main() {
    string s;
    s.set("hé");
    println(s);
    println(s.length());
    s.append("llo");
    println(s);
    println(s[0]);
    string t = s.clone();
    println(t.equals(s));
}
"""
case("strings", {"a.grm": strings}, "hé\n2\nhéllo\nh\ntrue\n")

string_length = """
fn main() {
    string s;
    println(s.length());
    s.set("héllo");
    println(s.length());
    string* p = &s;
    println(p.length());
    string* q = null;
    println(q.length());
}
"""
case("string-length", {"a.grm": string_length}, "0\n5\n5\n0\n")

string_cleanup = """
fn main() {
    string s = "a";
    for (i32 i = 0; i < 50; i++) {
        s.append("0123456789");
    }
    string t = s.clone();
    println(s.length());
    println(t.length());
}
"""
case("string-runtime-cleanup", {"a.grm": string_cleanup}, "501\n501\n")

string_concat = """
fn main() {
    string a = "foo";
    string b = "bar";
    string c = a + b;
    println(c);
    c += "!";
    println(c);
    println(c[0]);
}
"""
case("string-concat", {"a.grm": string_concat}, "foobar\nfoobar!\nf\n")

variadic_print = """
fn value(): i32 { return 7; }
fn main() {
    println("hello ", 123, " world");
    print("a", 1, true, '\\n');
    println();
    string s = "x";
    println(s, value(), ' ', 3.5);
    print();
}
"""
case(
    "variadic-print",
    {"a.grm": variadic_print},
    "hello 123 world\na1true\n\nx7 3.5\n",
)

with open(os.path.join(ROOT, "bindings/error.grm"), encoding="utf-8") as fh:
    ERROR_LIB = fh.read()
with open(os.path.join(ROOT, "bindings/math.grm"), encoding="utf-8") as fh:
    MATH_LIB = fh.read()
with open(os.path.join(ROOT, "bindings/file.grm"), encoding="utf-8") as fh:
    FILE_LIB = fh.read()
FILE_FIXTURE = os.path.join(ROOT, "examples/file_io.txt")
file_read = f"""
import "file.grm"

fn main() {{
    File f = open("{FILE_FIXTURE}");
    if (!f.ok) {{ println("open failed"); return; }}
    string content = f.read();
    print(content);
    f.close();
    println(f.ok);

    File missing = open("{FILE_FIXTURE}.missing");
    println(missing.ok);
    string empty = missing.read();
    println(empty.length());
    missing.close();
}}
"""
case(
    "file-read",
    {"a.grm": file_read, "file.grm": FILE_LIB, "error.grm": ERROR_LIB},
    "Hello from a text file.\nThis is GrimLang file I/O.\nThird line.\n"
    "false\nfalse\n0\n",
)

file_error = f"""
import "file.grm"

fn main() {{
    File f = open("{FILE_FIXTURE}.missing");
    println(f.ok, " ", f.error, " ", error_name(f.error));
    f.close();
}}
"""
case(
    "file-error-code",
    {"a.grm": file_error, "file.grm": FILE_LIB, "error.grm": ERROR_LIB},
    "false 1 io\n",
)

error_result = """
import "error.grm"

fn main() {
    Result<i32> good = result_ok(42);
    Result<i32> bad = result_err(0, Error.IO);
    println(good.ok, " ", good.is_ok(), " ", good.value, " ", good.error);
    println(bad.ok, " ", bad.is_err(), " ", bad.error, " ", error_name(bad.error));
    println(Error.NONE == good.error, " ", Error.IO == bad.error);
}
"""
case(
    "error-result",
    {"a.grm": error_result, "error.grm": ERROR_LIB},
    "true true 42 0\nfalse true 1 io\ntrue true\n",
)

with open(os.path.join(ROOT, "bindings/obj.grm"), encoding="utf-8") as fh:
    OBJ_LIB = fh.read()
OBJ_FIXTURE = os.path.join(ROOT, "examples/obj_sample.obj")
obj_load = f"""
import "obj.grm"

fn main() {{
    Obj model = load_obj("{OBJ_FIXTURE}");
    println(model.vertex_count, " ", model.triangle_count);
    println(model.indices[0], " ", model.indices[1], " ", model.indices[2]);
    model.delete();
}}
"""
case(
    "obj-load",
    {"a.grm": obj_load, "obj.grm": OBJ_LIB, "file.grm": FILE_LIB, "error.grm": ERROR_LIB},
    "4 2\n0 1 2\n",
)

with open(os.path.join(ROOT, "bindings/obj.grm"), encoding="utf-8") as fh:
    OBJ_LIB_TEXTURED = fh.read()
OBJ_TEXTURED = os.path.join(ROOT, "examples/obj_sample.obj")
obj_uv = f"""
import "obj.grm"

fn main() {{
    Obj model = load_obj("{OBJ_TEXTURED}");
    println(model.vertex_count, " ", model.texcoord_count, " ", model.triangle_count);
    println(model.uv_indices[0], " ", model.uv_indices[1], " ", model.uv_indices[2]);
    model.delete();
}}
"""
case(
    "obj-uv",
    {"a.grm": obj_uv, "obj.grm": OBJ_LIB_TEXTURED, "file.grm": FILE_LIB, "error.grm": ERROR_LIB},
    "4 4 2\n0 1 2\n",
)

with open(os.path.join(ROOT, "bindings/obj.grm"), encoding="utf-8") as fh:
    OBJ_LIB_MATERIALS = fh.read()
OBJ_MATERIALS = os.path.join(ROOT, "examples/obj_sample.obj")
obj_materials = f"""
import "obj.grm"

fn main() {{
    Obj model = load_obj("{OBJ_MATERIALS}");
    println(model.material_count, " ", model.mtllib);
    println(model.material_names[0], " ", model.triangle_materials[0]);
    println(model.triangle_materials[model.triangle_count - 1]);
    model.delete();
}}
"""
case(
    "obj-materials",
    {"a.grm": obj_materials, "obj.grm": OBJ_LIB_MATERIALS, "file.grm": FILE_LIB, "error.grm": ERROR_LIB},
    "2 obj_sample.mtl\nA 0\n1\n",
)

with open(os.path.join(ROOT, "bindings/strings.grm"), encoding="utf-8") as fh:
    STRINGS_LIB = fh.read()
with open(os.path.join(ROOT, "bindings/list.grm"), encoding="utf-8") as fh:
    LIST_LIB = fh.read()
string_utils = """
import "strings.grm"
import "list.grm"

fn main() {
    string input = "a,b,,c,";
    List<string> parts = input.split(",");
    println(parts.count);
    println(parts.items[0], "|", parts.items[1], "|", parts.items[2], "|", parts.items[3], "|", parts.items[4]);
    println(parts.join(" / "));
    parts.delete();

    string spaced = "  hello \t";
    println(spaced.trim(), "|");

    string hello = "hello";
    println(hello.starts_with("he"), " ", hello.ends_with("lo"), " ", hello.contains("ell"));
    println(hello.find("l"), " ", hello.find("z"));

    string phrase = "hello world";
    println(phrase.replace("l", "L"));

    string mixed = "HeLLo";
    println(mixed.to_upper(), " ", mixed.to_lower());
}
"""
case(
    "string-utils",
    {"a.grm": string_utils, "strings.grm": STRINGS_LIB, "list.grm": LIST_LIB},
    "5\na|b||c|\na / b /  / c / \nhello|\ntrue true true\n2 -1\nheLLo worLd\nHELLO hello\n",
)

generic_box = """
struct Box<T> {
    T value;
};

struct Pair<A, B> {
    A first;
    B second;
};

fn set<T>(Box<T>* box, T value): void {
    box.value = value;
}

fn get<T>(Box<T>* box): T {
    return box.value;
}

fn swap<T>(T* a, T* b): void {
    T tmp = *a;
    *a = *b;
    *b = tmp;
}

fn main() {
    Box<i32> a;
    a.set(42);
    println(a.get());

    Box<string> b;
    b.set("hello");
    println(b.get());

    Pair<i32, string> p;
    p.first = 7;
    p.second = "seven";
    println(p.first, " ", p.second);

    i32 x = 1;
    i32 y = 2;
    swap(&x, &y);
    println(x, " ", y);
}
"""
case("generic-box", {"a.grm": generic_box}, "42\nhello\n7 seven\n2 1\n")

with open(os.path.join(ROOT, "bindings/list.grm"), encoding="utf-8") as fh:
    LIST_LIB_GENERIC = fh.read()
generic_list = """
import "list.grm"

fn singleton<T>(T value): List<T> {
    List<T> list;
    list.add(value);
    return list;
}

fn main() {
    List<i32> numbers;
    for (i32 i = 0; i < 20; i++) {
        numbers.add(i);
    }
    println(numbers.count, " ", numbers.capacity, " ", numbers.get(19));
    numbers.delete();

    List<string> names;
    names.reserve(2);
    names.add("Ada");
    names.add("Alan");
    println(names.count, " ", names.get(1));
    names.clear();
    println(names.count);
    names.delete();

    List<List<i32>> matrix;
    List<i32> row;
    row.add(1);
    row.add(2);
    matrix.add(row);
    println(matrix.count, " ", matrix.get(0).count, " ", matrix.get(0).items[1]);
    matrix.delete();
    row.delete();

    List<i32> one = singleton(5);
    println(one.count, " ", one.get(0));
    one.delete();

    List<string> word = singleton("hi");
    println(word.count, " ", word.get(0));
    word.delete();
}
"""
case(
    "generic-list",
    {"a.grm": generic_list, "list.grm": LIST_LIB_GENERIC},
    "20 32 19\n2 Alan\n0\n1 2 2\n1 5\n1 hi\n",
)

with open(os.path.join(ROOT, "bindings/perlin.grm"), encoding="utf-8") as fh:
    PERLIN_LIB = fh.read()
perlin_noise = """
import "perlin.grm"

fn main() {
    println(perlin2(0.0, 0.0));
    println(perlin2(0.5, 0.5));
    println(perlin2(-1.25, 2.75));
    println(perlin3(0.1, 0.2, 0.3));
    println(perlin3(-2.5, 1.5, 0.25));
    println(fbm2(3.25, -1.5, 5));
    println(fbm3(3.25, -1.5, 0.75, 4));
    println(fbm2(1.0, 2.0, 0), " ", fbm3(1.0, 2.0, 3.0, 0));
}
"""
case(
    "perlin-noise",
    {"a.grm": perlin_noise, "perlin.grm": PERLIN_LIB},
    "0\n-0.5\n0.1392\n0.351229\n0.43103\n0.244708\n0.222188\n0 0\n",
)

const_params = """
fn foo(i32! a, i32! b): i32 {
    return a + b;
}

fn main(): i32 {
    println(foo(1, 2));
    return 0;
}
"""
case("const-params", {"a.grm": const_params}, "3\n")

enum_basics = """
enum Mode { IDLE = 0, MOVE, ATTACK = 10 };
enum State { IDLE = 0, RUN };

fn take(Mode m): i32 {
    return (i32)m;
}

fn main() {
    Mode m = IDLE;
    println(m);
    println(MOVE);
    println(ATTACK);
    println(Mode.MOVE);
    println(take(ATTACK));

    State s = State.IDLE;
    println(s);
    println(m == IDLE);
    println(IDLE == m);

    Mode modes[2] = { IDLE, ATTACK };
    println(modes[1]);
}
"""
case(
    "enum-basics",
    {"a.grm": enum_basics},
    "0\n1\n10\n1\n10\n0\ntrue\ntrue\n10\n",
)

with open(os.path.join(ROOT, "bindings/sort.grm"), encoding="utf-8") as fh:
    SORT_LIB = fh.read()
sorting = """
import "list.grm"
import "sort.grm"

fn show_i32(List<i32>* xs): void {
    for (u64 i = 0; i < xs.count; i++) {
        print(xs.items[i], " ");
    }
    println();
}

fn main() {
    List<i32> a;
    a.add(5); a.add(2); a.add(9); a.add(1); a.add(5); a.add(3);
    bubble_sort(&a); show_i32(&a); a.delete();

    List<i32> b;
    b.add(5); b.add(2); b.add(9); b.add(1); b.add(5); b.add(3);
    insertion_sort(&b); show_i32(&b); b.delete();

    List<i32> c;
    c.add(5); c.add(2); c.add(9); c.add(1); c.add(5); c.add(3);
    selection_sort(&c); show_i32(&c); c.delete();

    List<i32> d;
    d.add(5); d.add(2); d.add(9); d.add(1); d.add(5); d.add(3);
    merge_sort(&d); show_i32(&d); d.delete();

    List<i32> e;
    e.add(5); e.add(2); e.add(9); e.add(1); e.add(5); e.add(3);
    quick_sort(&e); show_i32(&e); e.delete();

    List<i32> f;
    f.add(5); f.add(2); f.add(9); f.add(1); f.add(5); f.add(3);
    heap_sort(&f); show_i32(&f); f.delete();

    List<i32> g;
    g.add(5); g.add(2); g.add(9); g.add(1); g.add(5); g.add(3);
    sort(&g); show_i32(&g); g.delete();

    List<i32> h;
    h.add(5); h.add(2); h.add(9); h.add(1); h.add(5); h.add(3);
    sort_desc(&h); show_i32(&h); h.delete();

    List<string> words;
    words.add("pear"); words.add("apple"); words.add("banana"); words.add("apple");
    sort_strings(&words);
    for (u64 i = 0; i < words.count; i++) { print(words.items[i], " "); }
    println();
    sort_strings_desc(&words);
    for (u64 i = 0; i < words.count; i++) { print(words.items[i], " "); }
    println();
    words.delete();
}
"""
case(
    "sorting",
    {"a.grm": sorting, "list.grm": LIST_LIB, "sort.grm": SORT_LIB},
    "1 2 3 5 5 9 \n"
    "1 2 3 5 5 9 \n"
    "1 2 3 5 5 9 \n"
    "1 2 3 5 5 9 \n"
    "1 2 3 5 5 9 \n"
    "1 2 3 5 5 9 \n"
    "1 2 3 5 5 9 \n"
    "9 5 5 3 2 1 \n"
    "apple apple banana pear \n"
    "pear banana apple apple \n",
)

multi_declarations = """
i32 g1 = 1, g2 = 2, g3;

fn main() {
    f32 t_side, x_side, z_side;
    t_side = 1.0;
    x_side = 2.0;
    z_side = 3.0;
    println(t_side + x_side + z_side);

    i32 a = 10, b = a + 5, c;
    c = b - 1;
    println(a, " ", b, " ", c);

    i32 xs[2] = { 1, 2 }, ys[3] = { 3, 4, 5 };
    println(xs[1], " ", ys[2]);

    for (i32 i = 0, j = 3; i < 2; i++) {
        println(i, " ", j);
    }

    i32* p = &a, q = &b;
    println(*p, " ", *q);

    i32! K1 = 4, K2 = 5;
    println(K1 + K2);

    println(g1, " ", g2, " ", g3);
}
"""
case(
    "multi-declarations",
    {"a.grm": multi_declarations},
    "6\n10 15 14\n2 5\n0 3\n1 3\n10 15\n9\n1 2 0\n",
)

function_pointers = """
extern fn atexit(fn(): void callback): i32;

fn inc(i32 x): i32 { return x + 1; }
fn dec(i32 x): i32 { return x - 1; }
fn twice(i32 x): i32 { return x * 2; }
fn twice(f64 x): f64 { return x * 2.0; }
fn goodbye(): void { println("goodbye"); }

struct Ops {
    fn(i32): i32 callback;
    i32 bias;
};

fn apply(fn(i32): i32 f, i32 x): i32 { return f(x); }
fn gapply<T>(fn(T): T f, T x): T { return f(x); }
fn choose(): fn(i32): i32 { return inc; }

fn(i32): i32 gcb = inc;

fn main() {
    fn(i32): i32 cb = inc;
    println(cb(4));
    cb = dec;
    println(cb(4));
    cb = &inc;
    println(cb(5));
    println(apply(dec, 10));
    println(apply(&inc, 10));

    Ops ops = { inc, 10 };
    println(ops.callback(5));
    ops.callback = dec;
    println(ops.callback(5));

    fn(i32): i32 returned = choose();
    println(returned(7));
    println(choose()(7));

    fn(i32): i32 fns[2] = { inc, dec };
    println(fns[0](4));
    println(fns[1](4));

    fn(i32): i32 maybe = null;
    if (maybe == null) {
        println("null");
    }
    maybe = inc;
    println(maybe(30));

    fn(i32): i32 int_fn = twice;
    fn(f64): f64 float_fn = twice;
    println(int_fn(4), " ", float_fn(1.5));
    println(gcb(20));

    println(gapply(inc, 5));
    println(sizeof(fn(i32): i32));

    atexit(goodbye);
    println("main done");
}
"""
case(
    "function-pointers",
    {"a.grm": function_pointers},
    "5\n3\n6\n9\n11\n6\n4\n8\n8\n5\n3\nnull\n31\n8 3\n21\n6\n8\nmain done\ngoodbye\n",
)

defer_cleanup = """
fn retval(): i32 {
    i32 x = 5;
    defer x = 100;
    return x;
}

fn nested_return(): i32 {
    defer println("nested-return-outer");
    {
        defer println("nested-return-inner");
        return 7;
    }
}

fn normal(): void {
    defer println("n1");
    defer println("n2");
    println("normal");
}

fn early(): void {
    defer println("early-cleanup");
    println("before-return");
    return;
}

fn loop(): void {
    for (i32 i = 0; i < 3; i++) {
        defer println("loop-clean", i);
        if (i == 1) { continue; }
        if (i == 2) { break; }
        println("loop-body", i);
    }
    println("loop-end");
}

fn nested(): void {
    defer println("nested-outer-2");
    defer println("nested-outer-1");
    {
        defer println("nested-inner");
        println("nested-body");
    }
    println("nested-after");
}

fn branch(bool cond): void {
    if (cond) {
        defer println("branch-defer");
        println("branch-body");
    } else {
        println("else");
    }
    println("after-branch");
}

fn main() {
    println(retval());
    println(nested_return());
    normal();
    early();
    loop();
    nested();
    branch(true);
    branch(false);
    {
        defer println("block-defer");
        println("block-body");
    }
    println("done");
}
"""
case(
    "defer-cleanup",
    {"a.grm": defer_cleanup},
    "5\nnested-return-inner\nnested-return-outer\n7\nnormal\nn2\nn1\n"
    "before-return\nearly-cleanup\nloop-body0\nloop-clean0\nloop-clean1\n"
    "loop-clean2\nloop-end\nnested-body\nnested-inner\nnested-after\n"
    "nested-outer-1\nnested-outer-2\nbranch-body\nbranch-defer\n"
    "after-branch\nelse\nafter-branch\nblock-body\nblock-defer\ndone\n",
)

switch_behavior = """
enum Mode { IDLE = 0, MOVE, ATTACK, DEAD };

fn score(Mode m): i32 {
    switch (m) {
        case IDLE: return 1;
        case Mode.MOVE: return 2;
        case ATTACK: return 3;
        case DEAD: return 4;
    }
    return 0;
}

fn main() {
    println(score(IDLE), " ", score(MOVE), " ", score(ATTACK), " ", score(DEAD));

    i32 x = 2;
    i32 result = 0;
    switch (x) {
        case 1: result += 1; break;
        case 2: result += 2;
        case 3: result += 3; break;
        default: result += 9;
    }
    println(result);

    Mode m = MOVE;
    i32 r = 0;
    switch (m) {
        case IDLE: r = 1; break;
        default: r = 9; break;
    }
    println(r);

    for (i32 i = 0; i < 3; i++) {
        switch (i) {
            case 1: break;
            default: print("default", i, " "); break;
        }
        println("after", i);
    }

    switch (x) {
        case 2:
            defer println("case2-defer");
            println("case2");
        case 3:
            defer println("case3-defer");
            println("case3");
            break;
        default:
            break;
    }

    i32 count = 0;
    for (i32 i = 0; i < 4; i++) {
        switch (i) {
            case 1: continue;
            case 2: break;
            default:
                count += i;
                break;
        }
        count += 10;
    }
    println(count);
}
"""
case(
    "switch-behavior",
    {"a.grm": switch_behavior},
    "1 2 3 4\n5\n9\ndefault0 after0\nafter1\ndefault2 after2\n"
    "case2\ncase2-defer\ncase3\ncase3-defer\n33\n",
)

math_helpers = """
import "math.grm"

fn main() {
    println(sqrtf(9.0), " ", sqrf(3.0), " ", clampf(5.0, 0.0, 4.0));
    println(lerpf(2.0, 4.0, 0.25), " ", signf(-2.5));
    println(nearly_equal(1.0, 1.0000005), " ", nearly_equal(1.0, 1.1));
    println(invsqrtf(4.0), " ", fabsf(-3.5));
    println(sin(0.0), " ", sqrt(16.0));
    println(abs(-5), " ", abs(-2.5f), " ", abs(-2.5));
    println(abs((i64)-5), " ", floor(2.9), " ", ceil(2.1));
}
"""
case(
    "math-helpers",
    {"a.grm": math_helpers, "math.grm": MATH_LIB},
    "3 9 4\n2.5 -1\ntrue false\n0.5 3.5\n0 4\n"
    "5 2.5 2.5\n5 2 3\n",
)

with open(os.path.join(ROOT, "bindings/hashmap.grm"), encoding="utf-8") as fh:
    HASHMAP_LIB = fh.read()
hashmap_behavior = """
import "hashmap.grm"

fn main() {
    HashMap<string, i32> map;
    map.init(hash_string, equal_string);
    map.put("one", 1);
    map.put("two", 2);
    map.put("one", 10);
    println(map.count, " ", map.get("one", -1), " ", map.has("two"), " ", map.has("three"));
    println(map.remove("two"), " ", map.remove("two"), " ", map.get("two", -1));
    map.delete();

    HashMap<i32, i32> nmap;
    nmap.init(hash_i32, equal_i32);
    for (i32 i = 0; i < 1000; i++) {
        nmap.put(i, i * i);
    }
    println(nmap.count, " ", nmap.get(500, -1), " ", nmap.get(999, -1), " ", nmap.has(1000));
    nmap.remove(500);
    println(nmap.has(500), " ", nmap.get(500, -1));
    nmap.clear();
    println(nmap.count, " ", nmap.has(1));
    nmap.put(7, 49);
    println(nmap.get(7, -1));
    nmap.delete();

    HashMap<void*, i32> ptrs;
    ptrs.init(hash_pointer, equal_pointer);
    i32 a = 1;
    i32 b = 2;
    void* pa = &a;
    void* pb = &b;
    ptrs.put(pa, 10);
    ptrs.put(pb, 20);
    println(ptrs.get(pa, -1), " ", ptrs.get(pb, -1), " ", ptrs.has(pa));
    ptrs.delete();

    HashMap<i32, i32> tmap;
    tmap.init(hash_i32, equal_i32);
    for (i32 i = 0; i < 50; i++) { tmap.put(i, i); }
    for (i32 i = 0; i < 40; i++) { tmap.remove(i); }
    for (i32 i = 50; i < 100; i++) { tmap.put(i, i * 2); }
    println(tmap.count, " ", tmap.get(90, -1), " ", tmap.has(10), " ", tmap.get(10, -1));
    tmap.delete();
}
"""
case(
    "hashmap-behavior",
    {"a.grm": hashmap_behavior, "hashmap.grm": HASHMAP_LIB},
    "2 10 true false\ntrue false -1\n1000 250000 998001 false\n"
    "false -1\n0 false\n49\n10 20 true\n60 180 false -1\n",
)

indexed_fields = """
import "list.grm"

struct Box {
    @i32 values[4];
    i32 extra;
};

struct Model {
    i32* vertices;
    i32* faces;
};

fn main() {
    List<i32> list;
    list.add(10);
    list.add(20);
    println(list[0], " ", list[1]);
    list[0] = 7;
    println(list.items[0], " ", list[1]);
    i32* p = &list[1];
    *p = 30;
    println(list.get(1));

    Box box;
    box.values[2] = 5;
    println(box[2]);
    box[2] = 6;
    println(box.values[2], " ", box.extra);

    List<i32>* lp = &list;
    println((*lp)[0]);
    list.delete();
}
"""
case(
    "indexed-fields",
    {"a.grm": indexed_fields, "list.grm": LIST_LIB},
    "10 20\n7 20\n30\n5\n6 0\n7\n",
)

init_list_args = """
struct Vec3 { f32 x; f32 y; f32 z; };
struct A { i32 x; i32 y; };
struct B { A a; i32 n; i32 buf[2]; };
struct P { string name; i32 age; };

fn Project(Vec3 v): Vec3 {
    return { v.x + 1.0, v.y + 2.0, v.z * 2.0 };
}

fn make(Vec3 v = { 1.0, 2.0, 3.0 }): Vec3 { return v; }

fn sum(B b): i32 {
    return b.a.x + b.a.y + b.n + b.buf[0] + b.buf[1];
}

fn show(P p): void { println(p.name, " ", p.age); }

fn main() {
    Vec3 p = Project({ 0.0, 0.0, 5.0 });
    println(p.x, " ", p.y, " ", p.z);

    println(sum({ { 1, 2 }, 3, { 4, 5 } }));
    println(sum({ .a = { .y = 9 }, .buf = { 6 } }));
    show({ "Ada", 36 });

    Vec3 d = make();
    println(d.x, " ", d.y, " ", d.z);

    p = { 10.0, 20.0, 30.0 };
    println(p.x, " ", p.y, " ", p.z);
}
"""
case(
    "init-list-arguments",
    {"a.grm": init_list_args},
    "1 2 10\n15\n15\nAda 36\n1 2 3\n10 20 30\n",
)

loops = """
fn main() {
    i32 sum = 0;
    for (i32 i = 0; i < 10; i++) {
        if (i == 5) { continue; }
        sum += i;
    }
    println(sum);
    i32 n = 3;
    while (n > 0) {
        print(n);
        n--;
    }
    println("");
    i32 j = 0;
    for (;;) {
        j++;
        if (j == 2) break;
    }
    println(j);
}
"""
case("loops", {"a.grm": loops}, "40\n321\n2\n")

overloads = """
fn f(i32 x): i32 { return 1; }
fn f(i64 x): i32 { return 2; }
fn f(i32 a, i32 b = 5): i32 { return a + b; }

fn main() {
    println(f(9));
    println(f(10000000000));
    println(f(1, 2));
}
"""
case("overloads", {"a.grm": overloads}, "1\n2\n3\n")

globals = """
i32 counter = 2;
string greeting = "hi";
i32! BASE = 5;

fn bump() { counter += 1; }

fn main() {
    println(greeting);
    bump();
    println(counter);
    println(BASE);
}
"""
case("globals", {"a.grm": globals}, "hi\n3\n5\n")

sizeof_case = """
struct P { i32 x; i64 y; };
fn main() {
    println(sizeof(i32));
    println(sizeof(P));
    println(sizeof(string));
}
"""
case("sizeof", {"a.grm": sizeof_case}, "4\n16\n24\n")

pointer_method = """
struct Counter { i32 n; };
fn inc(Counter* c, i32 by = 1) { c.n += by; }

fn main() {
    Counter c;
    c.inc(4);
    println(c.n);
    Counter* p = alloc(sizeof(Counter));
    p.inc(2);
    println(p.n);
    free(p);
}
"""
case("pointer-method", {"a.grm": pointer_method}, "4\n2\n")

null_ptr = """
struct Dog { i32 age; };
fn main() {
    Dog* p = null;
    if (p == null) {
        println("null");
    }
}
"""
case("null", {"a.grm": null_ptr}, "null\n")

nullptr_case = """
fn nil(): nullptr { return nullptr; }
fn main() {
    void* p = nullptr;
    nullptr q = nullptr;
    i32* n = nullptr;
    if (p == nullptr && q == nullptr && n == null) {
        println("nullptr");
    }
    void* r = nil();
    if (r == nullptr) { println("returned"); }
}
"""
case("nullptr", {"a.grm": nullptr_case}, "nullptr\nreturned\n")

unicode = """
fn main() {
    println("héllo 🌍");
    println("日本語");
}
"""
case("unicode", {"a.grm": unicode}, "héllo 🌍\n日本語\n")

multi_file_a = """
struct Pair { i32 a; i32 b; };
fn make_pair(i32 a, i32 b): Pair {
    Pair p = { a, b };
    return p;
}
"""
multi_file_b = """
fn main() {
    Pair p = make_pair(6, 7);
    println(p.a * p.b);
}
"""
case(
    "unity-build",
    {"pair.grm": multi_file_a, "main.grm": multi_file_b},
    "42\n",
)

import_helper = """
fn answer(): i32 { return 42; }
"""
case(
    "import-bare",
    {"main.grm": "import helper.grm\nfn main() { println(answer()); }\n",
     "helper.grm": import_helper},
    "42\n",
)
case(
    "import-quoted",
    {"main.grm": 'import "helper.grm";\nfn main() { println(answer()); }\n',
     "helper.grm": import_helper},
    "42\n",
)
case(
    "import-transitive",
    {
        "main.grm": "import mid.grm;\nfn main() { println(answer()); }\n",
        "mid.grm": "import leaf.grm;\nfn answer(): i32 { return leaf(); }\n",
        "leaf.grm": "fn leaf(): i32 { return 7; }\n",
    },
    "7\n",
)
case(
    "import-transitive-visibility",
    {
        "main.grm": "import mid.grm;\nfn main() { println(leaf()); }\n",
        "mid.grm": "import leaf.grm;\nfn mid_value(): i32 { return leaf(); }\n",
        "leaf.grm": "fn leaf(): i32 { return 13; }\n",
    },
    "13\n",
)
case(
    "import-diamond",
    {
        "main.grm": "import a.grm;\nimport b.grm;\nfn main() { println(aval() + bval()); }\n",
        "a.grm": "import shared.grm;\nfn aval(): i32 { return shared(); }\n",
        "b.grm": "import shared.grm;\nfn bval(): i32 { return shared(); }\n",
        "shared.grm": "fn shared(): i32 { return 9; }\n",
    },
    "18\n",
)
case(
    "import-sibling-relative",
    {
        "main.grm": "import lib/one.grm;\nfn main() { println(one()); }\n",
        "lib/one.grm": "import two.grm;\nfn one(): i32 { return two(); }\n",
        "lib/two.grm": "fn two(): i32 { return 11; }\n",
    },
    "11\n",
)
extern_fn = """
extern fn abs(i32 x): i32;

fn main() {
    println(abs(-42));
}
"""
case("extern-fn", {"a.grm": extern_fn}, "42\n")

cstr_literals = """
fn main() {
    cstr p = c"hello";
    if (p != null) {
        println("cstr-ok");
    }
    println(sizeof(cstr));
}
"""
case("cstr-literals", {"a.grm": cstr_literals}, "cstr-ok\n8\n")

disk_case(
    "import-from-disk",
    {
        "main.grm": "import lib/arena.grm;\nfn main() { println(arena_value()); }\n",
        "lib/arena.grm": "fn arena_value(): i32 { return 5; }\n",
    },
    "5\n",
)

cstr_conversion = """
fn main() {
    string s = "héllo";
    cstr c = s.to_cstr();
    println(c[0], " ", c[1], " ", c[2], " ", c[3], " ", c[4], " ", c[5]);
    free(c);

    cstr d = string_to_cstr(s);
    println(d[0], " ", d[1]);
    free(d);
}
"""
case(
    "cstr-conversion",
    {"a.grm": cstr_conversion},
    "104 195 169 108 108 111\n104 195\n",
)

nested_and_arrays = """
struct Inner { i32 x; };
struct Node {
    i32 v;
    Node* next;
    Inner inner;
    i32 buf[3];
};

fn main() {
    Node n;
    n.inner.x = 5;
    n.buf[1] = 7;
    println(n.inner.x);
    println(n.buf[1]);
    println(n.v);
    if (n.next == null) { println("no-next"); }
}
"""
case("nested-fields", {"a.grm": nested_and_arrays}, "5\n7\n0\nno-next\n")

array_decay = """
fn sum(i32* xs, i32 n): i32 {
    i32 s = 0;
    for (i32 i = 0; i < n; i++) { s += xs[i]; }
    return s;
}

fn main() {
    i32 a[4] = { 1, 2, 3, 4 };
    println(sum(a, 4));
    i32* p = a;
    println(p[2]);
}
"""
case("array-decay", {"a.grm": array_decay}, "10\n3\n")

floats = """
fn main() {
    f64 x = 1.5;
    f32 y = 2.25;
    println(x + y);
    println(1e3);
    f64! pi = 3.5;
    println(pi);
}
"""
case("floats", {"a.grm": floats}, "3.75\n1000\n3.5\n")

scientific_literals = """
fn f(f32 x): i32 { return 1; }
fn f(f64 x): i32 { return 2; }

fn main() {
    println(.5, " ", 5., " ", 5.e2, " ", .5e-2);
    println(1e3, " ", 1.5e-3, " ", 1E+3);
    println(1.0f, " ", 1e3f, " ", 1.0L);
    println(f(1.0f), " ", f(1.0), " ", f(1e3f), " ", f(1e3));
}
"""
case(
    "scientific-literals",
    {"a.grm": scientific_literals},
    "0.5 5 500 0.005\n1000 0.0015 1000\n1 1000 1\n1 2 1 2\n",
)

# libm is linked by grimc itself, so an explicit --ldflag -lm is not needed.
link_case(
    "libm-auto-link",
    {
        "main.grm": """
extern fn sqrt(f64 x): f64;
extern fn sqrtf(f32 x): f32;

fn main() {
    println(sqrt(2.25));
    println(sqrtf(9.0f));
}
""",
    },
    "1.5\n3\n",
    [],
)

global_aggregates = """
struct V { i32 x; i32 y; };
V g = { 2, 3 };
i32 arr[3] = { 1, 2, 3 };
string words[2] = { "one", "two" };

fn main() {
    println(g.x + g.y + arr[2]);
    println(words[0]);
    println(words[1]);
}
"""
case("global-aggregates", {"a.grm": global_aggregates}, "8\none\ntwo\n")

const_struct = """
struct C { i32 x; };
fn main() {
    C! c = { 4 };
    println(c.x);
}
"""
case("const-struct", {"a.grm": const_struct}, "4\n")

explicit_receiver = """
struct A { i32 n; };
fn bump(A* a, i32 by) { a.n += by; }
fn main() {
    A a;
    bump(&a, 3);
    println(a.n);
}
"""
case("explicit-receiver", {"a.grm": explicit_receiver}, "3\n")

string_fields = """
struct P { string name; };
fn main() {
    P p = { "a" };
    p.name.set("b");
    println(p.name);
    P q = { "c" };
    q.name = "d";
    println(q.name);
    println(p.name.length());
}
"""
case("string-fields", {"a.grm": string_fields}, "b\nd\n1\n")

default_global = """
i32! DEFAULT = 42;
fn f(i32 x = DEFAULT): i32 { return x; }
fn main() {
    println(f());
    println(f(1));
}
"""
case("default-global", {"a.grm": default_global}, "42\n1\n")

realloc_case = """
fn main() {
    i32* xs = alloc(2 * sizeof(i32));
    xs[0] = 1;
    xs[1] = 2;
    i32* ys = realloc(xs, 4 * sizeof(i32));
    ys[2] = 3;
    ys[3] = 4;
    println(ys[0] + ys[1] + ys[2] + ys[3]);
    free(ys);
}
"""
case("realloc", {"a.grm": realloc_case}, "10\n")

c_keywords = """
struct int { i32 string; };
fn main() {
    int x;
    x.string = 4;
    println(x.string);
    i32 static = 3;
    println(static);
}
"""
case("c-keyword-identifiers", {"a.grm": c_keywords}, "4\n3\n")

const_pointer_escape = """
i32! X = 5;
fn main() {
    i32* p = &X;
    *p = 7;
    println(X);
}
"""
case("const-address", {"a.grm": const_pointer_escape}, "7\n")

nested_init_list = """
struct A { i32 x; i32 y; };
struct B { A a; i32 n; i32 buf[2]; };
fn main() {
    B b = { { 1, 2 }, 3, { 4, 5 } };
    println(b.a.x + b.a.y + b.n + b.buf[0] + b.buf[1]);
    B c = { .a = { .y = 9 }, .buf = { 6 } };
    println(c.a.y);
    println(c.buf[0]);
}
"""
case("nested-init-list", {"a.grm": nested_init_list}, "15\n9\n6\n")

chars = """
fn main() {
    char c = 'é';
    println(c);
    println(c == 'é');
    char nl = '\\n';
    println(nl == '\\n');
}
"""
case("char-literals", {"a.grm": chars}, "é\ntrue\ntrue\n")

f16_case = """
fn main() {
    f16 half = 1.5;
    println(half);
}
"""
case("f16", {"a.grm": f16_case}, "1.5\n")

casts = """
struct Dog { i32 age; };
fn main() {
    f64 x = 3.9;
    println((i32)x);
    i32 n = 65;
    println((char)n);
    u8* p = (u8*)alloc(4);
    p[0] = 1;
    println(p[0]);
    free(p);
    i64 big = (i64)1 << 40;
    println(big);
    void* raw = alloc(sizeof(Dog));
    Dog* d = (Dog*)raw;
    d.age = 5;
    println(d.age);
    free(raw);
}
"""
case("casts", {"a.grm": casts}, "3\nA\n1\n1099511627776\n5\n")


DIAGS = []


def diag(name, source, substring):
    DIAGS.append((name, {"a.grm": source}, substring))


diag(
    "diag-type-mismatch",
    'fn main() { i32 x = "hello"; }\n',
    "cannot initialize i32 with string",
)
diag(
    "diag-unknown-field",
    "struct D { i32 x; };\nfn main() { D d; d.y = 1; }\n",
    "has no field named 'y'",
)
diag(
    "diag-duplicate-signature",
    "fn f(i32 a) {}\nfn f(i32 b) {}\n",
    "duplicate function signature",
)
diag(
    "diag-ambiguous",
    "fn f(i32 a) {}\nfn f(i64 a) {}\nfn main() { u32 x = 1; f(x); }\n",
    "ambiguous call",
)
diag(
    "diag-break",
    "fn main() { break; }\n",
    "'break' outside of a loop",
)
diag(
    "diag-const-assign",
    "i32! N = 3;\nfn main() { N = 4; }\n",
    "cannot assign to a constant value",
)
diag(
    "diag-struct-cycle",
    "struct A { B b; };\nstruct B { A a; };\n",
    "struct layout cycle",
)
diag(
    "diag-for-init-list",
    "struct D { i32 x; };\nfn main() { for (D d = { 1 }; false; ) {} }\n",
    "initializer lists are not supported in a for-loop initializer",
)
diag(
    "diag-reserved-name",
    "fn main() { i32 grim_x = 1; }\n",
    "reserved for the runtime",
)
diag(
    "diag-arrow",
    "struct D { i32 x; };\nfn main() { D* p = null; p->x = 1; }\n",
    "uses '.'",
)
diag(
    "diag-no-overload",
    "fn f(i32 a) {}\nfn main() { f(\"x\"); }\n",
    "no overload of 'f' matches",
)
diag(
    "diag-void-field",
    "struct V { void x; };\n",
    "struct fields cannot have type void",
)
diag(
    "diag-string-len-field",
    "fn main() { string s; println(s.len); }\n",
    "use .length()",
)
diag(
    "diag-string-cap-field",
    "fn main() { string s; println(s.cap); }\n",
    "string capacity is internal",
)
diag(
    "diag-del-removed",
    "fn main() { i32* p = null; del(p); }\n",
    "unknown function 'del'",
)
diag(
    "diag-string-free-method-removed",
    "fn main() { string s; s.free(); }\n",
    "no overload of 'free' takes string* as its first argument",
)
diag(
    "diag-init-list-primitive",
    "fn f(i32 x): void {}\nfn main() { f({ 1 }); }\n",
    "no overload of 'f' matches arguments (initializer list)",
)
diag(
    "diag-init-list-compound-assign",
    "struct V { i32 x; };\nfn main() { V v; v += { 1 }; }\n",
    "initializer lists can only be used with plain '='",
)
diag(
    "diag-print-struct",
    "struct D { i32 x; };\nfn main() { D d; println(d, 1); }\n",
    "cannot print value of type D",
)
diag(
    "diag-nullptr-pointer",
    "fn main() { nullptr* p = nullptr; }\n",
    "'nullptr' is already a pointer type",
)
diag(
    "diag-cstr-pointer",
    "fn main() { cstr* p = null; }\n",
    "'cstr' is already a pointer type",
)
diag(
    "diag-extern-default",
    "extern fn f(i32 x = 1): void;\nfn main() {}\n",
    "extern functions cannot have default arguments",
)
diag(
    "diag-extern-body",
    "extern fn f(i32 x): void { }\nfn main() {}\n",
    "expected ';'",
)
case(
    "import-direct-isolation",
    {
        "main.grm": "import a.grm;\nimport b.grm;\nimport b2.grm;\nfn main() { println(secret()); }\n",
        "a.grm": "import b2.grm;\nfn aval(): i32 { return secret(); }\n",
        "b.grm": "import b2.grm;\nfn bval(): i32 { return secret(); }\n",
        "b2.grm": "fn secret(): i32 { return 7; }\n",
    },
    "7\n",
)
DIAGS.append(
    (
        "diag-import-isolation",
        {
            "main.grm": "import a.grm;\nimport b.grm;\nfn main() { println(aval()); }\n",
            "a.grm": "fn aval(): i32 { return secret(); }\n",
            "b.grm": "import b2.grm;\nfn bval(): i32 { return secret(); }\n",
            "b2.grm": "fn secret(): i32 { return 7; }\n",
        },
        "unknown function 'secret'",
    )
)
diag(
    "diag-const-param-assign",
    "fn f(i32! a): i32 { a = 3; return a; }\nfn main() { println(f(1)); }\n",
    "cannot assign to a constant value",
)
diag(
    "diag-enum-type-mismatch",
    "enum Mode { IDLE = 0 };\nenum State { IDLE = 0 };\n"
    "fn main() { Mode m = State.IDLE; }\n",
    "cannot initialize Mode with State",
)
diag(
    "diag-enum-compare-mismatch",
    "enum Mode { IDLE = 0 };\nenum State { IDLE = 0 };\n"
    "fn main() { Mode m = IDLE; State s = State.IDLE; println(m == s); }\n",
    "cannot compare Mode and State",
)
diag(
    "diag-enum-no-context",
    "enum Mode { IDLE = 0 };\nenum State { IDLE = 0 };\n"
    "fn main() { println(IDLE); }\n",
    "ambiguous call to 'println'",
)
diag(
    "diag-enum-bad-member",
    "enum Mode { IDLE = 0 };\nfn main() { Mode m = Mode.NOPE; }\n",
    "enum 'Mode' has no member named 'NOPE'",
)
diag(
    "diag-enum-int-mismatch",
    "enum Mode { IDLE = 0 };\nfn main() { Mode m = 0; }\n",
    "cannot initialize Mode with i32",
)
diag(
    "diag-function-pointer-mismatch",
    "fn f(f64 x): i32 { return 1; }\n"
    "fn main() { fn(i32): i32 cb = f; }\n",
    "no function 'f' matches function type fn(i32): i32",
)
diag(
    "diag-defer-return",
    "fn f(): i32 { defer { return 1; } return 0; }\n",
    "cannot return from inside a deferred statement",
)
diag(
    "diag-defer-var-decl",
    "fn f(): void { defer i32 x = 1; }\n",
    "a deferred statement cannot be a variable declaration",
)
diag(
    "diag-switch-enum-missing",
    "enum Mode { A = 0, B };\n"
    "fn main() { Mode m = A; switch (m) { case A: break; } }\n",
    "switch on enum 'Mode' is not exhaustive; missing cases: B",
)
diag(
    "diag-switch-duplicate-case",
    "fn main() { i32 x = 0; switch (x) { case 1: break; case 1: break; } }\n",
    "duplicate switch case value 1",
)
diag(
    "diag-switch-bad-type",
    "fn main() { string s = \"x\"; switch (s) { default: break; } }\n",
    "switch expression must be an integer or enum, got string",
)
diag(
    "diag-indexed-field-count",
    "struct Bad { @i32* a; @i32* b; };\nfn main() {}\n",
    "may have at most one indexed field",
)
diag(
    "diag-indexed-field-type",
    "struct Bad { @i32 x; };\nfn main() {}\n",
    "an indexed field must have a pointer or fixed-array type",
)
DIAGS.append(
    (
        "diag-missing-import",
        {"a.grm": 'import "nope.grm";\nfn main() {}\n'},
        "cannot import 'nope.grm'",
    )
)
DIAGS.append(
    (
        "diag-import-cycle",
        {
            "a.grm": "import b.grm;\nfn main() {}\n",
            "b.grm": "import a.grm;\n",
        },
        "circular import",
    )
)


def run_case(name, files, expected, exit_code, cc, disk_entry=None, ldflags=None):
    tmp = tempfile.mkdtemp(prefix="grimtest-", dir="/tmp/opencode")
    try:
        if disk_entry is not None:
            for rel, text in files.items():
                path = os.path.join(tmp, rel)
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
            sources = {os.path.join(tmp, disk_entry): files[disk_entry]}
        else:
            sources = files
        try:
            c_code = transpile(sources)
        except GrimError as exc:
            return f"transpile error: {format_error(exc, sources)}"
        cpath = os.path.join(tmp, "out.c")
        exe = os.path.join(tmp, "out")
        with open(cpath, "w", encoding="utf-8") as fh:
            fh.write(c_code)
        proc = subprocess.run(
            [cc, "-std=c11", "-O2", "-w", "-o", exe, cpath, *(ldflags or [])],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            return f"C compile failed:\n{proc.stderr}"
        run = subprocess.run([exe], capture_output=True, text=True)
        if run.stdout != expected:
            return (
                f"stdout mismatch\n--- expected ---\n{expected!r}"
                f"\n--- actual ---\n{run.stdout!r}\nstderr: {run.stderr}"
            )
        if run.returncode != exit_code:
            return f"exit code {run.returncode}, expected {exit_code}"
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_include_case(cc):
    """Check imports resolved from GRIM_INCLUDE_PATH."""
    tmp = tempfile.mkdtemp(prefix="griminc-", dir="/tmp/opencode")
    old = os.environ.get("GRIM_INCLUDE_PATH")
    try:
        with open(os.path.join(tmp, "std_lib.grm"), "w", encoding="utf-8") as fh:
            fh.write("fn answer(): i32 { return 21; }\n")
        os.environ["GRIM_INCLUDE_PATH"] = tmp
        return run_case(
            "include-path",
            {"a.grm": "import std_lib\nfn main() { println(answer() * 2); }\n"},
            "42\n",
            0,
            cc,
        )
    finally:
        if old is None:
            os.environ.pop("GRIM_INCLUDE_PATH", None)
        else:
            os.environ["GRIM_INCLUDE_PATH"] = old
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    os.makedirs("/tmp/opencode", exist_ok=True)
    cc = os.environ.get("CC", "cc")
    if shutil.which(cc) is None:
        print(f"error: C compiler '{cc}' not found", file=sys.stderr)
        return 1
    failures = 0
    for name, files, expected, exit_code in CASES:
        error = run_case(name, files, expected, exit_code, cc)
        if error is None:
            print(f"ok   {name}")
        else:
            failures += 1
            print(f"FAIL {name}\n{error}\n")

    for name, files, expected, exit_code in DISK_CASES:
        error = run_case(name, files, expected, exit_code, cc, disk_entry="main.grm")
        if error is None:
            print(f"ok   {name}")
        else:
            failures += 1
            print(f"FAIL {name}\n{error}\n")

    for name, files, expected, exit_code, ldflags in LINK_CASES:
        error = run_case(name, files, expected, exit_code, cc, ldflags=ldflags)
        if error is None:
            print(f"ok   {name}")
        else:
            failures += 1
            print(f"FAIL {name}\n{error}\n")

    error = run_include_case(cc)
    if error is None:
        print("ok   include-path")
    else:
        failures += 1
        print(f"FAIL include-path\n{error}\n")

    for name, files, substring in DIAGS:
        try:
            transpile(files)
        except GrimError as exc:
            if substring in exc.message:
                print(f"ok   {name}")
            else:
                failures += 1
                print(f"FAIL {name}: message {exc.message!r} lacks {substring!r}\n")
        else:
            failures += 1
            print(f"FAIL {name}: expected a compile error\n")

    total = len(CASES) + len(DISK_CASES) + len(LINK_CASES) + 1 + len(DIAGS)
    print(f"\n{total - failures}/{total} tests passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
