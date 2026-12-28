#!/bin/sh
# Linux has no window yet. It runs the same workers against the desktop.
set -eu
cd "$(dirname "$0")/.."
root=$PWD
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
python native/stage.py linux "$work/app"
cd "$work/app"
blood check
blood test --engine vm
blood build peerweft.main -o peerweft
PW_LOOP=1 PW_WASM=1 python "$root/native/check.py" "$work/app/peerweft"
