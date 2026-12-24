#!/bin/sh
set -eu
cd "$(dirname "$0")"
for arch in arm64 x86_64; do
  for demo in return42 arithmetic data hola_mundo; do
    clang -target "$arch-apple-macos11" -c "${arch}_${demo}.s" -o "${arch}_${demo}.o"
    python3 extract_text.py "${arch}_${demo}.o" "${arch}_${demo}.bin"
  done
done
