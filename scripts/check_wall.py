#!/usr/bin/env python3
"""Checks that the wall of AI attempts gives out a run while it is still being written."""
import pathlib
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request


def main():
    with tempfile.TemporaryDirectory() as d:
        run = pathlib.Path(d, "run.jsonl")
        wall = subprocess.Popen([sys.executable, "agent/wall.py", str(run), "--port", "0"], stdout=subprocess.PIPE, text=True)
        try:
            check(run, wall.stdout.readline().split()[0])
        finally:
            wall.kill()
            wall.wait()
    print("the wall shows a run as it grows")


def check(run, url):
    def get(path, **headers):
        with urllib.request.urlopen(urllib.request.Request(url + path, headers=headers), timeout=10) as r:
            return r.read()

    def code(path, **headers):
        try:
            get(path, **headers)
            return 200
        except urllib.error.HTTPError as e:
            return e.code

    assert b"<title>AI attempts" in get("") and b"<title>AI attempts" in get("?replay=10")
    assert get("run?from=0") == b"", "the run is not there yet"
    run.write_bytes(b'{"a": 1}\n{"b"')
    assert get("run?from=0") == b'{"a": 1}\n', "half a line was given out"
    long = b'{"b": "' + b"x" * (3 << 20) + b'"}\n'
    run.write_bytes(b'{"a": 1}\n' + long + b'{"c": 3}\n')
    assert get("run?from=9") == long
    assert get(f"run?from={9 + len(long)}") == b'{"c": 3}\n'
    assert [code(p) for p in ("run?from=-1", "run?from=x", "wall.py", "../README.md")] == [400, 400, 404, 404]
    assert [code("run", Host=h) for h in ("localhost:1", "evil.example", "evil.example:7080")] == [200, 403, 403]


main()
