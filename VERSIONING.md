# Versioning

GrimLang follows [Semantic Versioning 2.0.0](https://semver.org/):
`MAJOR.MINOR.PATCH`.

## Current preview

The current release is **0.1.0**. The major version is **0** because GrimLang is
still in initial development.

While the major version is 0:

- the language, standard library, and public bindings may change incompatibly
  between releases;
- a minor (Y) release may introduce new features or change existing behavior;
- a patch (Z) release is intended for fixes, but compatibility is not guaranteed
  until a 1.0.0 release;
- code written against a 0.x release should not be assumed to compile or behave
  the same on a later 0.x release.

The first stable release will be **1.0.0**.

## After 1.0.0

- **MAJOR** — incompatible language or public API changes
- **MINOR** — backwards-compatible additions
- **PATCH** — backwards-compatible bug fixes

## Mechanics

- The version lives in [`VERSION`](VERSION).
- `grim.__version__` and `grimc --version` report the same value.
- Releases are tagged in git as `vX.Y.Z`, for example `v0.1.0`.
- Release notes are recorded in [`CHANGELOG.md`](CHANGELOG.md).
