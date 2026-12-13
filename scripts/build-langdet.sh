#!/usr/bin/env bash
# Build bin/whisper-langdet (tools/whisper-langdet.c) against an already configured + built whisper.cpp tree.
#   scripts/build-langdet.sh <whisper.cpp source dir> <cmake build dir>
# Needs the static libraries libwhisper.a, libggml*.a in the build dir. Prints nothing on success.
set -euo pipefail
SRC="$1"; OBJ="$2"
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
lib() { find "$OBJ" -name "$1" -type f 2>/dev/null | head -1; }
W="$(lib libwhisper.a)"; G="$(lib libggml.a)"; GC="$(lib libggml-cpu.a)"; GB="$(lib libggml-base.a)"
[ -n "$W" ] && [ -n "$G" ] && [ -n "$GC" ] && [ -n "$GB" ] || { echo "static whisper/ggml libraries not found in $OBJ" >&2; exit 1; }
CC_BIN="${CC:-cc}"; command -v "$CC_BIN" >/dev/null || CC_BIN=gcc
"$CC_BIN" -O2 -I"$SRC/include" -I"$SRC/ggml/include" "$ROOT/tools/whisper-langdet.c" \
  "$W" "$G" "$GC" "$GB" -lm -lstdc++ -lpthread -ldl -lgomp -o "$ROOT/bin/whisper-langdet.tmp"
mv "$ROOT/bin/whisper-langdet.tmp" "$ROOT/bin/whisper-langdet"
