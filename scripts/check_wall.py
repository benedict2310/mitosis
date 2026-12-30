#!/usr/bin/env python3
"""Checks that the wall of AI attempts gives out a run while it is still being written."""
import pathlib
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request


def main():
    with tempfile.TemporaryDirectory() as d:
        run = pathlib.Path(d, "run.jsonl")
        wall = subprocess.Popen([sys.executable, "agent/wall.py", str(run), "--port", "0"], stdout=subprocess.PIPE, text=True)
        try:
            url = wall.stdout.readline().split()[0]
            check(run, url)
            crowd(wall.pid, url)
        finally:
            wall.kill()
            wall.wait()
    print("the wall shows a run as it grows")


def check(run, url):
    def get(path):
        with urllib.request.urlopen(url + path, timeout=10) as r:
            return r.read()

    def code(path):
        try:
            get(path)
            return 200
        except urllib.error.HTTPError as e:
            return e.code

    assert b"<title>AI attempts" in get("") and b"<title>AI attempts" in get("?replay=10")
    assert get("run?from=0") == b"", "the run is not there yet"
    run.write_bytes(b'{"a": 1}\n{"b"')
    assert get("run?from=0") == b'{"a": 1}\n', "half a line was given out"
    long = b'{"b": "' + b"x" * (1 << 19) + b'"}\n'
    run.write_bytes(b'{"a": 1}\n' + long + b'{"c": 3}\n')
    assert get("run?from=9") == long + b'{"c": 3}\n'
    assert get(f"run?from={9 + len(long)}") == b'{"c": 3}\n'
    run.write_bytes(b'{"a": 1}\n' + b"x" * (2 << 20) + b"\n")
    assert get("run?from=0") == b'{"a": 1}\n'
    assert code("run?from=9") == 413, "a line without a limit was read"
    run.write_bytes(b'{"a": 1}\n')
    assert [code(p) for p in ("run?from=-1", "run?from=x", "wall.py", "../README.md")] == [400, 400, 404, 404]
    server, key = url.rstrip("/").rsplit("/", 1)
    assert len(key) > 20
    with urllib.request.urlopen(f"{server}/{key}?replay=10", timeout=10) as r:
        assert r.url == url + "?replay=10", "the page needs the slash to find the run"
    url = server
    assert [code(p) for p in ("/", "/run", "//run", "/wrong/", f"/{key[:-1]}/run", f"/?{key}", "/%C3%A9/", f"/{key}/run")] == [403] * 7 + [200]


def crowd(pid, url):
    """Callers who never finish their request must not keep others out."""
    at = urllib.parse.urlsplit(url)
    callers = []
    try:
        for _ in range(300):
            callers.append(socket.create_connection((at.hostname, at.port), timeout=10))
            callers[-1].sendall(b"GET /")
        with urllib.request.urlopen(url, timeout=10) as r:
            assert r.status == 200
        threads = len(list(pathlib.Path(f"/proc/{pid}/task").iterdir()))
        assert threads < 100, f"300 callers hold {threads} threads"
    finally:
        for c in callers:
            c.close()


main()
