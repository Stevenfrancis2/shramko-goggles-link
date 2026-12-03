#!/bin/bash
# Build the goggles-side Eyepiece receiver from natartos PR #5 sources using the
# Android NDK clang on Windows. Output: dist/ (loader + overlay hook + bridge).
#
#   SRC  = natartos checkout (eyepiece branch)
#   NDK  = Android NDK r26+ for Windows
# Part of Shramko Goggles Link (AGPL-3.0-or-later).
set -e
SRC="${SRC:-/c/dev/_upstream/natartos}"
NDKBIN="${NDKBIN:-/c/dev/_tools/android-ndk-r26d/toolchains/llvm/prebuilt/windows-x86_64/bin}"
OUT="${OUT:-$(cd "$(dirname "$0")" && pwd)/dist}"
CLANG="$NDKBIN/aarch64-linux-android28-clang.cmd"
STRIP="$NDKBIN/llvm-strip.exe"
mkdir -p "$OUT"

MOD_CFLAGS="-shared -fPIC -O2 -fno-builtin -nostdlib -I$SRC/include -I$SRC/mods"
# bridge: vendored copy of natartos mods/eyepiece/bridge + display sync (genlock.inc)
BR="${BR:-$(cd "$(dirname "$0")" && pwd)/bridge}"

echo "== loader =="
"$CLANG" $MOD_CFLAGS -Wl,-soname,natartos_loader.so -o "$OUT/natartos_loader.so" "$SRC/src/natartos_loader.c"

echo "== hook_overlay =="
"$CLANG" $MOD_CFLAGS -Wl,-soname,hook_overlay.so -o "$OUT/hook_overlay.so" "$SRC/mods/overlay/mod.c"

echo "== hook_menu =="
"$CLANG" $MOD_CFLAGS -Wl,-soname,hook_menu.so -o "$OUT/hook_menu.so" "$SRC/mods/menu/mod.c"

echo "== mod_zuim_eyepiece =="
"$CLANG" $MOD_CFLAGS -Wl,-soname,mod_zuim_eyepiece.so -o "$OUT/mod_zuim_eyepiece.so" "$SRC/mods/eyepiece/mod.c"

echo "== eyepiece_bridge =="
"$CLANG" -O2 -Wall -Wextra -Wno-unused-parameter -std=gnu11 \
  -ffunction-sections -fdata-sections -Wl,--gc-sections \
  -o "$OUT/eyepiece_bridge" \
  "$BR/eyepiece_bridge.c" "$BR/swdec.c" "$BR/hwdec.c" "$BR/dispout.c" \
  "$BR/yuv2fb.c" "$BR/fbout.c" "$BR/fbtext.c" "$BR/headtrack.c" \
  -ldl -lm
"$STRIP" "$OUT/eyepiece_bridge" 2>/dev/null || true

echo "== dist =="
ls -la "$OUT"
cd "$OUT" && sha256sum * 2>/dev/null | tee SHA256SUMS.txt
