#!/bin/sh
set -eu
blood check
blood test
case "$(uname)" in
  Darwin) lib=libpeerweft.dylib ;;
  Linux) lib=libpeerweft.so ;;
  *) lib=peerweft.dll ;;
esac
blood build peerweft --emit cdylib --emit-header out.h -o "$lib"
blood build peerweft --emit cdylib --target wasm32-unknown-unknown -o peerweft.wasm
