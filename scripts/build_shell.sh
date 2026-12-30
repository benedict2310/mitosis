#!/bin/sh
# Builds the shell machine into build/shell: the same kernel as build_doom.sh, and a root file system
# with BusyBox and Python. Needs gcc, cpio and curl.
set -eu
umask 022
cd "$(dirname "$0")/.."
out=build/shell
mkdir -p "$out"
# Files are made where no other account can swap them, then moved into place without following links.
made=$(mktemp -d)
trap 'rm -rf "$made"' EXIT
work=$(cd "$made" && pwd)

# What is checked is a private copy, and only that copy is used.
fetch() { # url sha256 name
    cp "$out/$3" "$work/$3" 2>/dev/null || true
    if ! echo "$2  $work/$3" | sha256sum -c --status 2>/dev/null; then
        curl -fsSLo "$work/$3" "$1"
        echo "$2  $work/$3" | sha256sum -c
    fi
    cp "$work/$3" "$work/checked"
    mv -fT "$work/checked" "$out/$3"
}
fetch https://s3.amazonaws.com/spec.ccfc.min/firecracker-ci/v1.13/x86_64/vmlinux-6.1.141 \
    b36a4a1b10f33b9cfdcde3d1a787d9c090556a3edb211cd06d1f3f9a6c7e8724 vmlinux
fetch https://dl-cdn.alpinelinux.org/alpine/v3.22/releases/x86_64/alpine-minirootfs-3.22.2-x86_64.tar.gz \
    412454ed98025ad9cd910d13f3d448b184e81502baa83180e89f98d0f13674be alpine.tar.gz
fetch https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-x86_64-unknown-linux-musl-install_only_stripped.tar.gz \
    0bc65be3823c51ce2d078b2c78dde841df212459401ce25a693ae7a61e1256ce python.tar.gz

root=$work/root
mkdir -p "$root/usr/local"
tar xzf "$work/alpine.tar.gz" -C "$root"
tar xzf "$work/python.tar.gz" -C "$root/usr/local" --strip-components=1
# What a machine without a screen or a network has no use for, as it all stays in memory.
lib=$root/usr/local/lib
rm -rf "$root/usr/local/include" "$root/usr/local/share" "$lib"/libpython* "$lib"/libtcl* "$lib"/tcl* "$lib"/tk* \
    "$lib"/itcl* "$lib"/thread* "$lib"/pkgconfig "$lib"/python3.12/site-packages "$lib"/python3.12/config-* \
    "$lib"/python3.12/test "$lib"/python3.12/idlelib "$lib"/python3.12/tkinter "$lib"/python3.12/ensurepip \
    "$lib"/python3.12/lib2to3 "$lib"/python3.12/turtle* "$lib"/python3.12/pydoc_data
gcc -O2 -Wall -Wextra -static guest/shell/init.c -o "$root/init"
(cd "$root" && find . | sort | cpio -o -H newc -R 0:0 --quiet | gzip -n9) > "$work/initrd"
mv -fT "$work/initrd" "$out/initrd"
echo "built $out/vmlinux and $out/initrd"
