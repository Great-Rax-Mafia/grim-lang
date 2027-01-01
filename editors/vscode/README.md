# GrimLang for VS Code

Syntax highlighting and language support for [GrimLang](../../README.md) (`.grm`)
files.

## Features

- syntax highlighting for types, keywords (including `enum`, `switch`, `case`,
  `default`, and `defer`), generic type parameters, `@` indexed-field markers,
  function-pointer types, imports, `extern`, `nullptr`, `cstr`/`c"..."`
  literals, functions, methods,
  fields, strings, chars, numbers, comments, and operators;
- `//` and `/* ... */` comments;
- bracket matching, auto-closing pairs, and indentation for `{ }`;
- `.grm` files are recognized as GrimLang.

## Try it

Open this directory (`editors/vscode`) in VS Code and press <kbd>F5</kbd>. In the
Extension Development Host window, open any `.grm` file.

## Install locally

Symlink the directory into your VS Code extensions folder:

```console
ln -s "$(pwd)" ~/.vscode/extensions/grimlang-0.1.0
```

Then reload VS Code. Alternatively, package and install it:

```console
npx @vscode/vsce package
code --install-extension grimlang-0.1.0.vsix
```
