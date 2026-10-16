# Supported targets and compilers:
#
#   TARGET         TRIPLET                     COMPILER
#   native         x86_64-pc-linux-gnu (*)     cc
#   native-static  native-native-musl          zig cc
#   wasi           wasm32-wasi-musl            zig cc
#   emscripten     wasm32-unknown-emscripten   emcc
#
# (*) the actual triplet for "native" depends on your system, of course
#
EMCC_AVAILABLE := $(shell which emcc 2>/dev/null)

SRCS = src/str.c src/bytes.c src/builtins.c src/debug.c src/unsafe.c src/operator.c src/posix.c \
       vendored/ryu/ryu/f2s.c vendored/ryu/ryu/d2s.c

# RYU_FLOAT_FULL_TABLE makes f2s use its dedicated binary32 powers-of-five
# tables instead of depending on the larger d2s tables.
#
# RYU_ONLY_64_BIT_OPS disables d2s's __uint128_t path. Zig lowers those
# operations to compiler runtime helpers whose signatures conflict under the
# WASM multivalue ABI, so use Ryu's portable 64-bit implementation instead.
RYU_CFLAGS := -I $(CURDIR)/vendored/ryu -DRYU_FLOAT_FULL_TABLE -DRYU_ONLY_64_BIT_OPS

# Add BUILD_TYPE with a default value
BUILD_TYPE ?= release
OUTPUT_KIND ?= exe
# Optional: value for -march=<MARCH> (e.g. "native"). When set, objects are
# compiled with -march=$(MARCH) and cached under a dedicated BUILD_DIR.
MARCH ?=
# MARCH comes from the user and ends up in a shell command and in a directory
# name, so we validate it before using it (see spy.build.flags.validate_march).
MARCH_RAW := $(value MARCH)

ifeq ($(filter $(BUILD_TYPE),debug release),)
  $(error Invalid BUILD_TYPE: '$(BUILD_TYPE)'. Valid: debug, release)
endif

ifeq ($(filter $(OUTPUT_KIND),exe testlib),)
  $(error Invalid OUTPUT_KIND: '$(OUTPUT_KIND)'. Valid: exe, testlib)
endif

ifeq ($(OUTPUT_KIND), testlib)
  BUILD_DIR := build/$(TARGET)/$(BUILD_TYPE)-testlib
else
  BUILD_DIR := build/$(TARGET)/$(BUILD_TYPE)
endif
ifneq ($(MARCH_RAW),)
  # single-quote it for the shell: ' -> '\''
  MARCH_Q := $(subst ','\'',$(MARCH_RAW))
  # `--march=...` alone validates (exit status != 0 and a message on stderr)
  ifneq ($(shell python -m spy.build.flags --march='$(MARCH_Q)' && echo ok),ok)
    $(error Invalid MARCH: '$(MARCH_RAW)')
  endif
  BUILD_DIR := $(BUILD_DIR)-march-$(MARCH_RAW)
  MARCH_ARG := --march='$(MARCH_Q)'
else
  MARCH_ARG :=
endif

# don't bother invoking spy.build.flags if we don't have a TARGET
ifneq ($(TARGET),)
	CC             := $(shell python -m spy.build.flags --cc     --target=$(TARGET))
	AR             := $(shell python -m spy.build.flags --ar     --target=$(TARGET))
	CFLAGS         := $(shell python -m spy.build.flags --cflags --target=$(TARGET) --build-type=$(BUILD_TYPE) --output-kind=$(OUTPUT_KIND) $(MARCH_ARG)) $(RYU_CFLAGS)
endif

# ------- no target specified -------
ifeq ($(TARGET),)
	.DEFAULT_GOAL := all

# ---------- wasi target ----------
else ifeq ($(TARGET), wasi)
	LDFLAGS := \
		--no-entry \
		--import-memory

	ifeq ($(OUTPUT_KIND), testlib)
		.DEFAULT_GOAL := wasi_all_testlib
	else
		.DEFAULT_GOAL := wasi_all
	endif

# -------- emscripten target --------
else ifeq ($(TARGET), emscripten)
	LDFLAGS := \
		-sWASM_BIGINT \
		-sEXPORTED_RUNTIME_METHODS=HEAP8

	SRCS := \
		$(SRCS) \
		src/jsffi/jsffi.c

	# EM_JS-declared functions (jsffi_init, jsffi_call_method_N, ...) carry
	# import_module/import_name attributes instead of a real body. LLVM's
	# LTO codegen does not reliably preserve those attributes when the
	# object is linked with -flto, which makes wasm-ld report them as
	# undefined symbols in release builds.
	# jsffi.c is pure glue with nothing to gain from LTO, so always
	# compile it without -flto here, regardless of BUILD_TYPE.
	JSFFI_CFLAGS = $(filter-out -flto,$(CFLAGS))

