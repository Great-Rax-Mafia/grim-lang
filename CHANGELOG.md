# Changelog

All notable public changes are recorded here. GrimLang uses semantic versioning;
see [`VERSIONING.md`](VERSIONING.md).

## [0.1.0] - 2026-12-31

Initial public preview.

### Language

- C-like syntax transpiling to a single C11 translation unit
- Primitive types, pointers, arrays, structs, enums, and strings
- Methods via receiver syntax, function overloading, default arguments, and
  expression-level initializer lists
- Compile-time generics for structs and functions
- Function pointers and C callbacks
- `defer` cleanup
- `switch` with enum exhaustiveness checking
- `@` indexed fields for struct subscripting
- Const values, const parameters, ternary expressions, and comma-separated
  declarations
- Imports with direct-path transitive visibility
- C interop with extern declarations and C-compatible struct layouts

### Standard bindings

- `list`, `strings`, `file`, `obj`, `error`, `hashmap`, `math`, `perlin`,
  `sort`, and a raylib 6.2 binding

### Tooling

- Embedded C runtime
- End-to-end test suite
- One-command installer (`install.sh`) for bindings and the `grimc` launcher
- Optional raylib smoke test
- VS Code syntax highlighting

### Known boundaries

- No stable API guarantee while on major version 0
- No traits/constraints, modules/namespaces, C variadics, or full C++-style
  operator overloading
- Manual cleanup for raw allocations and no garbage collector

See [`README.md`](README.md) and [`grim-design`](grim-design) for the current
language documentation.
