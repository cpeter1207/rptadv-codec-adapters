.DEFAULT_GOAL := all
CARGO ?= cargo
CC ?= cc
PYTHON ?= python3
PREFIX ?= /usr
MULTIARCH := $(shell dpkg-architecture -qDEB_HOST_MULTIARCH)
LIBDIR ?= $(PREFIX)/lib/$(MULTIARCH)
DESTDIR ?=
CLIENT_SDK := $(PREFIX)/share/rpt-advanced/sdk/codec-client
VERSION := 0.1.0-alpha3
PACKAGE := rptadv-codec-adapters
BACKENDS := g711 pcm gsm opus speex spandsp bcg729 ilbc dialogic ffmpeg
LIBRARIES := $(addprefix librptadv_codec_,$(BACKENDS))
SONAMES := $(addsuffix .so.1,$(LIBRARIES))
LIBVERSION := 1.0.0
# The complete gate excludes nothing; focused targets select source parts only.
COVERAGE_EXCLUDE ?= a^
RUST_SOURCES := $(shell find rust -type f \( -name '*.rs' -o -name '*.c' -o -name 'Cargo.toml' \))
TEST_C_SOURCES := $(wildcard tests/*.c rust/client/tests/*.c)
EXTERNAL_SOURCES := $(shell find packaging/external -type f ! -name '*.pyc')
export RPTADV_CODEC_INCLUDE ?= $(CURDIR)/include
export RPTADV_CODEC_BACKEND_LIBDIR ?= $(CURDIR)/build/backends/lib
export RPTADV_CODEC_ILBC_INCLUDE ?= $(RPTADV_CODEC_BACKEND_LIBDIR)/../include
export RPTADV_CODEC_SPANDSP_LIBDIR := $(CURDIR)/build/spandsp/lib
export LD_LIBRARY_PATH := $(RPTADV_CODEC_SPANDSP_LIBDIR):$(RPTADV_CODEC_BACKEND_LIBDIR)$(if $(LD_LIBRARY_PATH),:$(LD_LIBRARY_PATH))

.PHONY: all external backend-check sources-check test abi-check lint static-analysis docs quality install install-check coverage coverage-foundations coverage-codecs coverage-owned-c package-check package-artifact-check debian-package-check release-packages dist platform-verify clean

all: $(addprefix build/,$(SONAMES))

build:
	mkdir -p $@

build/librptadv_codec_%.so.1: Cargo.toml Cargo.lock $(RUST_SOURCES) rust/ffmpeg/src/glue.c | backend-check
	$(CARGO) rustc -p rptadv-codec-$* --release --locked -- -C link-arg=-Wl,-soname,librptadv_codec_$*.so.1
	mkdir -p build
	cp target/release/librptadv_codec_$*.so build/librptadv_codec_$*.so.$(LIBVERSION)
	ln -sfn librptadv_codec_$*.so.$(LIBVERSION) $@
	ln -sfn librptadv_codec_$*.so.1 build/librptadv_codec_$*.so
	readelf -d $@ | grep -F 'librptadv_codec_$*.so.1'
	! readelf -d $@ | grep -E 'libasterisk|libportaudio|libasound|res_usbradio'

backend-check: build/spandsp/.built
	test -f "$(RPTADV_CODEC_BACKEND_LIBDIR)/librptadv_bcg729_gpl2.so.0"
	test -f "$(RPTADV_CODEC_BACKEND_LIBDIR)/librptadv_ilbc2.so.2"
	test -f "$(RPTADV_CODEC_BACKEND_LIBDIR)/librptadv_dialogic.so.1"
	test -f "$(RPTADV_CODEC_SPANDSP_LIBDIR)/librptadv_spandsp_decode.so.1"

external: build/backends/.built build/spandsp/.built

build/backends/.built: dependencies/codecs.json $(EXTERNAL_SOURCES)
	$(PYTHON) packaging/external/build.py bcg729 --prefix build/backends
	$(PYTHON) packaging/external/build.py ilbc --prefix build/backends
	$(PYTHON) packaging/external/build.py dialogic --prefix build/backends
	touch $@

build/spandsp/.built: dependencies/codecs.json $(EXTERNAL_SOURCES)
	$(PYTHON) packaging/external/build.py spandsp --prefix build/spandsp
	touch $@

sources-check:
	$(PYTHON) -m unittest discover -s tests -p test_sources.py

test: all sources-check
	RPTADV_CODEC_DIR="$(CURDIR)/build" $(CARGO) test --workspace --locked
	RPTADV_CODEC_DIR="$(CURDIR)/build" RPTADV_CODEC_PCM_LIBRARY="$(CURDIR)/build/librptadv_codec_pcm.so.1" RPTADV_CODEC_G711_LIBRARY="$(CURDIR)/build/librptadv_codec_g711.so.1" $(PYTHON) -m unittest discover -s tests
	$(MAKE) abi-check

abi-check: all
	$(CC) -std=c11 -Wall -Wextra -Werror -Iinclude tests/abi_header_smoke.c -Lbuild -lrptadv_codec_g711 -Wl,-rpath,'$$ORIGIN' -o build/abi-header-smoke
	LD_LIBRARY_PATH="$(CURDIR)/build:$$LD_LIBRARY_PATH" ./build/abi-header-smoke

lint:
	$(CARGO) fmt --all -- --check
	ruff format --check tests packaging
	ruff check tests packaging
	clang-format --dry-run --Werror include/rptadv_codec.h $(TEST_C_SOURCES) rust/ffmpeg/src/glue.c rust/ilbc/src/provenance.c packaging/external/dialogic/dialogic.c packaging/external/spandsp/decoder.c

static-analysis:
	$(CARGO) clippy --workspace --all-targets --locked -- -D warnings
	cppcheck --enable=warning,style,performance,portability --error-exitcode=1 --force --std=c11 -Iinclude -I$(RPTADV_CODEC_ILBC_INCLUDE) $(TEST_C_SOURCES) rust/ffmpeg/src/glue.c rust/ilbc/src/provenance.c packaging/external/dialogic/dialogic.c packaging/external/spandsp/decoder.c

docs:
	mkdir -p build
	RUSTDOCFLAGS="-D warnings" $(CARGO) doc --workspace --no-deps --locked
	doxygen Doxyfile
	test ! -s build/doxygen-warnings.log

quality: lint static-analysis docs

install: all
	install -d $(DESTDIR)$(LIBDIR)/pkgconfig $(DESTDIR)$(PREFIX)/include/rptadv-codec
	set -eu; for library in $(LIBRARIES); do \
	  install -m 0755 build/$$library.so.$(LIBVERSION) $(DESTDIR)$(LIBDIR)/; \
	  ln -sfn $$library.so.$(LIBVERSION) $(DESTDIR)$(LIBDIR)/$$library.so.1; \
	  ln -sfn $$library.so.1 $(DESTDIR)$(LIBDIR)/$$library.so; \
	done
	cp -a "$(RPTADV_CODEC_BACKEND_LIBDIR)"/librptadv_bcg729_gpl2.so* "$(RPTADV_CODEC_BACKEND_LIBDIR)"/librptadv_ilbc2.so* "$(RPTADV_CODEC_BACKEND_LIBDIR)"/librptadv_dialogic.so* "$(RPTADV_CODEC_SPANDSP_LIBDIR)"/librptadv_spandsp_decode.so* $(DESTDIR)$(LIBDIR)/
	for backend in bcg729 ilbc dialogic; do \
	  install -d $(DESTDIR)$(PREFIX)/share/doc/rptadv-$$backend; \
	  install -m 0644 "$(RPTADV_CODEC_BACKEND_LIBDIR)/../share/doc/rptadv-$$backend/copyright.upstream" $(DESTDIR)$(PREFIX)/share/doc/rptadv-$$backend/; \
	done
	install -D -m 0644 "$(RPTADV_CODEC_SPANDSP_LIBDIR)/../share/doc/rptadv-spandsp/copyright.upstream" $(DESTDIR)$(PREFIX)/share/doc/rptadv-spandsp/copyright.upstream
	install -m 0644 include/rptadv_codec.h $(DESTDIR)$(PREFIX)/include/rptadv-codec/
	install -d "$(DESTDIR)$(CLIENT_SDK)/src"
	install -m 0644 rust/client/build.rs "$(DESTDIR)$(CLIENT_SDK)/"
	install -m 0644 rust/client/src/*.rs "$(DESTDIR)$(CLIENT_SDK)/src/"
	{ cat rust/client/Cargo.toml; printf '\n[workspace]\n'; awk '/^\[workspace[.]package\]/{ found=1 } found' Cargo.toml; } > "$(DESTDIR)$(CLIENT_SDK)/Cargo.toml"
	sed -e 's|@PREFIX@|$(PREFIX)|' -e 's|@LIBDIR@|$(LIBDIR)|' rptadv_codec.pc.in > $(DESTDIR)$(LIBDIR)/pkgconfig/rptadv_codec.pc

install-check: all
	set -eu; stage=$$(mktemp -d "$(CURDIR)/build/install.XXXXXX"); \
	trap 'rm -rf "$$stage"' EXIT; \
	$(MAKE) DESTDIR="$$stage" install; \
	for library in $(LIBRARIES); do test -f "$$stage$(LIBDIR)/$$library.so.1"; done; \
	test -f "$$stage$(PREFIX)/include/rptadv-codec/rptadv_codec.h"; \
	test -f "$$stage$(LIBDIR)/librptadv_spandsp_decode.so.1"; \
	test -z "$$(find "$$stage" -name '*.a')"; \
	cflags=$$(PKG_CONFIG_LIBDIR="$$stage$(LIBDIR)/pkgconfig" PKG_CONFIG_SYSROOT_DIR="$$stage" pkg-config --cflags rptadv_codec); \
	$(CC) -std=c11 -Wall -Wextra -Werror $$cflags tests/abi_header_smoke.c \
	  -L"$$stage$(LIBDIR)" -lrptadv_codec_g711 -o "$$stage/abi-header-smoke"; \
	LD_LIBRARY_PATH="$$stage$(LIBDIR):$$LD_LIBRARY_PATH" "$$stage/abi-header-smoke"

# Instrumented providers keep the versioned paths used by the installed client.
coverage:
	mkdir -p build/coverage/native
	+@set -e; export RUSTUP_TOOLCHAIN=nightly-2025-02-20; \
		export CC=clang CXX=clang++; unset LLVM_COV LLVM_PROFDATA; \
		export CARGO_LLVM_COV_TARGET_DIR="$(CURDIR)/target/codec-coverage"; \
		export CARGO_TARGET_DIR="$$CARGO_LLVM_COV_TARGET_DIR"; \
		eval "$$($(CARGO) llvm-cov show-env --branch --include-ffi --export-prefix)"; \
		$(CARGO) llvm-cov clean --workspace; \
		CFLAGS="$$CFLAGS_x86_64_unknown_linux_gnu" \
		$(PYTHON) packaging/external/build.py dialogic --prefix build/coverage/backends; \
		CFLAGS="$$CFLAGS_x86_64_unknown_linux_gnu" \
		$(PYTHON) packaging/external/build.py spandsp --prefix build/coverage/backends; \
		export RPTADV_CODEC_SPANDSP_LIBDIR="$(CURDIR)/build/coverage/backends/lib"; \
		export LD_LIBRARY_PATH="$(CURDIR)/build/coverage/backends/lib:$$LD_LIBRARY_PATH"; \
		export RPTADV_CODEC_NATIVE_TEST_DIR="$(CURDIR)/build/coverage/native"; \
		$(CARGO) build --locked --workspace --lib; \
		for library in $(LIBRARIES); do \
			ln -sfn "$$library.so" "$$CARGO_TARGET_DIR/debug/$$library.so.1"; \
		done; \
		RPTADV_CODEC_DIR="$$CARGO_TARGET_DIR/debug" $(CARGO) test --locked --workspace --all-targets; \
		RPTADV_CODEC_DIR="$$CARGO_TARGET_DIR/debug" \
		RPTADV_CODEC_G711_LIBRARY="$$CARGO_TARGET_DIR/debug/librptadv_codec_g711.so" \
		RPTADV_CODEC_PCM_LIBRARY="$$CARGO_TARGET_DIR/debug/librptadv_codec_pcm.so" \
		$(PYTHON) -m unittest discover -s tests; \
		LLVM_COV_FLAGS="$${LLVM_COV_FLAGS:-} -object=$(CURDIR)/build/coverage/native/ffmpeg-fault-smoke -object=$(CURDIR)/build/coverage/backends/lib/librptadv_dialogic.so.1 -object=$(CURDIR)/build/coverage/backends/lib/librptadv_spandsp_decode.so.1" \
		$(CARGO) llvm-cov report --include-ffi --ignore-filename-regex "$(COVERAGE_EXCLUDE)|released_adpcm[.]inc|/build/external/" --json --output-path build/coverage/rust.json
	$(PYTHON) tests/check_coverage.py build/coverage/rust.json

coverage-foundations:
	$(MAKE) coverage COVERAGE_EXCLUDE='rust/(bcg729|gsm|ffmpeg|ilbc|opus|spandsp|speex)/'

coverage-codecs:
	$(MAKE) coverage COVERAGE_EXCLUDE='rust/(provider|g711|pcm|dialogic)/|glue[.]c|packaging/external/dialogic/'

coverage-owned-c:
	$(MAKE) coverage COVERAGE_EXCLUDE='[.]rs$$'

package-check: all
	set -eu; stage=$$(mktemp -d "$(CURDIR)/build/package.XXXXXX"); \
	trap 'rm -rf "$$stage"' EXIT; \
	tar --exclude='./.git' --exclude='./.work' --exclude='./build' --exclude='./target' -cf - . | tar -xf - -C "$$stage"; \
	chmod 0755 "$$stage/debian/rules"; \
	cd "$$stage"; dpkg-buildpackage -us -uc -b

debian-package-check: package-check

# Exercise the installed public ABI even when release builds use nocheck.
package-artifact-check: package-check
	set -eu; stage=$$(mktemp -d "$(CURDIR)/build/package-abi.XXXXXX"); \
	trap 'rm -rf "$$stage"' EXIT; \
	for package in $$(sed -n 's/^Package: //p' debian/control); do \
		dpkg-deb --extract build/"$$package"_*.deb "$$stage"; \
	done; \
	mkdir -p "$$stage/consumer/src"; \
	printf '%s\n' '[package]' 'name = "codec-sdk-smoke"' 'version = "0.0.0"' 'edition = "2024"' \
	  '[workspace]' '[dependencies]' "rptadv-codec-client = { path = \"$$stage$(CLIENT_SDK)\" }" > "$$stage/consumer/Cargo.toml"; \
	cp Cargo.lock "$$stage/consumer/"; cp rust/client/tests/providers.rs "$$stage/consumer/src/lib.rs"; \
	RPTADV_CODEC_INCLUDE="$$stage$(PREFIX)/include/rptadv-codec" RPTADV_CODEC_DIR="$$stage$(LIBDIR)" \
	  LD_LIBRARY_PATH="$$stage$(LIBDIR):$$LD_LIBRARY_PATH" CARGO_TARGET_DIR="$(CURDIR)/target" \
	  $(CARGO) test --offline --manifest-path "$$stage/consumer/Cargo.toml" --lib; \
	for library in $(LIBRARIES); do \
		readelf -d "$$stage$(LIBDIR)/$$library.so.1" | grep -F "$$library.so.1"; \
	done; \
	readelf -d "$$stage$(LIBDIR)/librptadv_codec_spandsp.so.1" | grep -F "librptadv_spandsp_decode.so.1"; \
	readelf -d "$$stage$(LIBDIR)/librptadv_spandsp_decode.so.1" | grep -F "librptadv_spandsp_decode.so.1"; \
	RPTADV_CODEC_DIR="$$stage$(LIBDIR)" LD_LIBRARY_PATH="$$stage$(LIBDIR)" PYTHONPATH=tests \
		$(PYTHON) -m unittest test_g722_headroom test_spandsp_receive_headroom; \
	$(CC) -std=c11 -Wall -Wextra -Werror -I"$$stage$(PREFIX)/include/rptadv-codec" \
		tests/abi_header_smoke.c -L"$$stage$(LIBDIR)" -lrptadv_codec_g711 \
		-o "$$stage/abi-header-smoke"; \
	LD_LIBRARY_PATH="$$stage$(LIBDIR):$$LD_LIBRARY_PATH" "$$stage/abi-header-smoke"

# The shared release workflow publishes declared native packages and tracked source.
release-packages: package-artifact-check dist
	rm -rf build/debian-source
	mkdir -p build/debian-source
	set -eu; for package in $$(sed -n 's/^Package: //p' debian/control); do \
		cp build/"$$package"_*.deb build/debian-source/; \
	done

dist: | build
	git -c safe.directory=$(CURDIR) archive --format=tar --prefix=$(PACKAGE)-$(VERSION)/ HEAD | \
		gzip -n > build/$(PACKAGE)-$(VERSION).tar.gz

platform-verify: test install-check release-packages

clean:
	$(CARGO) clean
	rm -rf build
