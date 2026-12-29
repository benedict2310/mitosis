#!/usr/bin/env python3
"""Plays the futures of one moment on three nodes, then with a node killed partway, then with no
nodes left. Each time they must end the same. Usage: check_doom_nodes.py path/to/linux"""
import json
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

COUNT, FORWARD, LEFT = 400, 1, 4
PORTS = (7171, 7172, 7173)

with tempfile.NamedTemporaryFile("w") as token:
    token.write("a secret for this check only")
    token.flush()
    key = ["--token-file", token.name]
    nodes = [subprocess.Popen([sys.argv[1], "node", "--listen", f"127.0.0.1:{p}", *key]) for p in PORTS]
    game = subprocess.Popen(
        [sys.argv[1], "--kernel", "build/doom/vmlinux", "--initrd", "build/doom/initrd", "--listen", "127.0.0.1:7174",
         "--nodes", ",".join(f"127.0.0.1:{p}" for p in PORTS), *key], stdout=subprocess.PIPE, text=True)
    try:
        url, secret = next(m.groups() for line in game.stdout if (m := re.match(r"open (.*)#(.*)$", line)))

        def send(what, body):
            request = urllib.request.Request(f"{url}api/{what}", json.dumps(body).encode(), {"Authorization": f"Bearer {secret}"})
            with urllib.request.urlopen(request, timeout=60) as answer:
                return answer.read()

        def play(keys=0, running=False):
            answer = send("play", {"keys": keys, "running": running, "after": 0})
            return json.loads(answer[4:4 + struct.unpack_from("<I", answer)[0]])

        def settled():
            until = time.time() + 90
            while (state := play())["phase"] != "playing":
                assert time.time() < until, "the game is stuck"
                time.sleep(0.02)
            assert not state["error"], state["error"]
            return state

        def fork():
            send("fork", {"back": 70, "count": COUNT})
            reel = json.loads(send("reel", {"id": settled()["reel"]}))
            print(f"{COUNT} futures on {reel['nodes']} nodes in {reel['ms']} ms, {sum(f['lived'] for f in reel['films'])} lived", flush=True)
            return reel

        settled()
        while not (state := play(FORWARD | (LEFT if play()["played"] // 35 % 3 == 0 else 0), True))["dead"] and state["played"] < 500:
            time.sleep(0.01)
        play()

        first = fork()
        assert first["nodes"] == 3 and [f["future"] for f in first["films"]] == list(range(COUNT))
        threading.Timer(first["ms"] / 2000, nodes[1].kill).start()
        second = fork()
        assert second["nodes"] in (2, 3) and second["films"] == first["films"], "a lost node changed the futures"
        for node in nodes:
            node.kill()
            node.wait()
        third = fork()
        assert third["nodes"] == 0 and third["films"] == first["films"], "nodes and this computer disagree"
        nodes.append(subprocess.Popen([sys.argv[1], "node", "--listen", f"127.0.0.1:{PORTS[0]}", *key]))
        time.sleep(1)
        fourth = fork()
        assert fourth["nodes"] == 1 and fourth["films"] == first["films"], "a node that came back is not used"
        if fourth["winner"] is not None:
            send("take", {"future": fourth["winner"]})
            settled()
        print("doom nodes: ok")
    finally:
        game.kill()
        for node in nodes:
            node.kill()
