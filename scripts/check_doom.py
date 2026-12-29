#!/usr/bin/env python3
"""Plays the Doom multiverse through the page's own requests: play until death, go back, fork, and
carry on from a future that lived. Usage: check_doom.py path/to/linux"""
import json
import re
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request

COUNT, TILE, PICTURE = 200, 4768, 64768
FORWARD, LEFT, FIRE = 1, 4, 64

game = subprocess.Popen(
    [sys.argv[1], "--kernel", "build/doom/vmlinux", "--initrd", "build/doom/initrd", "--listen", "127.0.0.1:7161"],
    stdout=subprocess.PIPE, text=True)
try:
    for line in game.stdout:
        if found := re.match(r"open (.*)#(.*)$", line):
            url, secret = found.groups()
            break
    else:
        sys.exit("the game did not start")

    def send(what, body, token=secret):
        request = urllib.request.Request(f"{url}api/{what}", json.dumps(body).encode(), {"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.read()

    def play(keys=0, running=False, after=0):
        answer = send("play", {"keys": keys, "running": running, "after": after})
        size = struct.unpack_from("<I", answer)[0]
        return json.loads(answer[4:4 + size]), answer[4 + size:]

    def settled():
        until = time.time() + 60
        while (state := play()[0])["phase"] != "playing":
            assert time.time() < until, "the game is stuck"
            time.sleep(0.02)
        assert not state["error"], state["error"]
        return state

    try:
        send("play", {"keys": 0, "running": True, "after": 0}, "wrong")
        sys.exit("a wrong secret was accepted")
    except urllib.error.HTTPError as e:
        assert e.code == 401

    begin = settled()
    start, frames = time.time(), begin["played"]
    # Runs into the first rooms, turning now and then, until something kills the player.
    while not (state := play(FORWARD | (LEFT if int(time.time()) % 3 == 0 else 0), True)[0])["dead"]:
        assert time.time() - start < 240, "the player never died"
        time.sleep(0.01)
    speed = (state["played"] - frames) / (time.time() - start)
    assert 30 < speed < 36, f"the game ran at {speed:.1f} frames a second"
    print(f"died after {state['played']} frames, at {speed:.1f} frames a second")

    for back in (70, 105, 175, 350):
        begun = time.time()
        send("fork", {"back": back, "count": COUNT})
        id = settled()["reel"]
        reel = json.loads(send("reel", {"id": id}))
        assert len(reel["films"]) == COUNT
        lived = [f for f in reel["films"] if f["lived"]]
        print(f"{back} frames back: {len(lived)} of {COUNT} lived, {reel['ms']} ms, {time.time() - begun:.1f} s in all")
        for step in (0, 10):
            tiles = send("tiles", {"id": id, "step": step})
            longer = sum(1 for f in reel["films"] if f["frames"] > step * reel["step"])
            assert len(tiles) % (TILE + 4) == 0 and len(tiles) // (TILE + 4) >= longer
        if lived:
            break
    else:
        sys.exit("nobody lived")

    best = next(f for f in reel["films"] if f["future"] == reel["winner"])
    dead = next((f for f in reel["films"] if not f["lived"]), None)
    if dead:
        send("take", {"future": dead["future"]})
        while (refused := play()[0])["phase"] != "playing":
            time.sleep(0.02)
        assert refused["error"] == "no such living future"
    send("take", {"future": best["future"]})
    after, picture = (settled(), play()[1])
    assert (after["health"], after["kills"], after["dead"]) == (best["health"], best["kills"], False)
    assert after["played"] == state["played"] - reel["back"] + best["frames"] and len(picture) == PICTURE
    play(FIRE, True)
    time.sleep(0.3)
    assert play()[0]["played"] > after["played"]
    send("restart", {})
    assert settled()["played"] == 0
    print("doom: ok")
finally:
    game.kill()
