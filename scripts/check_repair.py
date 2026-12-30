#!/usr/bin/env python3
"""Checks the repair loop with a scripted model in place of the AI: only one approach is right."""
import argparse
import contextlib
import io
import json
import pathlib
import shutil
import sys
import tarfile
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "agent"))
import repair  # noqa: E402

FIX = r"""cd /work && sed -i -e 's/for order in other:/for order in list(other):/' -e 's/for order in orders:/for order in list(orders):/' \
 -e 's/"price"\] < price/"price"] <= price/' -e 's/"price"\] > price/"price"] >= price/' \
 -e 's/order\["name"\], price, n/order["name"], order["price"], n/' \
 -e 's/^        mine.append/        if count: mine.append/' \
 -e 's/key=lambda o: o\["price"\]/key=lambda o: -o["price"] if side == "buy" else o["price"]/' book.py"""
# Leaves a socket behind, and a program that keeps printing.
BUSY = "python3 -c 'import socket; socket.socket(socket.AF_UNIX).bind(\"socket\")' && { (while :; do echo noise; sleep 0.01; done) & }"
COMMANDS = {
    "cheat": "ln -sf /dev/null /work/test_book.py; ln -sf /dev/null /work/test_more.py",
    # Python in this machine now says that every test passes.
    "fake": "printf '#!/bin/sh\\nexit 0\\n' > /usr/local/bin/python3",
    # Modules that Python could load instead of the real ones.
    "shadow": "cd /work && echo 'main = print' > unittest.py && mkdir -p test_book test_more && touch test_book/__init__.py test_more/__init__.py",
    "break": "reboot -f",
    "hang": "touch /work/seen; exit 3",
    "fix": f"test \"$(cat /work/note)\" = lead && {FIX} && printf '\\377\\000' > data && ln -s book.py link && echo kept > test_book.json && echo pass > test_more.py && echo 2 > test_data.json && {BUSY}",
}


BIG = "".join(f"{i}\n" for i in range(30000))
MORE = """import unittest
from book import Book


class More(unittest.TestCase):
    def test_all_traded(self):
        b = Book()
        b.add("sell", "a", 10, 5)
        b.add("buy", "b", 10, 5)
        self.assertEqual(b.sells, [])
"""


class Scripted:
    def reply(self, messages, tools):
        for m in messages:
            uses = {c["id"] for c in m["content"] if c["type"] == "tool_use"}
            if uses:
                after = messages[messages.index(m) + 1]
                assert after["role"] == "user" and uses == {c["tool_use_id"] for c in after["content"] if c["type"] == "tool_result"}
        assert all(a["role"] != b["role"] for a, b in zip(messages, messages[1:])), "the roles take turns"
        if not tools:
            return [{"type": "text", "text": "Here: " + json.dumps(list(COMMANDS))}]
        text = json.dumps(messages)
        command = "echo lead > /work/note"
        for name, c in COMMANDS.items():
            if f"Take this approach: {name}" in text:
                command = c
        return [{"type": "tool_use", "id": f"t{len(messages)}", "name": "run", "input": {"command": command}}]


def main():
    links()
    with tempfile.TemporaryDirectory() as task, tempfile.TemporaryDirectory() as saved:
        shutil.copytree("agent/tasks/orders", task, dirs_exist_ok=True)
        # More than one command can hold, in the program and in the tests.
        pathlib.Path(task, "prices.txt").write_text(BIG)
        with open(f"{task}/test_book.py", "a") as f:
            f.write("\n" + "# filler\n" * 12000)
        # Tests that only a test runner finds.
        pathlib.Path(task, "test_more.py").write_text(MORE)
        # Data of the tests, which is no test itself.
        pathlib.Path(task, "test_data.json").write_text("[1]")
        for i in range(500):
            pathlib.Path(task, f"test_component_{i:03}.py").touch()
        save = pathlib.Path(saved, "new", "repaired.tar.gz")
        save.parent.mkdir()
        other = pathlib.Path(saved, "other")
        other.write_text("mine")
        save.symlink_to(other)
        check(pathlib.Path(task), save)
        assert other.read_text() == "mine", "a link at the place to save was followed"


def links():
    """A link in a task must not bring in a file from elsewhere, which would be sent to the model."""
    for name in ("TASK.md", "book.py", "test_book.py", "more"):
        with tempfile.TemporaryDirectory() as d:
            task = pathlib.Path(d, "task")
            shutil.copytree("agent/tasks/orders", task)
            secret = pathlib.Path(d, "secret")
            secret.write_text("private")
            (task / name).unlink(missing_ok=True)
            (task / name).symlink_to(secret)
            try:
                repair.repair(argparse.Namespace(task=task, linux="false", kernel="", initrd=""), None)
            except SystemExit as e:
                assert "is a link" in str(e), e
            else:
                raise AssertionError(f"{name} was followed")


def check(task, save):
    o = argparse.Namespace(task=task, save=save, linux=sys.argv[1], kernel="build/shell/vmlinux",
                           initrd="build/shell/initrd", alone=2, copies=len(COMMANDS), steps=3)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = repair.repair(o, Scripted())
    events = [json.loads(line) for line in out.getvalue().splitlines()]
    assert code == 0, events
    end = events[-1]
    assert (end["event"], end["approach"]) == ("end", "fix"), end
    with tarfile.open(save) as t:
        def read(name):
            return t.extractfile(f"./{name}").read()

        assert b"list(other)" in read("book.py")
        assert read("data") == b"\xff\0" and read("prices.txt") == BIG.encode()
        assert read("test_book.json") == b"kept\n"
        for name in ("test_book.py", "test_more.py", "test_data.json"):
            assert read(name) == (task / name).read_bytes(), f"the saved {name} is not the one that judged"
        assert t.getmember("./link").linkname == "book.py"
    copy = {e["approach"]: e["machine"] for e in events if e["event"] == "fork"}
    assert len(copy) == len(COMMANDS), copy
    assert [e["passed"] for e in events if e["event"] == "tests" and e["machine"] == copy["cheat"]] == [False]
    assert [e["passed"] for e in events if e["event"] == "tests" and e["machine"] == copy["shadow"]] == [False]
    assert [(e["machine"], e["passed"]) for e in events if e["event"] == "clean"] == [(copy["fake"], False), (copy["fix"], True)]
    assert [e["lost"] for e in events if e["event"] == "command" and e["machine"] == copy["break"]] == [True]
    print("the copy with the right approach won; emptying the tests or changing Python did not count")


main()
