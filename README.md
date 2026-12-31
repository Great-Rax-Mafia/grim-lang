# GrimLang → C transpiler

> **Preview release 0.1.0 — unstable.** GrimLang is in initial development
> (major version 0). The language, standard library, bindings, and generated
> output may change incompatibly between preview releases. Do not expect code
> written against 0.x to remain compatible until 1.0.0. See
> [`VERSIONING.md`](VERSIONING.md).

`grimc` translates **GrimLang** (`.grm`) — a small, low-level, C-like language —
into a single C11 translation unit. The language design lives in
[`grim-design`](grim-design); this repository is a working implementation of it.
GrimLang is a GRM project.

No headers, no build system, no runtime dependency: the generated C contains an
embedded runtime and can be compiled with any C11 compiler.

```console
$ ./grimc --run examples/hello.grm
Hello, Grim!
```

## Quick start

Requirements: Python 3.9+ and a C compiler (`cc`, `gcc`, or `clang`).

To install all bindings into `/usr/include/grim` and link `grimc` into
`/usr/bin`, run:

```console
./install.sh
```

The installer uses `sudo` only when needed, accepts `--prefix DIR` for a custom
prefix, and supports `--uninstall`. The equivalent `make install` target is
also available. With a custom prefix, set
`GRIM_INCLUDE_PATH="$PREFIX/include/grim"` when compiling.

```console
# transpile to C next to the input: examples/hello.c
./grimc examples/hello.grm

# choose the C output path ('-' writes C to stdout)
./grimc examples/hello.grm -o build/hello.c

# transpile and compile to an executable
./grimc examples/hello.grm --exe build/hello

# transpile, compile, and run
./grimc --run examples/strings.grm

# imports are followed automatically
./grimc --run src/main.grm

# a unity build also works: all .grm files form one program
./grimc --run src/types.grm src/main.grm
```

Options:

```
-o, --output PATH   write C to PATH (default: <first input>.c, '-' for stdout)
    --exe PATH      compile the generated C to an executable at PATH
    --run           compile and run the program
    --cc NAME       C compiler to use (default: $CC or cc)
    --cflag FLAG    extra C compiler flag (repeatable)
    --ldflag FLAG   extra C linker flag (repeatable)
    --pkg-config PKG
                    add PKG's cflags/libs (repeatable)
    --keep          keep generated C when using --run
```

## The language

GrimLang keeps C's machine model: raw unchecked pointers, no bounds checking,
no null safety, no borrow checker, and no automatic cleanup for raw memory.
String buffers are the exception: the runtime releases them at exit. What it
adds is convenience: structs without typedef, methods on struct pointers,
overloading, default arguments, const values, zero-initialized structs, and a
real string type.

### Imports

Split a program across `.grm` files with `import`. Paths are resolved relative
to the importing file, and the `.grm` extension may be omitted:

```grim
import arena.grm;
import "lib/strings.grm";
```

A trailing semicolon is optional. Bare paths are convenient for short names;
use the quoted form for paths containing spaces.

Import resolution is transitive and each file is compiled at most once, so
diamond dependencies are harmless. Circular imports are a compile error.
Imported declarations are processed before the importing file, which also means
their runtime global initializers run first.

Declaration visibility follows the import path: a file can use declarations
from every file reachable through its imports. If `b.grm` imports `b2.grm`, then
a file importing `b.grm` can use `b2.grm` too. A file that does not import
`b.grm`, even if both are imported by `main.grm`, cannot see `b2.grm`.

There are no modules or namespaces: the generated C translation unit still has
one global namespace. Files passed directly to `grimc` are deduplicated against
imports. Direct compiler inputs that are not themselves imported (root files)
are treated as one import group, so they can use each other and their
transitive imports.

If an import is not found relative to the importing file, GrimLang also searches
the directories in `GRIM_INCLUDE_PATH` (`:`-separated on Unix) and then
`/usr/include/grim`. Standard-library files in `bindings/` (such as `bindings/math.grm`) can be
used with just:

```grim
import math
```

### Types

| GrimLang | C representation | Size |
|---|---|---|
| `i8`, `i16`, `i32`, `i64` | `int8_t` … `int64_t` | 1, 2, 4, 8 |
| `u8`, `u16`, `u32`, `u64` | `uint8_t` … `uint64_t` | 1, 2, 4, 8 |
| `f16`, `f32`, `f64` | `_Float16` (falls back to `float`), `float`, `double` | 2, 4, 8 |
| `bool` | `uint8_t` | 1 |
| `char` | `uint32_t` (UTF-32 code point) | 4 |
| `string` | `struct { char* data; u64 len; u64 cap; }` | 24 |
| `void` | `void` | — |
| `T*` | `T*` | 8 |
| `nullptr` | `void*` | 8 |
| `cstr` | `uint8_t*` (UTF-8 C string) | 8 |

