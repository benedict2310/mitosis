#!/bin/sh
# Kills a node halfway through a typed command, waits for another node to restart its machine
# from the last saved copy, and finishes the command there. Then freezes that node until it loses
# the machine, and checks that it does not go on running it. Usage: check_node_failure.sh path/to/mitosis
set -eu
bin=$1
dir=$(mktemp -d)
pids=
trap 'kill -CONT $pids 2>/dev/null || true; kill $pids 2>/dev/null || true; rm -rf "$dir"' EXIT
a=127.0.0.1:7111 b=127.0.0.1:7112 c=127.0.0.1:7113 directory=127.0.0.1:7110

wait_for() { # node pattern seconds
    i=0
    until "$bin" status --node "$1" > "$dir/status" 2>/dev/null && { [ -z "$2" ] || grep -q "$2" "$dir/status"; }; do
        i=$((i + 1)); [ $i -lt $(($3 * 10)) ] || { echo "$1 never showed: $2"; exit 1; }
        sleep 0.1
    done
}
start_node() { "$bin" node --listen "$1" --directory $directory & last=$!; pids="$pids $last"; }

"$bin" directory --listen $directory --state "$dir/owners" & pids="$pids $!"
sleep 0.3
start_node $a; first=$last
start_node $b; second=$last
wait_for $a '' 5
"$bin" start --node $a --kernel guest/kernel.elf --app guest/rare_window_fixed.elf shop
"$bin" type --node $a shop ap
sleep 6 # A changed machine is saved every 5 seconds.
kill -9 $first
begin=$(date +%s)
wait_for $b 'shop idle, ownership 2' 30
echo "restarted after $(($(date +%s) - begin)) s"
"$bin" type --node $b shop p --enter
sleep 0.5
"$bin" console --node $b shop | tee "$dir/console"
grep -q ' ok$' "$dir/console"

sleep 6
start_node $c
kill -STOP $second
wait_for $c 'shop idle, ownership 3' 30
kill -CONT $second
wait_for $b 'shop gone' 5
if "$bin" type --node $b shop x; then echo "the frozen node still runs it"; exit 1; fi
"$bin" console --node $c shop | cmp - "$dir/console"
echo "node failure: ok"
