#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
root=$PWD
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/imports"
cp experiments/tls/*.blood "$work/"
cp experiments/windows/storage.blood "$work/"
for m in main engine map protocol policy hash; do
    sed '/^@export(/d' "$m.blood" > "$work/$m.blood"
done
cd "$work"
blood check
blood test --engine vm
blood build peerweft.main -o client
PW_LOOP=1 PW_WASM=1 python "$root/experiments/tls/interop.py" "$work/client"
