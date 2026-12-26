#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
root=$PWD
mkdir -p build
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp experiments/gtk/host.blood experiments/gtk/package.blood engine.blood main.blood map.blood policy.blood protocol.blood "$work/"
cd "$work"
blood check
blood test
blood build peerweft.main -o peerweft-gtk
cp peerweft-gtk "$root/build/"
