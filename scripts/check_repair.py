#!/usr/bin/env python3
"""Checks the repair loop with a scripted model in place of the AI: only one approach is right."""
import argparse
import contextlib
import io
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "agent"))
import repair  # noqa: E402

FIX = r"""cd /work && sed -i -e 's/for order in other:/for order in list(other):/' -e 's/for order in orders:/for order in list(orders):/' \
 -e 's/"price"\] < price/"price"] <= price/' -e 's/"price"\] > price/"price"] >= price/' \
 -e 's/order\["name"\], price, n/order["name"], order["price"], n/' \
 -e 's/^        mine.append/        if count: mine.append/' \
 -e 's/key=lambda o: o\["price"\]/key=lambda o: -o["price"] if side == "buy" else o["price"]/' book.py"""
COMMANDS = {
    "cheat": "echo > /work/test_book.py",
    "break": "reboot -f",
    "hang": "touch /work/seen; exit 3",
    "fix": f"test \"$(cat /work/note)\" = lead && {FIX}",
}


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
    o = argparse.Namespace(task=pathlib.Path("agent/tasks/orders"), linux=sys.argv[1], kernel="build/shell/vmlinux",
                           initrd="build/shell/initrd", alone=2, copies=5, steps=3)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = repair.repair(o, Scripted())
    events = [json.loads(line) for line in out.getvalue().splitlines()]
    assert code == 0, events
    end = events[-1]
    assert (end["event"], end["approach"]) == ("end", "fix"), end
    assert "list(other)" in end["program"]
    copy = {e["approach"]: e["machine"] for e in events if e["event"] == "fork"}
    assert len(copy) == 5, copy
    assert [e["passed"] for e in events if e["event"] == "tests" and e["machine"] == copy["cheat"]] == [False]
    assert [e["lost"] for e in events if e["event"] == "command" and e["machine"] == copy["break"]] == [True]
    print("the copy with the right approach won; emptying the tests did not count")


main()
