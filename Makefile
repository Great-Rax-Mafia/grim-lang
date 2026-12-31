PYTHON ?= python3
CC ?= cc

.PHONY: test install uninstall hello strings strutils memory file-io obj perlin sort raylib raylib-test raylib-image raylib-build install-raylib install-file install-list install-strings install-obj install-perlin install-sort install-error install-math install-hashmap clean

test:
	$(PYTHON) tests/run_tests.py

install:
	./install.sh

uninstall:
	./install.sh --uninstall

hello:
	./grimc --run examples/hello.grm

strings:
	./grimc --run examples/strings.grm

strutils:
	./grimc --run examples/string_utils.grm

memory:
	./grimc --run examples/memory.grm

file-io:
	./grimc --run examples/file_io.grm

obj:
	./grimc --run examples/obj_load.grm

perlin:
	./grimc --run examples/perlin_noise.grm

sort:
	./grimc --run examples/sort_demo.grm

raylib:
	./grimc --run examples/raylib_window.grm --pkg-config raylib

raylib-test:
	$(PYTHON) tests/raylib_smoke.py

raylib-image:
	./grimc --run examples/raylib_image.grm --pkg-config raylib

install-raylib:
	sudo install -Dm644 bindings/raylib.grm /usr/include/grim/raylib.grm

install-error:
	sudo install -Dm644 bindings/error.grm /usr/include/grim/error.grm

install-math:
	sudo install -Dm644 bindings/math.grm /usr/include/grim/math.grm

install-hashmap:
	sudo install -Dm644 bindings/hashmap.grm /usr/include/grim/hashmap.grm

install-file:
	sudo install -Dm644 bindings/file.grm /usr/include/grim/file.grm

install-list:
	sudo install -Dm644 bindings/list.grm /usr/include/grim/list.grm

install-strings:
	sudo install -Dm644 bindings/strings.grm /usr/include/grim/strings.grm

install-obj:
	sudo install -Dm644 bindings/obj.grm /usr/include/grim/obj.grm

install-perlin:
	sudo install -Dm644 bindings/perlin.grm /usr/include/grim/perlin.grm

install-sort:
	sudo install -Dm644 bindings/sort.grm /usr/include/grim/sort.grm

raylib-build:
	mkdir -p build
	./grimc examples/raylib_window.grm --exe build/raylib_window --pkg-config raylib

clean:
	rm -f examples/*.c
	rm -rf build __pycache__ grim/__pycache__ tests/__pycache__
