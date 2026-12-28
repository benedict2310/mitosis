#!/bin/sh
# Moves a machine between two node processes halfway through a typed command, kills the first
# node, and finishes the command on the second. Usage: check_move.sh path/to/mitosis
set -eu
bin=$1
dir=$(mktemp -d)
pids=
trap 'kill $pids 2>/dev/null || true; rm -rf "$dir"' EXIT
a=127.0.0.1:7101 b=127.0.0.1:7102 directory=127.0.0.1:7100
head -c 32 /dev/urandom > "$dir/nodes"
head -c 32 /dev/urandom > "$dir/users"
key="--token-file $dir/users"
peer="--node-token-file $dir/nodes"

"$bin" directory --listen $directory --state "$dir/owners" $peer & pids="$pids $!"
"$bin" node --listen $a --directory $directory $peer --user-token-file $dir/users & first=$!; pids="$pids $first"
"$bin" node --listen $b --directory $directory $peer --user-token-file $dir/users & pids="$pids $!"
for node in $a $b; do
    i=0
    until "$bin" status --node $node $key 2>/dev/null; do
        i=$((i + 1)); [ $i -lt 50 ]; sleep 0.1
    done
done

if "$bin" status --node $a --token-file "$dir/nodes"; then echo "the node token works for users"; exit 1; fi
"$bin" start --node $a --kernel guest/kernel.elf --app guest/rare_window_fixed.elf shop $key
"$bin" type --node $a shop ap $key
"$bin" move --node $a shop --to $b $key
if "$bin" type --node $a shop x $key; then echo "the first node still runs it"; exit 1; fi
kill -9 $first
"$bin" type --node $b shop p --enter $key
sleep 0.5
"$bin" status --node $b $key
"$bin" console --node $b shop $key | tee "$dir/console"
grep -q ' ok$' "$dir/console"
echo "move: ok"
