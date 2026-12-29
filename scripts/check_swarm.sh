#!/bin/sh
# Forks one running machine across four nodes, finds the planted crash, and replays it on each.
# Then kills a node and freezes another during a larger swarm. Usage: check_swarm.sh path/to/mitosis
set -eu
bin=$1
dir=$(mktemp -d)
pids=
trap 'kill -9 $pids 2>/dev/null || true; rm -rf "$dir"' EXIT
directory=127.0.0.1:7140 a=127.0.0.1:7141
head -c 32 /dev/urandom > "$dir/nodes"
head -c 32 /dev/urandom > "$dir/users"
key="--token-file $dir/users"

"$bin" directory --listen $directory --state "$dir/owners" --node-token-file "$dir/nodes" & pids=$!
sleep 0.3
for port in 7141 7142 7143 7144; do
    "$bin" node --listen 127.0.0.1:$port --directory $directory --node-token-file "$dir/nodes" --user-token-file "$dir/users" &
    frozen=${last-}; last=$!; pids="$pids $last"
done
for port in 7142 7143 7144; do
    i=0
    until "$bin" status --node 127.0.0.1:$port $key 2>/dev/null; do i=$((i + 1)); [ $i -lt 50 ]; sleep 0.1; done
done
sleep 0.5
"$bin" start --node $a --kernel guest/kernel.elf --app guest/rare_window.elf shop $key
"$bin" type --node $a shop ap $key
sleep 0.2
before=$("$bin" status --node $a $key)

"$bin" fork --node $a shop $key > "$dir/out" && { echo "the crash was missed"; exit 1; } || [ $? = 1 ]
cat "$dir/out"
grep -q '^10000 futures in .* 9999 passed, 1 did not$' "$dir/out"
grep -qx 'future 9828: failed at clock 78009736' "$dir/out"
grep -qx '4 of 4 nodes replayed it identically' "$dir/out"
[ "$(grep -c ' ran [1-9]' "$dir/out")" = 4 ]
[ "$("$bin" status --node $a $key)" = "$before" ] # The machine itself noticed nothing.

"$bin" fork --node $a shop --futures 100000 --spacing 791 $key > "$dir/out" 2> "$dir/err" & fork=$!
sleep 1
kill -9 $last
kill -STOP $frozen
wait $fork || [ $? = 1 ]
cat "$dir/err" "$dir/out" | head -12
grep -q '^100000 futures in ' "$dir/out"
! grep -q 'could not run' "$dir/out"
grep -qx '2 of 4 nodes replayed it identically' "$dir/out"
echo "swarm: ok"
