#!/usr/bin/env bash
# One-shot installer for the sleep sound analyzer (Raspberry Pi OS 32/64-bit, Debian, Ubuntu).
#
#   ./setup.sh                      # everything (apt packages, venv, models, whisper.cpp)
#   SKIP_WHISPER=1 ./setup.sh       # no speech-to-text (much faster, nothing to compile)
#   WHISPER_MODELS="tiny tiny.en" ./setup.sh   # which whisper models to download (default both; "tiny" is the multilingual default)
#   WHISPER_MODELS="tiny tiny.en base" ./setup.sh   # also fetch "base" (optional upgrade, better Arabic, about twice the time)
#
# Safe to re-run: finished steps are skipped.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
ROOT="$PWD"

WHISPER_TAG="${WHISPER_TAG:-v1.9.6}"
WHISPER_MODELS="${WHISPER_MODELS:-tiny.en tiny}"
SKIP_WHISPER="${SKIP_WHISPER:-0}"
SKIP_APT="${SKIP_APT:-0}"

say()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mWARNING: %s\033[0m\n' "$*" >&2; }
SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"

ARCH="$(uname -m)"; BITS="$(getconf LONG_BIT)"
# A 32-bit Raspberry Pi OS can run on a 64-bit kernel (uname says aarch64): trust the userland instead.
case "$(dpkg --print-architecture 2>/dev/null || true)" in armhf) ARCH=armv7l ;; arm64) ARCH=aarch64 ;; esac
say "Machine: $ARCH, ${BITS}-bit userland, $(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-unknown OS}")"
MEM_KB="$(awk '/MemTotal/ {print $2}' /proc/meminfo)"
echo "RAM: $((MEM_KB / 1024)) MB   free disk here: $(df -h --output=avail . | tail -1 | tr -d ' ')"

# ---------------------------------------------------------------- 1. apt packages
if [ "$SKIP_APT" != "1" ]; then
  say "Installing system packages (ffmpeg, python venv, build tools)"
  $SUDO apt-get update
  PKGS="ffmpeg python3 python3-venv python3-pip python3-dev git curl ca-certificates"
  [ "$SKIP_WHISPER" != "1" ] && PKGS="$PKGS build-essential cmake"
  $SUDO apt-get install -y $PKGS
fi
command -v ffmpeg >/dev/null || { echo "ffmpeg is missing"; exit 1; }

# ---------------------------------------------------------------- 2. python venv
say "Creating the Python virtualenv (.venv)"
[ -x .venv/bin/python ] || python3 -m venv .venv
PIP=".venv/bin/pip"
$PIP install --quiet --upgrade pip || true

install_runtime() {
  # tflite-runtime wheels (the only ones that exist for 32-bit armv7) are built against NumPy 1.x.
  if [ "$ARCH" = "armv7l" ] || [ "$ARCH" = "armv6l" ]; then
    $PIP install --quiet "numpy<2" tflite-runtime && return 0
  else
    $PIP install --quiet numpy ai-edge-litert && return 0
    warn "ai-edge-litert failed, trying tflite-runtime"
    $PIP install --quiet "numpy<2" tflite-runtime && return 0
  fi
  return 1
}
if ! install_runtime; then
  warn "pip could not install a TFLite runtime. Retrying with the system numpy package."
  $SUDO apt-get install -y python3-numpy || true
  rm -rf .venv; python3 -m venv --system-site-packages .venv
  .venv/bin/pip install --quiet tflite-runtime || warn "No TFLite runtime could be installed: events will NOT be labelled (everything becomes 'Other noise'). See README troubleshooting."
fi

# ---------------------------------------------------------------- 3. YAMNet model
say "Downloading the YAMNet model"
mkdir -p models bin data/inbox data/reports data/processed
fetch() {  # fetch URL DEST MINBYTES
  if [ -s "$2" ] && [ "$(stat -c %s "$2")" -ge "$3" ]; then echo "have $2"; return 0; fi
  curl -fL --retry 4 --retry-delay 3 -o "$2.part" "$1" && mv "$2.part" "$2"
  [ "$(stat -c %s "$2")" -ge "$3" ] || { echo "download of $2 looks too small"; rm -f "$2"; return 1; }
}
fetch "https://storage.googleapis.com/download.tensorflow.org/models/tflite/task_library/audio_classification/android/lite-model_yamnet_classification_tflite_1.tflite" models/yamnet.tflite 4000000
fetch "https://raw.githubusercontent.com/tensorflow/models/master/research/audioset/yamnet/yamnet_class_map.csv" models/yamnet_class_map.csv 10000