$(BUILD_DIR)/src/jsffi/jsffi.o: src/jsffi/jsffi.c | $(BUILD_DIR)
	mkdir -p $(dir $@)
	$(CC) $(JSFFI_CFLAGS) -MMD -MF $@.d -c $< -o $@

  ifeq ($(EMCC_AVAILABLE),)
    # emcc not found - display message and skip
    $(warning Skipping emscripten target - emcc compiler not found in PATH)
    .DEFAULT_GOAL := skip_emscripten
  else
    .DEFAULT_GOAL := emscripten_all
  endif

# ---------- native target ----------
else ifeq ($(TARGET), native)
	.DEFAULT_GOAL := native_all

# ------- native-static target ------
else ifeq ($(TARGET), native-static)
  ifeq ($(shell uname -s),Darwin)
    $(warning Skipping native-static target - not supported on macOS)
    .DEFAULT_GOAL := skip_native_static
  else
    .DEFAULT_GOAL := native_static_all
  endif

# ---------- invalid target ---------
else
	.DEFAULT_GOAL := usage
endif

OBJS         := $(patsubst %.c,$(BUILD_DIR)/%.o,$(SRCS))

# Build all targets in release/debug mode
all:
	make TARGET=native        BUILD_TYPE=release OUTPUT_KIND=exe
	make TARGET=native        BUILD_TYPE=debug   OUTPUT_KIND=exe
	make TARGET=native-static BUILD_TYPE=release OUTPUT_KIND=exe
	make TARGET=native-static BUILD_TYPE=debug   OUTPUT_KIND=exe

	make TARGET=wasi          BUILD_TYPE=release OUTPUT_KIND=exe
	make TARGET=wasi          BUILD_TYPE=debug   OUTPUT_KIND=exe
	make TARGET=wasi          BUILD_TYPE=debug   OUTPUT_KIND=testlib

	make TARGET=emscripten    BUILD_TYPE=release OUTPUT_KIND=exe
	make TARGET=emscripten    BUILD_TYPE=debug   OUTPUT_KIND=exe
	make TARGET=emscripten    BUILD_TYPE=debug   OUTPUT_KIND=testlib

# wasi-specific rules
wasi_all_testlib: $(BUILD_DIR)/libspy.wasm
wasi_all: $(BUILD_DIR)/libspy.a

# libspy.wasm is loaded by the SPy VM, which provides the debug helpers as WASM
# imports: this is why we build it out of the testlib flavor
$(BUILD_DIR)/libspy.wasm: $(BUILD_DIR)/libspy.a
	$(CC) \
        --target=wasm32-wasi-musl \
        -mexec-model=reactor \
        -Wl,--whole-archive \
        $(BUILD_DIR)/libspy.a \
        -o $@

# emscripten-specific rules
emscripten_all: $(BUILD_DIR)/libspy.mjs

$(BUILD_DIR)/libspy.mjs: $(BUILD_DIR)/libspy.a
	$(CC) \
		$(LDFLAGS) \
        -Wl,--whole-archive \
		$(BUILD_DIR)/libspy.a \
		-o $@


$(BUILD_DIR):
	mkdir -p $@

# generic rules
native_all: $(BUILD_DIR)/libspy.a

native_static_all: $(BUILD_DIR)/libspy.a

$(BUILD_DIR)/libspy.a: $(OBJS)
	$(AR) rcs $@ $(OBJS)

$(BUILD_DIR)/%.o: %.c | $(BUILD_DIR)
	mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MF $@.d -c $< -o $@


# without this, editing a header does not trigger a recompilation, and we can
# end up with .a files whose objects were compiled with different versions of
# debug.h
-include $(OBJS:.o=.o.d)

skip_native_static:
	@echo "Skipping native-static build - not supported on macOS"

skip_emscripten:
	@echo "Skipping emscripten build - emcc compiler not found"
	@echo "To build for emscripten, please install and activate the emsdk toolchain"

clean:
	rm -rf build


usage:
	@echo "Usage: make TARGET=[wasi|emscripten|native|native-static] BUILD_TYPE=[release|debug]"