`null` and `nullptr` are null pointer constants of type `void*`. `nullptr` can
also be used as a type spelling for `void*`:

```grim
void* p = nullptr;
nullptr q = nullptr;
```

### Indexed fields

A struct can mark one pointer or fixed-array field with `@` as its subscript
backing. Then `value[i]` is exactly `value.field[i]`, with no function call or
dispatch:

```grim
struct List<T> {
    @T* items;
    u64 count;
    u64 capacity;
};

List<i32> list;
list.add(10);
list.add(20);

println(list[0]);  // same as list.items[0]
list[1] = 30;      // same as list.items[1] = 30
```

Rules:

- At most one `@` field per struct.
- The `@` field must be a pointer or fixed-array field; `void*` is rejected.
- `value[i]` preserves lvalue behavior: assignment, `&value[i]`, and field
  access work through the backing field.
- Indexing a **pointer to a struct** still means C pointer indexing. To use the
  struct’s indexed field through a pointer, dereference first:
  ```grim
  List<i32>* p = &list;
  i32 first = (*p)[0];
  ```
- `@` does not check bounds, consult `count`, allocate, or call user code.
- The field remains directly accessible as `.items`; `@` is only a shortcut.
- Structs without an `@` field keep their existing non-indexable behavior.
- Multiple table-like fields (`vertices`, `faces`, etc.) mean the user should
  simply omit the marker; there is no ambiguous indexing.

### Enums

Enums are distinct, `i32`-backed types:

```grim
enum Mode { IDLE = 0, MOVE, ATTACK = 10 };

Mode current = IDLE;        // inferred from target type Mode
Mode other = Mode.MOVE;     // qualified form is always valid

fn set_mode(Mode m): void { /* ... */ }
set_mode(ATTACK);
```

Enum members are scoped to their enum, so two enums may both define `IDLE`
without colliding. Bare members resolve only in contexts with an expected enum
type: declarations, assignments, returns, function arguments, default
parameters, initializer lists, and equality. Ordinary identifiers take
precedence over enum members. `Mode.IDLE` always works.

Values are explicit when given and otherwise auto-increment from the previous
value. `Mode` is not implicitly interchangeable with `i32`; use
`(i32)Mode.IDLE` or `(Mode)value` for explicit conversion. Equality is allowed
only between the same enum type.

### Switch

`switch` selects a case using integer or enum values and uses C-like
fallthrough unless `break` is used:

```grim
Mode mode = MOVE;

switch (mode) {
    case IDLE:
        println("idle");
        break;
    case Mode.MOVE:
        println("moving");
        break;
    case ATTACK:
        println("attacking");
        break;
    case DEAD:
        println("dead");
        break;
}
```

- `case` labels must be constant integer expressions or members of the switch
  enum.
- Enum case labels can be contextually bare (`case IDLE:`) or qualified
  (`case Mode.IDLE:`).
- Duplicate case values and duplicate `default` clauses are errors.
- Each case body is its own scope.
- Execution falls through to the next case unless a `break` exits the switch.
- `break` exits the nearest loop or switch; `continue` targets the nearest loop.
- A `defer` in a case runs when that case scope exits, including before
  fallthrough, `break`, or `return`.
- A switch over an enum must cover every distinct enum value unless it has a
  `default` clause; missing cases are a compile error.

### Generics

Generic structs and generic functions are monomorphized at compile time:

```grim
struct Box<T> {
    T value;
};

fn set<T>(Box<T>* box, T value): void {
    box.value = value;
}

fn get<T>(Box<T>* box): T {
    return box.value;
}

Box<i32> count;
count.set(42);
println(count.get());

Box<string> name;
name.set("Ada");
println(name.get());
```

`T` is introduced by `struct Box<T>` or `fn set<T>(...)` and used as a type in
the declaration. At each use, the compiler generates a concrete C struct and
function (for example `Box<i32>` and `Box<string>`). There is no runtime type
descriptor and no `void*` erasure.

Method calls infer type arguments from the receiver:

```grim
count.set(42);   // T = i32
name.set("Ada"); // T = string
```

[`bindings/list.grm`](bindings/list.grm) uses the same mechanism:

```grim
import list

List<i32> numbers;
numbers.add(10);
numbers.add(20);
println(numbers.count);
println(numbers.get(1));

List<string> names;
names.add("Ada");
names.add("Alan");
println(names.items[0]);
names.delete();
```

