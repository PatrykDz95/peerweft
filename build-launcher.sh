#!/bin/sh
set -eu
mkdir -p build
cd build
printf 'LIBRARY KERNEL32.dll\nEXPORTS\nGetModuleFileNameW\nExitProcess\n' > kernel.def
printf 'LIBRARY SHELL32.dll\nEXPORTS\nShellExecuteW\n' > shell.def
printf 'LIBRARY USER32.dll\nEXPORTS\nMessageBoxW\n' > user.def
for i in kernel shell user; do lld-link /lib /def:$i.def /machine:x64 /out:$i.lib; done
clang --target=x86_64-pc-windows-msvc -O2 -ffreestanding -c ../win.c -o win.obj
lld-link win.obj kernel.lib shell.lib user.lib /entry:start /subsystem:windows /nodefaultlib /out:Peerweft.exe
