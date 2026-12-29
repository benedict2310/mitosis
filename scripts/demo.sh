#!/bin/sh
# Runs a directory, four nodes and the wall on this computer until Ctrl-C.
# Usage: demo.sh path/to/mitosis
set -eu
bin=$1
dir=$(mktemp -d)
pids=
trap 'kill $pids 2>/dev/null || true; rm -rf "$dir"' EXIT
trap 'exit 130' INT TERM
head -c 32 /dev/urandom > "$dir/nodes"
head -c 32 /dev/urandom > "$dir/users"

"$bin" directory --listen 127.0.0.1:7140 --state "$dir/owners" --node-token-file "$dir/nodes" & pids=$!
sleep 0.3
for port in 7141 7142 7143 7144; do
    "$bin" node --listen 127.0.0.1:$port --directory 127.0.0.1:7140 --node-token-file "$dir/nodes" --user-token-file "$dir/users" &
    pids="$pids $!"
    echo "to pull the plug on 127.0.0.1:$port: kill -9 $!"
done
sleep 0.5
"$bin" wall --node 127.0.0.1:7141 --token-file "$dir/users" \
    --kernel guest/kernel.elf --app guest/rare_window.elf --fixed guest/rare_window_fixed.elf & pids="$pids $!"
wait $!