`List<T>` is ordinary library code using `alloc`/`realloc`/`free`; users can
implement their own generic `Vec<T>` with the same language features.

Current generics limits: no traits/constraints, no explicit type arguments at
call sites (inference only), and no generic method blocks. Generic functions
whose type parameters cannot be inferred from arguments or the receiver are
not callable yet.

### Numeric literals

Integers support decimal, `0x` hex, `0b` binary, and `0o` octal forms, with
optional `_` separators. Decimal floating-point literals use C syntax:

```grim
0.5
5.
.5
1e3
1.5e-3
1E+3
5.e2
1.0f       // f32
1e-11f     // f32
1.0l       // accepted as f64
```

The `f`/`F` suffix selects `f32`; without a suffix a floating literal is `f64`.
The `l`/`L` suffix is accepted as an alias for `f64`.

Declare pointers with the type (`Person* p`), but always access members with a
dot. There is no `->`:

```grim
struct Person { i32 age; };

Person* p = alloc(sizeof(Person));
p.age = 123;
free(p);
```

### Functions

Return types come after the parameter list and default to `void`. Functions can
be overloaded; the compiler resolves the overload and mangles the C symbol.

```grim
fn SetAge(Dog* d, i32 new_age = 0): void {
    d.age = new_age;
}

d.SetAge(5);        // method syntax
SetAge(&d, 5);      // explicit call
```

Parameters can be read-only by putting `!` after the type:

```grim
fn add(i32! a, i32! b): i32 {
    return a + b;  // a and b cannot be assigned
}
```

This is a read-only parameter, not a compile-time constant argument; it may
receive runtime values.

A function whose **first parameter is a pointer to a struct** can be called as
`value.method(args)` or `ptr.method(args)`. A value receiver is automatically
address-taken. Defaults are substituted at the call site.

### Function pointers and callbacks

Function pointer types use the `fn(...): ...` form:

```grim
fn inc(i32 x): i32 { return x + 1; }

fn(i32): i32 callback = inc;
callback = &inc;
println(callback(4));  // 5
```

A function name can be used as a value when the expected function-pointer type
selects an overload. Function pointers may be parameters, returns, globals,
local variables, array elements, and struct fields. Calling a function pointer
uses the same `callback(args)` syntax as a normal function. They compare with
`==`/`!=` and may be checked or initialized with `null`.

Callbacks work across C functions:

```grim
extern fn atexit(fn(): void callback): i32;

fn goodbye(): void {
    println("goodbye");
}

atexit(goodbye);
```

C callback types are emitted as typedefs, with no `va_list` or C-variadic
function types yet. C headers that distinguish `const` pointer parameters may
require a binding wrapper because GrimLang does not yet have const pointer
types.

### C interop

C functions can be declared with `extern fn`. Externs have no body and are not
name-mangled; the declaration name is the exact C symbol:

```grim
extern fn ComputeCRC32(cstr data, i32 size): u32;

fn main() {
    cstr message = c"hello from C";
    println(ComputeCRC32(message, 12));
}
```

`cstr` is a UTF-8 C string pointer, and `c"..."` is a static C string literal.
It is distinct from the managed `string` type. Conversion is explicit:
`string_to_cstr(s)` or `s.to_cstr()` returns a newly allocated UTF-8 C string.
The caller owns that buffer and must release it with `free(...)`.

Externs support normal parameter/return types, can be called with method syntax
when their first parameter is a struct pointer, and are resolved by the C
linker. They cannot have default arguments. Struct arguments are passed by value
using GrimLang's normal C-compatible layout, so a binding can mirror a C struct
field-for-field.

Extra compiler and linker flags are passed through with `--cflag` and
`--ldflag`, or queried from `pkg-config`:

```console
./grimc game.grm --ldflag -lm --exe game
./grimc game.grm --pkg-config raylib --exe game
```

The repository includes a raylib 6.2 binding in
[`bindings/raylib.grm`](bindings/raylib.grm) and runnable
[`examples/raylib_window.grm`](examples/raylib_window.grm) and
[`examples/raylib_image.grm`](examples/raylib_image.grm) demos:

```console
./grimc --run examples/raylib_window.grm --pkg-config raylib
./grimc --run examples/raylib_image.grm --pkg-config raylib
```

To make a bare `import raylib` use this binding:

```console
make install-raylib
# or, without sudo:
GRIM_INCLUDE_PATH="$PWD/bindings" ./grimc game.grm --pkg-config raylib
```

