#!/bin/sh
# Rebuild the requirements*.txt files with the hash of every package for every
# system. Existing versions stay. Edit a .in file or pass --upgrade-package NAME.
set -eu
cd "$(dirname "$0")"
for name in requirements requirements-ice requirements-ice-small requirements-browser requirements-ci; do
    deps=
    [ $name = requirements-ice-small ] && deps=--no-deps
    uv pip compile --quiet --universal --python-version 3.12 --generate-hashes \
        --only-binary :all: --no-annotate --custom-compile-command "sh lock.sh" \
        $deps "$@" $name.in -o $name.txt
done
