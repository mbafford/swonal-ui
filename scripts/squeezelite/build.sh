#!/usr/bin/env bash
# Build the static, PCM-only squeezelite the daemon runs as a Music Assistant player.
# Run on an aarch64 Linux machine with gcc and git. Usage: build.sh [output-file]
# Install as /data/local/bin/squeezelite on the Tonal (root, 0755), and set the player's output
# codec to WAV in Music Assistant: this build has no FLAC decoder.
set -euo pipefail

REV=b02a9ac77794c9914fa2b70caa98010e9f23cc2d
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$(realpath -m "${1:-squeezelite}")"
[ "$(uname -m)" = aarch64 ] || { echo "Build this on aarch64 Linux." >&2; exit 1; }

SRC="$(mktemp -d)"
trap 'rm -rf "$SRC"' EXIT
git clone -q https://github.com/ralph-irving/squeezelite "$SRC"
cd "$SRC"
git checkout -q "$REV"
git apply "$HERE/tonal.patch"
gcc -static -O2 -std=gnu99 -fcommon -DNO_FAAD -DNO_MAD -DNO_MPG123 \
  main.c slimproto.c buffer.c stream.c utils.c output.c output_stdout.c output_pack.c decode.c pcm.c \
  -lpthread -lm -lrt -o "$OUT"
echo "Built $OUT"