The binding covers all raylib structs (including `Image`, `Font`, `Wave`,
`Sound`, `Music`, `AudioStream`, VR/automation types, and file lists), all
non-variadic API functions with representable callback signatures, the complete
enum set, and the color palette. The remaining functions are omitted because
GrimLang has no C variadics or `va_list`: `TraceLog`, `TextFormat`, and
`SetTraceLogCallback`.

raylib aliases are canonicalized: `Texture` and `TextureCubemap` are
`Texture2D`, `RenderTexture` is `RenderTexture2D`, `Camera` is `Camera3D`, and
`ModelAnimPose` is `Transform*`. Deprecated constant aliases are provided.

### Structs

Structs are distinct types automatically — no `typedef` needed. Declaring one
zero-initializes it, before any initializer list is applied:

```grim
struct Dog { string name; i32 age; };

Dog d;                      // every byte is zeroed
Dog e = { "Rex", 3 };       // zeroed, then inspected fields are assigned
Dog f = { .age = 5 };       // designated initializers are supported
```

Field order, arrays in fields, nested structs, and self-referential pointer
fields all work. Struct fields have no default values (C-like), and value cycles
are rejected.

Initializer lists can also be used wherever the target type is known — function
arguments, return values, assignments, and default arguments:

```grim
struct Vec3 { f32 x; f32 y; f32 z; };

fn Project(Vec3 v): Vec3 {
    return { v.x + 1.0, v.y + 1.0, v.z };
}

fn make(Vec3 v = { 0.0, 0.0, 1.0 }): Vec3 { return v; }

Vec3 p = Project({ 0.0, 0.0, 5.0 });
p = { 1.0, 2.0, 3.0 };
```

The parameter, return type, assignment target, or default parameter supplies the
target type. If overload resolution cannot pick a unique struct type, the call
is ambiguous.

### Const values

Use `T! name` for const values:

```grim
i32! MAX = 100;
i32 buffer[MAX];

i32! HELLO = 10 * 5 + 2;    // constant folding is supported
```

Consts must be initialized. Assignment through a const name is rejected; as in
C, a raw pointer can still alias and modify the storage (there is no borrow
checker).

### Strings

`string` is a UTF-32 string whose size and capacity are managed by the runtime.
Strings zero-initialize to an empty string. Use `.length()` for the number of
code points; the old `.len` / `.cap` fields are internal and no longer
accessible.

```grim
string s;
s.set("héllo");        // copy a string value
s.append(" 🌍");
println(s);            // prints héllo 🌍
println(s.length());   // 8 code points
println(s[1]);         // é
s.clear();
```

String methods:

| Member | Meaning |
|---|---|
| `.length()` | number of code points (`u64`) |
| `.set(other)` | copy `other` into this string |
| `.append(other)` | append `other` |
| `.clear()` | set length to zero |
| `.clone()` | return a deep copy |
| `.substring(start, length)` | copy a code-point range |
| `.to_cstr()` | allocate a UTF-8 `cstr`; caller must `free(...)` |
| `.equals(other)` | compare code points (`bool`) |
| `.data` | `char*` buffer view (internal; the field is read-only) |

`a + b` concatenates strings, and `a += b` appends in place. String assignment
(`a = b`) is a shallow struct copy, like C, so use `.clone()` when you need an
independent copy.

String buffers are owned by the generated runtime. You do not need to free them:
remaining buffers are released automatically when the program exits (including
a normal return from `main`). This is exit-time cleanup, not per-scope
reclamation or a tracing GC, so a long-running loop that keeps creating strings
still grows memory. Because assignment is shallow, growing a string also keeps
its previous buffer alive until exit so that any copies remain valid.

The low-level `.data` pointer is exposed for reading, but its buffer is owned by
the runtime; passing it to `free(...)` or `realloc(...)` is rejected.

String literals allocate a fresh string each time they are evaluated.
Comparison with `==` is rejected; use `.equals(...)`.

### Memory

```grim
void* alloc(u64 bytes);           // zeroed allocation (calloc-like)
void* malloc(u64 bytes);          // uninitialized allocation
void* realloc(void* p, u64 bytes);
void free(void* p);
void memcpy(void* dst, void* src, u64 n);
```

`alloc` zeroes memory, matching the language's zero-init philosophy. `free` is
the only cleanup for raw allocations; string buffers are managed by the runtime.
There is no built-in `del` and no built-in `.delete()` method. By convention,
structs can define their own cleanup method:

```grim
fn delete(Array* a): void {
    free(a.data);
    a.data = null;
    a.count = 0;
    a.capacity = 0;
}

arr.delete();
```

