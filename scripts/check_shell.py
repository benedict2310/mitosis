#!/usr/bin/env python3
"""Forks a Linux machine with a running server, and checks what a different command does in each copy."""
import re
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

SETUP = """
set -e
cat > count.py <<'END'
import socketserver
count = 0
class Add(socketserver.StreamRequestHandler):
    def handle(self):
        global count
        count += int(self.rfile.readline())
        self.wfile.write(b"%d\\n" % count)
with socketserver.TCPServer(("127.0.0.1", 9000), Add) as server:
    print("ready", flush=True)
    server.serve_forever()
END
ip link set lo up
python3 count.py > /tmp/log 2>&1 &
until grep -q ready /tmp/log; do sleep 0.05; done
echo 5 | nc 127.0.0.1 9000
echo before > file
python3 -c 'import os; os.set_blocking(1, False)'  # as some programs do, but the copies must not notice
"""

# A command, and what is printed for it.
COPIES = [
    ("echo 1 | nc 127.0.0.1 9000", r"exit 0: 6"),
    ("echo 10 | nc 127.0.0.1 9000; echo after > file", r"exit 0: 15"),
    ("cat file; echo 0 | nc 127.0.0.1 9000", r"exit 0: before\n5"),
    ("echo no >&2; exit 3", r"exit 3: no"),
    ("echo started; sleep 60", r"took too long: started"),
    ("kill -9 $$", r"exit 137: "),
    ("sleep 60 & echo left", r"exit 0: left"),
    ("seq 1 100000 | tail -c 70000; echo end", r"exit 0: [\d\n]{65000,65536}\nend"),
    # More than fits in the machine's memory.
    ("yes | head -c 150000000; echo end", r"exit 0: [y\n]{65000,65536}\nend"),
    ("head -c 20000000 /dev/zero > big && wc -c < big", "exit 0: 20000000"),
    ("(while :; do echo on; done) & sleep 0.5; echo left", r"exit 0: [\s\S]*"),
    ("printf '  a\\n b\\n'", r"exit 0:   a\n b"),
    ("reboot -f", r"the machine shut down"),
]


def run(linux, setup, commands, files=None):
    with tempfile.TemporaryDirectory() as made:
        Path(made, "setup").write_text(setup)
        Path(made, "each").write_text("\n".join(commands) + "\n")
        return subprocess.run(
            [linux, "try", "--kernel", "build/shell/vmlinux", "--initrd", "build/shell/initrd",
             "--setup", f"{made}/setup", "--each", f"{made}/each", "--seconds", "20"],
            capture_output=True, text=True, timeout=180,
            preexec_fn=files and (lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (files, files))))


def main():
    linux = sys.argv[1]
    done = run(linux, SETUP, [command for command, _ in COPIES])
    parts = re.split(r"^(\d+) (?=exit |took |the machine )", done.stdout, flags=re.M)
    ends = {int(n): text for n, text in zip(parts[1::2], parts[2::2])}
    bad = done.returncode != 0
    for i, (command, expected) in enumerate(COPIES):
        end = re.sub(r"\n\d+ of \d+ commands worked.*", "", ends.get(i, "nothing"), flags=re.S).removesuffix("\n")
        if not re.fullmatch(expected, end):
            bad = True
            print(f"{command!r}: expected {expected!r}, got {end[-300:]!r}")
    if not re.search(r"^9 of 13 commands worked", done.stdout, flags=re.M):
        bad = True
    if "0 exit 0: hi" not in run(linux, "umount /proc", ["echo hi"]).stdout:
        bad = True
        print("a machine without /proc lost its output")
    if run(linux, "exit 4", ["true"]).returncode != 1 or run(linux, "reboot -f", ["true"]).returncode != 1 or \
            run(linux, "true", ["false"]).returncode != 1:
        bad = True
        print("a failed setup, or no command that worked, has to exit with 1")
    if run(linux, "true", ["false", "true"], files=8).returncode != 2:
        bad = True
        print("copies that could not start have to exit with 2")
    if bad:
        sys.exit(f"exit {done.returncode}\n{done.stdout[-1500:]}\n{done.stderr[-1500:]}")
    print("each copy went on from the same moment, and none disturbed another")


main()