# ---------------------------------------------------------------- 4. whisper.cpp
if [ "$SKIP_WHISPER" = "1" ]; then
  warn "SKIP_WHISPER=1: speech will not be transcribed (use: ./sleep-sounds process FILE --no-transcribe)."
else
  say "Downloading whisper models ($WHISPER_MODELS, quantised, ~30 MB each)"
  for m in $WHISPER_MODELS; do
    fetch "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-$m-q5_1.bin" "models/ggml-$m-q5_1.bin" 20000000 \
      || warn "could not download whisper model $m"
  done
  if [ -x bin/whisper-cli ]; then
    echo "bin/whisper-cli already built"
  else
    say "Building whisper.cpp $WHISPER_TAG (takes a while on a Pi 3B: roughly 20-40 minutes; do not interrupt)"
    mkdir -p third_party
    [ -d third_party/whisper.cpp ] || git clone --depth 1 --branch "$WHISPER_TAG" https://github.com/ggml-org/whisper.cpp third_party/whisper.cpp
    JOBS=2; [ "$MEM_KB" -lt 1500000 ] && JOBS=1      # 1 GB boards run out of RAM with parallel compiles
    FLAGS=""
    case "$ARCH" in
      armv7l|armv6l) FLAGS="-mfpu=neon-fp-armv8 -mfp16-format=ieee -mno-unaligned-access -funsafe-math-optimizations" ;;
    esac
    OBJ="third_party/whisper.cpp/cmake-out"
    build() {
      rm -rf "$OBJ"
      cmake -S third_party/whisper.cpp -B "$OBJ" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
        -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF -DWHISPER_SDL2=OFF "$@" \
        ${FLAGS:+-DCMAKE_C_FLAGS="$FLAGS" -DCMAKE_CXX_FLAGS="$FLAGS"} &&
      nice cmake --build "$OBJ" -j"$JOBS" --target whisper-cli
    }
    if ! build; then
      warn "build failed; retrying once without CPU auto-detection (GGML_NATIVE=OFF)"
      build -DGGML_NATIVE=OFF || warn "whisper.cpp could not be built. The analyzer still works without it (--no-transcribe)."
    fi
    BIN="$(find "$OBJ" -name whisper-cli -type f -perm -u+x 2>/dev/null | head -1)"
    if [ -n "$BIN" ]; then install -m755 "$BIN" bin/whisper-cli; echo "installed bin/whisper-cli"; fi
    if [ -x bin/whisper-cli ]; then
      # small helper that reports the probability of every language (used to keep auto-detection within Arabic/English)
      nice cmake --build "$OBJ" -j"$JOBS" --target whisper >/dev/null 2>&1 || true
      if scripts/build-langdet.sh third_party/whisper.cpp "$OBJ"; then echo "installed bin/whisper-langdet"; else warn "language helper could not be built; auto language detection will not be restricted to Arabic/English"; fi
    fi
    rm -rf "$OBJ"
  fi
  if [ -x bin/whisper-cli ] && [ ! -x bin/whisper-langdet ] && [ -d third_party/whisper.cpp ]; then
    # whisper-cli was already there (upgrade of an older install): build the helper on its own
    say "Building the language-detection helper"
    OBJ="third_party/whisper.cpp/cmake-out"
    JOBS=2; [ "$MEM_KB" -lt 1500000 ] && JOBS=1
    if cmake -S third_party/whisper.cpp -B "$OBJ" -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=OFF >/dev/null 2>&1 && nice cmake --build "$OBJ" -j"$JOBS" --target whisper >/dev/null 2>&1 && scripts/build-langdet.sh third_party/whisper.cpp "$OBJ"; then echo "installed bin/whisper-langdet"; else warn "language helper could not be built; auto language detection will not be restricted to Arabic/English"; fi
    rm -rf "$OBJ"
  fi
fi

# ---------------------------------------------------------------- 5. check
say "Checking the installation"
chmod +x sleep-sounds
./sleep-sounds doctor || warn "doctor reported a problem (see above)"
cat <<EOF

Setup finished.
  Process a recording:  ./sleep-sounds process /path/to/recording.m4a
  Watch an inbox:       ./sleep-sounds watch      (inbox = $ROOT/data/inbox)
  View reports:         ./sleep-sounds serve      (prints the URL)
  Everything at boot:   ./scripts/install-service.sh
EOF