This is a normal user-defined method, not a compiler feature.

### Defer

`defer` registers a statement to run when the enclosing block exits. Deferred
statements run in LIFO order on normal block exit, `return`, `break`, and
`continue`. A function body is a block, so a top-level `defer` acts as
function-exit cleanup:

```grim
fn read_file(string path): string {
    File f = open(path);
    defer f.close();           // runs before the function returns

    string content = f.read();
    return content;
}
```

Return expressions are evaluated before deferred cleanup. A deferred statement
cannot return, break, or continue out of the deferred block; nested `defer` and
direct variable declarations are rejected. Put declarations in a block if the
cleanup needs local variables.

### Error handling

[`bindings/error.grm`](bindings/error.grm) defines a standard set of error
codes and a generic `Result<T>`:

```grim
import error

Result<i32> good = result_ok(42);
Result<i32> bad = result_err(0, Error.IO);

if (good.is_ok()) {
    println(good.value);
}
println(good.ok, " ", good.error, " ", error_name(bad.error));
```

`Error` has the codes `NONE`, `IO`, `NOT_FOUND`, `INVALID_DATA`,
`OUT_OF_MEMORY`, `INVALID_ARGUMENT`, and `UNSUPPORTED`. `Result<T>` carries
`ok`, `value`, and `error`; use `result_ok(value)` and
`result_err(fallback, error)` to construct one. `is_ok()` and `is_err()` are
method-style helpers. There are no exceptions and no implicit error propagation
operator.

The file and OBJ types use the same convention: check `.ok`/`.error` and use
`error_name(...)` for diagnostics.

### String utilities

[`bindings/strings.grm`](bindings/strings.grm) adds common string operations:

```grim
import list
import strings

string input = "a,b,,c,";
List<string> parts = input.split(",");

println(parts.count);        // 5
println(parts.items[0]);     // a
println(parts.join(" / "));  // a / b /  / c /

parts.delete();
```

`split` returns a generic `List<string>`:

```grim
struct List<T> {
    T* items;
    u64 count;
    u64 capacity;
};
```

`List<T>` is the standard generic container; see [`bindings/list.grm`](bindings/list.grm).
Its `@T* items` field makes `list[i]` a direct alias for `list.items[i]`.
`List<string>.delete()` frees the items array; the individual strings are
runtime-managed and are released at program exit. Importing `strings` also
makes its `list` dependency visible, so `import strings` alone is enough to use
`List<string>`.

Available operations:

| Operation | Meaning |
|---|---|
| `.split(sep)` | split on a non-empty delimiter; preserves empty pieces |
| `.join(sep)` | join a `List<string>` |
| `.find(needle, start = 0)` | index or `-1` |
| `.contains(needle)` | boolean search |
| `.starts_with(prefix)` / `.ends_with(suffix)` | prefix/suffix test |
| `.trim()` / `.trim_left()` / `.trim_right()` | trim ASCII whitespace |
| `.replace(old, new)` | replace all occurrences |
| `.to_upper()` / `.to_lower()` | ASCII-only case conversion |

Methods require an lvalue receiver, so assign literals to variables first:

```grim
// this is rejected:
// List<string> p = "a,b".split(",");

string input = "a,b";
List<string> p = input.split(",");
```

A runnable example is in [`examples/string_utils.grm`](examples/string_utils.grm):

```console
make strutils
```

### Sorting

[`bindings/sort.grm`](bindings/sort.grm) provides in-place sorting for
`List<T>`:

```grim
import list
import sort

List<i32> values;
values.add(3);
values.add(1);
values.add(2);

sort(&values);       // ascending, heap sort
sort_desc(&values);  // descending
```

Available algorithms:

- `bubble_sort`, `insertion_sort`, `selection_sort`
- `merge_sort` (stable, one temporary allocation)
- `quick_sort`
- `heap_sort`
- `sort` (default: heap sort)
- `reverse`
- `sort_desc` (sort then reverse)

The generic algorithms use `<`, `>`, and `<=` on `T`, so they work with
ordered scalar types such as integers, floats, `bool`, `char`, and pointers.
Strings are not ordered by these operators; use the dedicated helpers:

```grim
List<string> words;
words.add("pear");
words.add("apple");
words.add("banana");

sort_strings(&words);       // lexicographic, ascending
sort_strings_desc(&words);  // lexicographic, descending
```

The sorting helpers do not yet expose a comparator callback parameter;
`sort_strings` uses code-point lexicographic order. Function pointers are
available for other callback-based APIs.

A runnable demo is in [`examples/sort_demo.grm`](examples/sort_demo.grm):

