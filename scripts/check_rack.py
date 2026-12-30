#!/usr/bin/env python3
"""Forks a Linux machine again and again by JSON orders, and checks that each copy keeps its own state."""
import json
import subprocess
import sys
import time


class Rack:
    def __init__(self, linux):
        self.p = subprocess.Popen(
            [linux, "rack", "--kernel", "build/shell/vmlinux", "--initrd", "build/shell/initrd"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.first = self.line()["machines"][0]

    def line(self):
        return json.loads(self.p.stdout.readline())

    def order(self, op, machines, commands=(), count=0, seconds=20):
        order = {"op": op, "machines": machines, "commands": list(commands), "count": count, "seconds": seconds}
        self.p.stdin.write(json.dumps(order) + "\n")
        self.p.stdin.flush()
        return self.line()

    def run(self, machines, commands):
        return [(e["code"], e["output"], e["error"]) for e in self.order("run", machines, commands)["ended"]]


def main():
    rack = Rack(sys.argv[1])
    assert rack.run([rack.first], ["echo start > f"]) == [(0, "", "")]
    copies = rack.order("fork", [rack.first], count=20)["machines"]
    assert len(set(copies)) == 20

    rack.run(copies, [f"echo {c} >> f" for c in copies])
    # In the reverse order, so that an answer in the wrong place shows.
    back = copies[::-1]
    assert rack.run(back, ["cat f"] * 20) == [(0, f"start\n{c}\n", "") for c in back]

    ended = rack.run(copies[:3], ["reboot -f", "exit 3", "cat f"])
    assert ended == [(0, "", "the machine shut down"), (3, "", ""), (0, f"start\n{copies[2]}\n", "")], ended
    assert rack.order("run", [copies[0]], ["true"])["error"] == f"there is no machine {copies[0]}"

    again = rack.order("fork", [copies[2]], count=2)["machines"]
    rack.order("stop", copies[1:])
    assert rack.run(again, ["cat f"] * 2) == [(0, f"start\n{copies[2]}\n", "")] * 2
    assert rack.run([rack.first], ["cat f"]) == [(0, "start\n", "")]

    # A command that is too long is not run, and its machine goes on.
    assert rack.run([again[0]], ["#" * 70000]) == [(126, "the command is longer than 64 kB", "")]
    assert rack.run([again[0]], ["cat f"]) == [(0, f"start\n{copies[2]}\n", "")]

    # A machine that has waited goes on as if it had not, even with a busy program in the background.
    rack.run([again[0]], ["(while :; do :; done) & date +%s > at"])
    waited = rack.order("fork", [again[0]], count=1)["machines"] + [again[0]]
    time.sleep(15)
    ended = rack.order("run", waited, ["echo $(($(date +%s) - $(cat at)))"] * 2, seconds=2)["ended"]
    assert all(not e["error"] and int(e["output"]) < 5 for e in ended), ended

    for bad in (("run", [again[0]] * 2, ["true"] * 2), ("run", [again[0]], []), ("dance", [])):
        assert rack.order(*bad)["error"], bad
    rack.p.stdin.close()
    assert rack.p.wait(20) == 0
    print("every copy kept its own state, however often it was forked")


main()
