#!/bin/sh
# Runs the demo through the wall's own requests: boot, fork, replay the crash, fork the fixed app.
# Usage: check_wall.sh path/to/mitosis
set -eu
bin=$1
dir=$(mktemp -d)
scripts/demo.sh "$bin" > "$dir/log" 2>&1 & demo=$!
trap 'kill $demo 2>/dev/null || true; wait $demo 2>/dev/null || true; rm -rf "$dir"' EXIT

i=0
until grep -q '^open ' "$dir/log"; do i=$((i + 1)); [ $i -lt 50 ]; sleep 0.2; done
url=$(sed -n 's/^open \(.*\)#.*/\1/p' "$dir/log")
secret=$(sed -n 's/^open .*#//p' "$dir/log")

ask() { curl -sS -X POST "${url}api/$1" -H "Authorization: Bearer $secret" -d "$2"; }

# Forks machine $1, waits for the end, and leaves the result in $dir/state.
fork() {
    i=0
    until ask state '{"run":0,"from":0}' | grep -q "\"name\":\"$1\",\"state\":\"idle\""; do i=$((i + 1)); [ $i -lt 50 ]; sleep 0.2; done
    ask fork "{\"machine\":\"$1\",\"start\":0,\"count\":10000}" | grep -qx '{"text":""}'
    i=0
    while sleep 0.2; do
        ask state '{"run":0,"from":0}' > "$dir/state"
        if grep -q '"active":false' "$dir/state"; then break; fi
        i=$((i + 1)); [ $i -lt 300 ]
    done
    grep -q '"error":""' "$dir/state"
    [ "$(grep -o '"codes":"[px]*"' "$dir/state" | cut -d'"' -f4 | tr -d '\n' | wc -c)" = 10000 ]
}

crashes() { grep -o '"codes":"[px]*"' "$dir/state" | cut -d'"' -f4 | tr -cd x | wc -c; }

curl -sS "$url" | grep -q '<title>Mitosis</title>'
[ "$(curl -s -o "$dir/refused" -w '%{http_code}' -X POST "${url}api/state" -d '{"run":0,"from":0}')" = 401 ]

ask start '{"fixed":false}' | grep -qx '{"text":"shop"}'
fork shop
[ "$(crashes)" = 1 ]
for port in 7141 7142 7143 7144; do
    ask replay "{\"future\":9828,\"node\":\"127.0.0.1:$port\",\"clock\":null}" >> "$dir/replays"
    echo >> "$dir/replays"
done
[ "$(sort -u "$dir/replays" | wc -l)" = 1 ]
grep -q '"fault":78000260' "$dir/replays"

ask start '{"fixed":true}' | grep -qx '{"text":"shop-fixed"}'
fork shop-fixed
[ "$(crashes)" = 0 ]
echo "wall: ok"