```console
make sort
```

### HashMap

[`bindings/hashmap.grm`](bindings/hashmap.grm) provides a generic
`HashMap<K, V>` using open addressing. Because the language has no traits yet,
hash and equality functions are passed explicitly as function-pointer callbacks:

```grim
import hashmap

HashMap<string, i32> map;
map.init(hash_string, equal_string);

map.put("one", 1);
map.put("two", 2);

println(map.count);          // 2
println(map.get("one", 0));  // 1
println(map.has("two"));     // true
println(map.remove("two"));  // true
map.delete();
```

Methods:

| Method | Meaning |
|---|---|
| `init(hash, equal, capacity = 16)` | initialize the map and callbacks |
| `put(key, value)` | insert or replace a value |
| `get(key, fallback)` | return the value or `fallback` if missing |
| `has(key)` | test membership |
| `remove(key)` | remove a key and return whether it existed |
| `clear()` | remove all entries while keeping capacity |
| `reserve(capacity)` | grow to at least the requested capacity |
| `delete()` | free the entry array |

Provided helpers include `hash_string`/`equal_string`,
`hash_i32`/`equal_i32`, `hash_i64`/`equal_i64`, `hash_u32`/`equal_u32`,
`hash_u64`/`equal_u64`, and `hash_pointer`/`equal_pointer`. Other key types
(custom structs, enums, etc.) can supply their own callbacks.

Keys and values are copied by value; the map does not own strings or pointed-to
data. The hash and equality callbacks must agree: equal keys must have equal
hashes, and keys must not be mutated after insertion. `get` returns a caller
provided fallback rather than a `Result`.

Install with:

```console
make install-hashmap
```

### Math

[`bindings/math.grm`](bindings/math.grm) exposes C-style `f32` math functions
from `<math.h>`, plus a small set of scalar helpers:

```grim
import math

f32 x = sqrtf(9.0);        // 3
f32 c = clampf(5.0, 0.0, 4.0);  // 4
f32 t = lerpf(2.0, 4.0, 0.25);  // 2.5
bool close = nearly_equal(1.0, 1.0000005);
```

It includes the `f32` C math functions (trigonometry, `sqrtf`/`powf`/`expf`/
`logf`, rounding, `fmodf`, `fminf`/`fmaxf`, `hypotf`) and their common `f64`
counterparts, the constants `PI`, `TAU`, `HALF_PI`, `DEG2RAD`, `RAD2DEG`,
`MATH_EPSILON`, and helpers such as `sqrf`, `invsqrtf`, `clampf`, `lerpf`,
`signf`, `smoothstepf`, `deg_to_rad`, `rad_to_deg`, and `nearly_equal`.

`abs` is overloaded for `i32`, `i64`, `f32`, and `f64`:

```grim
println(abs(-5));     // 5
println(abs(-2.5f));  // 2.5
```

`grimc` links libm automatically. To install the binding:

```console
make install-math
```

### Perlin noise

[`bindings/perlin.grm`](bindings/perlin.grm) provides deterministic 2D/3D
Perlin noise and fractal Brownian motion:

```grim
import perlin

f32 n2 = perlin2(0.5, 0.5);
f32 n3 = perlin3(0.1, 0.2, 0.3);

// Five octaves; lacunarity defaults to 2.0 and gain to 0.5.
f32 f2 = fbm2(4.0, 2.0, 5);
f32 f3 = fbm3(4.0, 2.0, 0.5, 5);
```

The noise functions return values in approximately `[-1, 1]`; `fbm2`/`fbm3`
normalize by the sum of octave amplitudes. The permutation table is fixed, so
results are deterministic and there is no runtime seeding yet.

A runnable demo is in [`examples/perlin_noise.grm`](examples/perlin_noise.grm):

```console
make perlin
```

### Files

[`bindings/file.grm`](bindings/file.grm) provides a small Python-like file API:

```grim
import file

File f = open("geeks.txt");      // mode defaults to "r"
if (!f.ok) {
    println("could not open file: ", error_name(f.error));
    return;
}

string content = f.read();       // read from the current position to EOF
print(content);
f.close();
```

`open(path, mode = "r")` accepts the normal C `fopen` modes (`"r"`, `"w"`,
`"a"`, `"rb"`, `"wb"`, etc.). Paths and contents are GrimLang `string`s and
are converted to/from UTF-8 internally.

| Member | Meaning |
|---|---|
| `.ok` | `true` if the file is open |
| `.error` | `Error.NONE` on success, otherwise the file error |
| `.read()` | read from the current position to EOF as a string |
| `.write(text)` | write UTF-8 text; returns `bool` |
| `.close()` | close the file and clear `.ok` |

