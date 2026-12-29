#!/usr/bin/env python3
"""Plays the futures of one moment on three nodes, then with a node killed partway, then with no
nodes left, then with a node that two games share, then with one node on a slow link. Each time they must end the same. Usage: check_doom_nodes.py path/to/linux"""
import json
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

COUNT, FORWARD, LEFT = 400, 1, 4
PORTS = (7171, 7172, 7173)
SLOW = 7175
# Bytes a second. The whole start would take 25 minutes at UP, so only its first parts go that slowly. So does the
# first moment, but no later one, so that the node also gets to answer slowly.
UP, DOWN, SLOW_PARTS = 62_500, 500_000, 3
FRAME_HEAD, BASE, MOMENT, FILMS = 68, 2, 3, 4


def carry(source, to, rate=None, lock=None):
    """Copies one direction of a connection. Connections with the same lock share `rate` bytes a second."""
    try:
        while data := source.recv(16384):
            if rate:
                with lock:
                    time.sleep(len(data) / rate)
            to.sendall(data)
        to.shutdown(socket.SHUT_WR)
    except OSError:
        source.close()
        to.close()


def carry_request(source, to, lock, parts):
    head = source.recv(FRAME_HEAD + 1, socket.MSG_PEEK | socket.MSG_WAITALL)
    kind = head[FRAME_HEAD] if len(head) > FRAME_HEAD else 0
    parts.append(kind)
    carry(source, to, UP if kind == BASE and parts.count(BASE) <= SLOW_PARTS or kind == MOMENT and parts.count(MOMENT) == 1 else None, lock)


def slow_link(port, parts):
    door, up, down = socket.create_server(("127.0.0.1", SLOW), backlog=64), threading.Lock(), threading.Lock()
    while True:
        game_side = door.accept()[0]
        node_side = socket.socket()
        node_side.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
        try:
            node_side.connect(("127.0.0.1", port))
        except OSError:
            game_side.close()
            continue
        threading.Thread(target=carry_request, args=(game_side, node_side, up, parts), daemon=True).start()
        threading.Thread(target=carry, args=(node_side, game_side, DOWN, down), daemon=True).start()


with tempfile.NamedTemporaryFile("w") as token:
    token.write("a secret for this check only")
    token.flush()
    key = ["--token-file", token.name]
    nodes = [subprocess.Popen([sys.argv[1], "node", "--listen", f"127.0.0.1:{p}", *key]) for p in PORTS]
    games = []

    def start_game(port):
        games.append(subprocess.Popen(
            [sys.argv[1], "--kernel", "build/doom/vmlinux", "--initrd", "build/doom/initrd", "--listen", f"127.0.0.1:{port}",
             "--nodes", ",".join(f"127.0.0.1:{p}" for p in (*PORTS, SLOW)), *key], stdout=subprocess.PIPE, text=True))
        return next(m.groups() for line in games[-1].stdout if (m := re.match(r"open (.*)#(.*)$", line)))

    try:
        url, secret = mine = start_game(7174)

        def send(what, body):
            request = urllib.request.Request(f"{url}api/{what}", json.dumps(body).encode(), {"Authorization": f"Bearer {secret}"})
            with urllib.request.urlopen(request, timeout=60) as answer:
                return answer.read()

        def play(keys=0, running=False):
            answer = send("play", {"keys": keys, "running": running, "after": 0})
            return json.loads(answer[4:4 + struct.unpack_from("<I", answer)[0]])

        def settled():
            until = time.time() + 180
            while (state := play())["phase"] != "playing":
                assert time.time() < until, "the game is stuck"
                time.sleep(0.02)
            assert not state["error"], state["error"]
            return state

        def fork(count=COUNT):
            send("fork", {"back": 70, "count": count})
            reel = json.loads(send("reel", {"id": settled()["reel"]}))
            print(f"{count} futures on {reel['nodes']} nodes in {reel['ms']} ms, {sum(f['lived'] for f in reel['films'])} lived", flush=True)
            return reel

        def rest(reel):
            """Waits for nodes still playing shares, up to 8 each, that were finished elsewhere. They cannot help before."""
            time.sleep(1 + reel["ms"] / 1500)

        def fork_on(nodes, count=COUNT):
            """Forks until as many nodes have the level and help."""
            until = time.time() + 150
            while (reel := fork(count))["nodes"] != nodes:
                assert time.time() < until, "the nodes never got the level"
                time.sleep(1)
            return reel

        settled()
        while not (state := play(FORWARD | (LEFT if play()["played"] // 35 % 3 == 0 else 0), True))["dead"] and state["played"] < 500:
            time.sleep(0.01)
        play()

        first = fork_on(3)
        assert [f["future"] for f in first["films"]] == list(range(COUNT))
        rest(first)
        threading.Timer(first["ms"] / 2000, nodes[1].kill).start()
        second = fork()
        assert second["nodes"] in (2, 3), f"{second['nodes']} nodes helped"
        assert second["films"] == first["films"], "a lost node changed the futures"
        rest(second)
        for node in nodes:
            threading.Timer(first["ms"] / 2000, node.kill).start()
        assert fork()["films"] == first["films"], "losing every node changed the futures"
        for node in nodes:
            node.wait()
        third = fork()
        assert third["nodes"] == 0 and third["films"] == first["films"], "nodes and this computer disagree"
        nodes.append(subprocess.Popen([sys.argv[1], "node", "--listen", f"127.0.0.1:{PORTS[0]}", *key]))
        fourth = fork_on(1)
        assert fourth["films"] == first["films"], "a node that came back changed the futures"
        url, secret = start_game(7177)
        settled()
        for _ in range(80):
            play(0, True)
        play()
        shared = fork_on(1)
        url, secret = mine
        for _ in range(3):
            rest(shared)
            shared = fork()
            assert shared["nodes"] == 1, "another game took the node away"
        games[-1].kill()
        nodes[-1].kill()
        nodes[-1].wait()
        nodes.append(subprocess.Popen([sys.argv[1], "node", "--listen", f"127.0.0.1:{SLOW + 1}", *key]))
        seen = []
        threading.Thread(target=slow_link, args=(SLOW + 1, seen), daemon=True).start()
        assert fork(40)["nodes"] == 0, "a fork waited for a slow node to get the level"
        until = time.time() + 150
        while MOMENT not in seen:
            assert time.time() < until, "the slow node never got the level"
            time.sleep(1)
            slow = fork(40)
        assert slow["ms"] < 10_000, "a node that takes a moment slowly held up the fork"
        assert slow["films"] == first["films"][:40], "a node on a slow link changed the futures"
        while FILMS not in seen:
            assert time.time() < until, "the slow node never got to play"
            time.sleep(1)
            slow = fork(40)
        assert slow["ms"] < 10_000, "a node that answers slowly held up the fork"
        assert slow["films"] == first["films"][:40], "a node on a slow link changed the futures"
        if slow["winner"] is not None:
            send("take", {"future": slow["winner"]})
            settled()
        print("doom nodes: ok")
    finally:
        for game in games:
            game.kill()
        for node in nodes:
            node.kill()
