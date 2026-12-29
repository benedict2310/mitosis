#!/bin/sh
# Builds the Doom machine into build/doom: a Linux kernel, and Doom with the free Freedoom levels.
# Needs gcc, cpio, git, curl and unzip.
set -eu
cd "$(dirname "$0")/.."
out=build/doom
mkdir -p "$out"

fetch() { # url sha256 file
    if ! echo "$2  $3" | sha256sum -c --status 2>/dev/null; then
        curl -fsSLo "$3" "$1"
        echo "$2  $3" | sha256sum -c
    fi
}
fetch https://s3.amazonaws.com/spec.ccfc.min/firecracker-ci/v1.13/x86_64/vmlinux-6.1.141 \
    b36a4a1b10f33b9cfdcde3d1a787d9c090556a3edb211cd06d1f3f9a6c7e8724 "$out/vmlinux"
fetch https://github.com/freedoom/freedoom/releases/download/v0.13.0/freedoom-0.13.0.zip \
    3f9b264f3e3ce503b4fb7f6bdcb1f419d93c7b546f4df3e874dd878db9688f59 "$out/freedoom.zip"

commit=e257a09527062bfb986b6e5e0780839b6cbd5b71
# Fetched every time, because Git would not notice an edited checkout.
rm -rf "$out/doomgeneric"
git init -q "$out/doomgeneric"
git -C "$out/doomgeneric" fetch -q --depth 1 https://github.com/ozkl/doomgeneric "$commit"
git -C "$out/doomgeneric" checkout -q FETCH_HEAD

root=$out/root
rm -rf "$root"
mkdir -p "$root"
unzip -qojd "$root" "$out/freedoom.zip" '*/freedoom1.wad'
mv "$root/freedoom1.wad" "$root/doom1.wad"
src=$out/doomgeneric/doomgeneric
game=$(sed -n 's/^SRC_DOOM = //p' "$src/Makefile" | tr ' ' '\n' | grep '\.o$' | grep -v xlib | sed "s|^|$src/|; s|\.o$|.c|")
gcc -O2 -w -static -DNORMALUNIX -DLINUX -D_DEFAULT_SOURCE -DCMAP256 -DDOOMGENERIC_RESX=320 -DDOOMGENERIC_RESY=200 \
    -I"$src" $game guest/doom/doom.c -o "$root/init" -lm
(cd "$root" && find . | sort | cpio -o -H newc -R 0:0 --quiet) > "$out/initrd"
cp "$root/doom1.wad" "$out/doom1.wad"
echo "built $out/vmlinux and $out/initrd"