The file is closed explicitly, like Python's `file.close()`; there is no
`with` statement. `read()` after close returns an empty string rather than
crashing.

To use a bare `import file`, install the standard-library file:

```console
make install-file
# or, without sudo:
GRIM_INCLUDE_PATH="$PWD/bindings" ./grimc game.grm
```

For `import list` / `import strings`, install both:

```console
make install-list install-strings
```

A runnable demo is in [`examples/file_io.grm`](examples/file_io.grm):

```console
make file-io
```

### Wavefront OBJ

[`bindings/obj.grm`](bindings/obj.grm) parses the common `v` and `f` records
from a Wavefront OBJ file:

```grim
import obj

Obj model = load_obj("model.obj");
if (model.vertex_count == 0) {
    println("could not load model.obj");
    return;
}

println(model.vertex_count, " vertices");
println(model.triangle_count, " triangles");

f32 x = model.positions[0];
f32 y = model.positions[1];
f32 z = model.positions[2];

i32 a = model.indices[0];
i32 b = model.indices[1];
i32 c = model.indices[2];

model.delete();
```

The loader:

- reads `v x y z` positions
- reads `vt u v` texture coordinates
- reads `f` faces and triangulates polygons with a fan
- keeps separate vertex and texture-coordinate indices from `f v/vt/vn`
- handles positive and negative OBJ indices
- records `mtllib` and `usemtl` material groups per triangle
- ignores `vn`, groups, and comments

The data layout is:

| Field | Meaning |
|---|---|
| `.positions` | `f32*`, three floats per vertex |
| `.vertex_count` | number of vertices |
| `.texcoords` | `f32*`, two floats per texture coordinate |
| `.texcoord_count` | number of texture coordinates |
| `.indices` | `i32*`, three vertex indices per triangle |
| `.uv_indices` | `i32*`, three texture-coordinate indices per triangle |
| `.index_count` | number of indices = `triangle_count * 3` |
| `.triangle_count` | number of triangles |
| `.material_names` | `string*`, first-seen `usemtl` names |
| `.material_count` | number of material names |
| `.triangle_materials` | `i32*`, material index per triangle |
| `.mtllib` | MTL filename from the OBJ, or inferred from its basename |
| `.base_dir` | directory containing the OBJ |
| `.error` | `Error.NONE` on success, or the load error |

A runnable demo is in [`examples/obj_load.grm`](examples/obj_load.grm):

```console
make obj
```

To use a bare `import obj`, install the error, file, and OBJ libraries:

```console
make install-error install-file install-obj
# or use: GRIM_INCLUDE_PATH="$PWD/bindings"
```

### Statements and expressions

C-like: `if`/`else`, `while`, `for`, `break`, `continue`, `return`, blocks,
local declarations, and initializer lists.

Several variables of the same type can be declared in one statement:

```grim
f32 t_side, x_side, z_side;
i32 a = 10, b = a + 5, c;
i32 xs[2] = { 1, 2 }, ys[3] = { 3, 4, 5 };
for (i32 i = 0, j = 3; i < 2; i++) { /* ... */ }
```

All names share the written type, including pointer and `!` const qualifiers:
`i32* p, q;` declares two pointers. Use separate declarations when different
types are required.

Operators: `+ - * / %`, comparisons, `&& || !`, bitwise `& | ^ ~` and shifts,
assignment and compound assignment, `++`/`--`, ternary `?:`, `&` address-of,
`*` dereference, `.` field/method access, `[]` indexing, `sizeof`, and C-style
casts such as `(i32)x` or `(u8*)ptr`.

Fixed-size arrays are supported with C syntax:

```grim
i32 values[4] = { 1, 2, 3, 4 };
println(values[2]);
i32* p = values;                  // array-to-pointer decay
```

Array declaration sizes must be integer constant expressions. For a
dynamically sized buffer, allocate memory and use a pointer:

```grim
Ball* balls = alloc(sizeof(Ball) * ball_count);
balls[0].position = { 0.0, 0.0, 5.0 };
```

This is a raw pointer buffer, not a language-level array. The compiler does not
store the element count and does not bounds-check `balls[i]`; keep `ball_count`
yourself. `sizeof(Ball)` is allowed here because it is an ordinary expression —
the restriction only applies to the size in a fixed array declaration such as
`Ball balls[ball_count]` or `Ball balls[sizeof(Ball)]`.

`sizeof(type)` and `sizeof(expression)` produce a `u64`. Struct `sizeof` is
emitted as C `sizeof`, so it is correct for your ABI.

