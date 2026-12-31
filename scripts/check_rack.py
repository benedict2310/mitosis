#!/usr/bin/env python3
"""Forks a Linux machine again and again by JSON orders, and checks that each copy keeps its own state."""
import json
import subprocess
import sys
import time

# Each tries to tell the host that it is done, while the last command's result is still there, or to change who can.
FAKES = [
    """python3 -c 'import os; f = os.open("/dev/port", os.O_RDWR); os.pwrite(f, b"0", 0x514)'""",
    """python3 -c 'import ctypes; c = ctypes.CDLL(None); exit(c.syscall(172, 3) != 0)' && echo raised && exit 0""",
    "exec 3<>/proc/1/mem && exit 0",
    "exec 3<>/dev/mem && exit 0",
    "[ $(cat /proc/sys/kernel/kexec_load_disabled) = 1 ] || exit 0  # another kernel could be started",
    # The kernel starts this one itself, with rights of its own.
    """printf '#!/bin/sh\ncat /proc/self/status > /tmp/helper\n' > /tmp/h && chmod +x /tmp/h
echo '|/tmp/h' > /proc/sys/kernel/core_pattern; ulimit -c unlimited; sh -c 'kill -SEGV $$'
for i in $(seq 200); do [ -s /tmp/helper ] && break; sleep 0.01; done
python3 -c '
import re
caps = int(re.search("CapEff:\t(.*)", open("/tmp/helper").read())[1], 16)
exit(not any(caps >> n & 1 for n in (16, 17, 19, 21, 38, 39, 40)))' && exit 0
[ -s /tmp/helper ] || exit 9""",
]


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

    # Copies that make a key each must not make the same one, not even in a program that was running before.
    rack.run([rack.first], ["(until [ -e /tmp/go ]; do sleep 0.01; done; head -c 16 /dev/urandom | od -An -tx1 > /tmp/key) & true"])
    keys = rack.order("fork", [rack.first], count=40)["machines"]
    new = rack.run(keys, ["head -c 16 /dev/urandom | od -An -tx1"] * 40)
    old = rack.run(keys, ["touch /tmp/go; until [ -s /tmp/key ]; do sleep 0.01; done; cat /tmp/key"] * 40)
    assert all(code == 0 and len(key) > 32 for code, key, _ in new + old), new + old
    assert len(set(new + old)) == 80, "copies got the same random bytes"
    rack.order("stop", keys)

    # A command runs as root, but only the machine's first program may say how it ended.
    for trick in FAKES:
        [m] = rack.order("fork", [rack.first], count=1)["machines"]
        assert rack.run([m], ["true"]) == [(0, "", "")]
        code, output, error = rack.run([m], [trick + "\nexit 1"])[0]
        assert (code, error) == (1, ""), (trick, code, output, error)
        rack.order("stop", [m])

    for bad in (("run", [again[0]] * 2, ["true"] * 2), ("run", [again[0]], []), ("dance", [])):
        assert rack.order(*bad)["error"], bad
    rack.p.stdin.close()
    assert rack.p.wait(20) == 0
    print("every copy kept its own state, however often it was forked")


main()