### Built-in output

`print` and `println` accept one or more values of any integer or float type,
`bool`, `char`, `string`, or pointer type. Values are printed in order with no
separator:

```grim
println("hello ", 123, " world");  // hello 123 world
println("value:", 42);             // value:42
println(true);                     // true
println(3.5);                      // %g formatting for floats
println();                         // just a newline
print();                           // prints nothing
```

## How it works

```
.grm files
   │  lexer.py       tokens
   │  parser.py      AST (two-phase struct-name prescan for unity builds)
   │  sema.py        types, scopes, const folding, generics, overload resolution, mangling
   │  codegen.py     one self-contained C11 file
   ▼
program.c
```

Generated C layout:

1. embedded runtime (memory, UTF-8/UTF-32 strings, printing);
2. forward struct typedefs, then definitions in dependency order;
3. global storage declarations;
4. prototypes for every function (forward references are free);
5. `grim_globals_init()`, which applies runtime global initializers;
6. function definitions;
7. a `main()` wrapper that initializes globals, calls the GrimLang `main`
   (renamed `grim_user_main`), and releases remaining string buffers.

Overloads are mangled as `grim_fn_name__<type-codes>`, e.g.
`grim_fn_SetAge__PSDog_i32`. Method calls lower to ordinary C calls with the
receiver as the first argument. Default arguments are filled in at each call
site.

All identifiers beginning with `grim_` are reserved for generated/runtime code.
Identifiers that collide with C keywords are emitted with a `grim_kw_` prefix.

## Diagnostics

The compiler reports source locations and a caret line:

```console
$ ./grimc bad.grm
error: cannot initialize i32 with string
  --> bad.grm:2:13
       |
   2 |     i32 x = "hello";
       |             ^
```

## License

GrimLang is released under the **MIT License**. You may use, modify,
distribute, and commercially use the language and projects made with it; see
[`LICENSE`](LICENSE) for the full terms. The copyright and permission notice
must be preserved in copies or substantial portions of the compiler source.

## Versioning

GrimLang uses **Semantic Versioning 2.0.0** (`MAJOR.MINOR.PATCH`). The current
preview is `0.1.0`; the major version stays at 0 while the language is in
initial development. Version `0.y.z` releases may contain breaking changes.
After `1.0.0`, breaking changes require a major bump, compatible features a
minor bump, and fixes a patch bump. See [`VERSIONING.md`](VERSIONING.md).

```console
./grimc --version
grimc 0.1.0
```

## Current limitations

These are deliberate boundaries of the current implementation, not hidden bugs:

- no `do-while`, unions, or general variadics (`print`/`println` are
  special-cased built-ins);
- imports are source inclusion only: no modules/namespaces, package search
  paths, or conditional imports;
- C interop is minimal: no C variadics/`va_list`, const-qualified callback
  types, or unions; `string`/`cstr` conversions are explicit (`to_cstr` /
  `string_to_cstr`);
- generics are minimal: generic structs and functions are monomorphized, but
  there are no traits/constraints or generic method blocks yet;
- fixed array declaration sizes must be integer constant expressions;
  `sizeof(SomeStruct)` is not allowed as the declared size because layout is
  decided by the C compiler. Manually allocated pointer buffers such as
  `Ball* balls = alloc(sizeof(Ball) * n)` are unaffected;
- raw allocations still require `free(...)`; `defer` helps scope cleanup, but
  string buffers are reclaimed at program exit, not per scope (there is no
  tracing GC);
- strings are shallow-copied on plain assignment, like the C struct they are;
- constness is checked by the front end only; raw pointers can alias const
  storage;
- one namespace per C translation unit: duplicate struct/global/function
  signatures are errors.

## Repository layout

```
grimc                 launcher
grim/                 transpiler package
  lexer.py parser.py ast.py types.py sema.py codegen.py runtime.py cli.py
bindings/             standard-library style bindings (raylib, error, file, hashmap, list, math, obj, perlin, sort, strings)
examples/             runnable .grm programs
tests/run_tests.py    end-to-end tests: transpile, compile, run, compare output
tests/raylib_smoke.py optional raylib binding smoke test
grim-design           language design document
```

## Tests

```console
$ python3 tests/run_tests.py
ok   hello
...
112/112 tests passed
```

The suite transpiles each program, compiles it with `cc -std=c11`, runs it, and
checks stdout/exit status. It also checks compiler diagnostics.

If raylib is installed, this optional smoke test link-checks the binding without
opening a window:

```console
$ python3 tests/raylib_smoke.py
ok   raylib-smoke
```
