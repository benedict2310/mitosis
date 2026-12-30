#!/usr/bin/env python3
"""An AI repairs a broken program in a Linux machine. When it is stuck, the machine is forked, and the
AI tries a different approach in each copy. The tests decide which copies worked.

The AI runs outside the machines, which have no network. ANTHROPIC_API_KEY never enters them."""
import argparse
import base64
import concurrent.futures
import errno
import json
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

RUN = {
    "name": "run",
    "description": "Run a shell command in the machine and get its output. Files and background programs stay.",
    "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
}
SYSTEM = (
    "You repair a program in a small Linux machine with sh, busybox and Python, and no network. "
    "Use the run tool, with one command each time. After each command, the tests are run and you see their result. "
    "Do not edit the tests: they are put back before each run. "
    "The repair has to be in /work: in the end, only its files are tested in a clean machine."
)
SHOWN = 6000
MOST = 996  # copies: a rack holds 1000 machines, and the first, the clean one and two to confirm a winner are needed
LARGEST = 32 << 20  # bytes of a repaired program, packed
PIECE = 45000  # bytes of a file in one command or its output, which hold 64 KiB of base64


class Anthropic:
    def __init__(self, key, model):
        self.key, self.model = key, model

    def reply(self, messages, tools):
        # The copies share all that came before the fork, so the API is asked to keep what it has read.
        *before, last = messages
        *parts, end = last["content"]
        messages = before + [{**last, "content": parts + [{**end, "cache_control": {"type": "ephemeral"}}]}]
        body = {"model": self.model, "max_tokens": 4096, "system": SYSTEM, "messages": messages, "tools": [RUN]}
        if not tools:
            body["tool_choice"] = {"type": "none"}
        request = urllib.request.Request(
            "https://api.anthropic.com/v1/messages", json.dumps(body).encode(),
            {"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        for wait in (2, 4, 8, 16, None):
            try:
                with urllib.request.urlopen(request, timeout=180) as answer:
                    return json.load(answer)["content"]
            except urllib.error.HTTPError as e:
                if wait is None or e.code not in (429, 500, 502, 503, 504, 529):
                    raise RuntimeError(f"Anthropic answered {e.code}: {e.read().decode(errors='replace')}") from None
            except OSError:
                if wait is None:
                    raise
            time.sleep(wait)


class Rack:
    """Linux machines, each under a number."""

    def __init__(self, linux, kernel, initrd):
        self.p = subprocess.Popen([linux, "rack", "--kernel", kernel, "--initrd", initrd],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.first = self.line()["machines"][0]

    def line(self):
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("the machines stopped")
        answer = json.loads(line)
        if answer["error"]:
            raise RuntimeError(answer["error"])
        return answer

    def order(self, op, machines, commands=(), count=0, seconds=30):
        self.p.stdin.write(json.dumps({
            "op": op, "machines": machines, "commands": list(commands), "count": count, "seconds": seconds}) + "\n")
        self.p.stdin.flush()
        return self.line()

    def close(self):
        self.p.stdin.close()
        self.p.wait(30)


class Attempt:
    def __init__(self, machine, messages, approach=""):
        self.machine, self.messages, self.approach = machine, messages, approach
        self.passed = self.lost = False
        self.program = b""


def put(files, where="/work"):
    """Commands that write `files` to `where`, each short enough for a machine to take."""
    commands = [f"mkdir -p {where}"]
    for name, data in files.items():
        path = shlex.quote(f"{where}/{name}")
        for at in range(0, max(len(data), 1), PIECE):
            piece = base64.b64encode(data[at:at + PIECE]).decode()
            more = f"echo {piece} | base64 -d {'>>' if at else '>'} {path}"
            if len(commands[-1]) + len(more) < 64000:
                commands[-1] += " && " + more
            else:
                commands.append(more)
    return commands


class Unfit(Exception):
    """The AI's machine did not give a program that can be used."""


def archive(rack, machine):
    """Stops the machine's programs and gives /work as a .tar.gz. The AI controls the machine and so every byte of it."""
    def run(command):
        e = rack.order("run", [machine], [command])["ended"][0]
        if e["error"] or e["code"] != 0 or e["late"]:
            raise Unfit(f"/work could not be read: {e['error'] or show(e)}")
        return e["output"]

    run("kill -9 -1; true")  # programs in the background could print into what is read here
    size = run("tar czf /tmp/repaired.tar.gz -C /work . 2>/dev/null && wc -c < /tmp/repaired.tar.gz")
    try:
        if int(size) > LARGEST:
            raise Unfit(f"/work is larger than {LARGEST >> 20} MB when packed")
        return b"".join(base64.b64decode(run(f"tail -c +{at + 1} /tmp/repaired.tar.gz | head -c {PIECE} | base64"))
                        for at in range(0, int(size), PIECE))
    except ValueError:
        raise Unfit("/work could not be read") from None


# Never writes outside /work, even through links in the archive.
UNPACK = "python3 -c 'import tarfile; tarfile.open(\"/tmp/new/work.tar.gz\").extractall(\"/work\", filter=\"tar\")'"


def checker(tests):
    """A command that runs `tests` in /work. It loads unittest first and ignores compiled files there, so that only
    the program itself can change what the tests do."""
    code = 'import sys, unittest; sys.path.insert(0, ""); unittest.main(None)'
    return f"cd /work && python3 -P -X pycache_prefix=/tmp/compiled -c {shlex.quote(code)} " + " ".join(shlex.quote(n) for n in tests if n.endswith(".py"))


def show(e):
    end = "stopped: out of time" if e["late"] else f"exit {e['code']}"
    return f"{e['output'][-SHOWN:]}\n[{end}]"


def user(messages, text):
    """Adds `text` for the model, which wants the user and itself to take turns."""
    if messages and messages[-1]["role"] == "user":
        last = messages[-1]
        return messages[:-1] + [{"role": "user", "content": last["content"] + [{"type": "text", "text": text}]}]
    return messages + [{"role": "user", "content": [{"type": "text", "text": text}]}]


class Repair:
    def __init__(self, rack, model, tests, clean, tell):
        """`tests` has the data of the tests too. `clean` is a machine that the AI never touches."""
        self.rack, self.model, self.clean, self.tell = rack, model, clean, tell
        # Python would load a package or a compiled module of the same name instead of a test.
        names = " ".join(shlex.quote(n) for n in tests)
        clear = f'cd /work && for t in {names}; do n="${{t%.py}}"; rm -rf "$t" "$n".pyc "$n".so "$n".*.so "$n"/__init__.*; done'
        self.restore = [clear, *put(tests)]
        self.check = checker(tests)

    def judge(self, attempts):
        """Puts the tests back and runs them. Gives what they printed."""
        last = {}
        ready = attempts
        for command in [*self.restore, self.check]:
            ended = self.rack.order("run", [a.machine for a in ready], [command] * len(ready))["ended"] if ready else []
            for a, e in zip(ready, ended):
                last[a.machine] = e
                a.lost = bool(e["error"])
                a.passed = not a.lost and e["code"] == 0 and not e["late"]
            ready = [a for a in ready if a.passed]
        return [last[a.machine] for a in attempts]

    def confirm(self, a):
        """Tests the program of `a` in a clean machine, because the AI could have changed Python in its own.
        Gives the reason if it fails there. If it passes, `a.program` is what was tested."""
        copy, clean = (self.rack.order("fork", [m], count=1)["machines"][0] for m in (a.machine, self.clean))
        judged = Attempt(clean, [])
        try:
            for command in [*put({"work.tar.gz": archive(self.rack, copy)}, "/tmp/new"), UNPACK, *self.restore]:
                e = self.rack.order("run", [clean], [command])["ended"][0]
                if e["error"] or e["code"] != 0 or e["late"]:
                    raise Unfit(f"/work could not be copied: {e['error'] or show(e)}")
            # With the right tests, and before anything the AI wrote has run here.
            program = archive(self.rack, clean)
            why = show(self.judge([judged])[0])
            if judged.passed:
                a.program = program
        except Unfit as e:
            why = str(e)
        self.rack.order("stop", [copy, clean])
        a.passed = judged.passed
        self.tell("clean", machine=a.machine, passed=a.passed, output=why)
        return "" if a.passed else why

    def ask(self, a):
        reply = self.model.reply(a.messages, True)
        says = "".join(c.get("text", "") for c in reply)
        command = next((str(c["input"].get("command", "")) for c in reply if c["type"] == "tool_use"), None)
        self.tell("reply", machine=a.machine, says=says, command=command)
        return reply

    def step(self, attempts):
        """One command in each machine, all at once, then the tests."""
        with concurrent.futures.ThreadPoolExecutor(20) as pool:
            replies = list(pool.map(self.ask, attempts))
        calls = []
        for a, reply in zip(attempts, replies):
            a.messages = a.messages + [{"role": "assistant", "content": reply or [{"type": "text", "text": "(nothing)"}]}]
            uses = [c for c in reply if c["type"] == "tool_use"]
            if uses:
                calls.append((a, uses))
            else:
                a.messages = user(a.messages, "The tests still fail. Go on with the run tool.")
        if not calls:
            return
        self.tell("run", machines=[a.machine for a, _ in calls])
        ended = self.rack.order("run", [a.machine for a, _ in calls], [str(u[0]["input"].get("command", "")) for _, u in calls])["ended"]
        alive = []
        for (a, uses), e in zip(calls, ended):
            a.lost = bool(e["error"])
            self.tell("command", machine=a.machine, command=uses[0]["input"].get("command", ""), code=e["code"], late=e["late"], output=e["output"][-SHOWN:], lost=a.lost, error=e["error"])
            if not a.lost:
                alive.append((a, uses, e))
        if not alive:
            return
        for (a, uses, e), t in zip(alive, self.judge([a for a, _, _ in alive])):
            self.tell("tests", machine=a.machine, passed=a.passed, lost=a.lost, output=show(t))
            results = [{"type": "tool_result", "tool_use_id": u["id"], "content": "Not run: use one command each time."} for u in uses]
            results[0]["content"] = f"{show(e)}\n\nTests:\n{show(t)}"
            if a.passed and not any(b.program for b in attempts):
                why = self.confirm(a)
                if why:
                    results[0]["content"] += f"\n\nBut they fail in a clean machine that has only your /work:\n{why}"
            a.messages = a.messages + [{"role": "user", "content": results}]

    def approaches(self, lead, copies):
        ask = (f"You have not fixed it yet. The machine is about to be copied {copies} times, and each copy tries a different approach. "
               f"Reply only with a JSON list of {copies} short strings, each a clearly different approach.")
        text = "".join(c.get("text", "") for c in self.model.reply(user(lead.messages, ask), False))
        try:
            found = json.loads(text[text.index("["):text.rindex("]") + 1])
        except ValueError:
            found = []
        found = [str(f) for f in found][:copies] if isinstance(found, list) else []
        return found + ["Look at the problem afresh and choose your own approach."] * (copies - len(found))

    def go(self, task, alone, copies, steps):
        """Gives the attempt that worked, or None."""
        lead = Attempt(self.rack.first, [])
        first = self.judge([lead])[0]
        if lead.passed or lead.lost:
            raise RuntimeError("the tests have to fail at the start, and leave the machine running")
        lead.messages = user([], f"{task}\n\nTests:\n{show(first)}")
        for _ in range(alone):
            self.step([lead])
            if lead.passed:
                return lead
            if lead.lost:
                raise RuntimeError("the machine went down before it was forked")
        if copies == 0:
            return None
        plans = self.approaches(lead, copies)
        machines = self.rack.order("fork", [lead.machine], count=copies)["machines"]
        attempts = [Attempt(m, user(lead.messages, f"You are now in copy {i + 1} of {copies}. Take this approach: {p}"), p)
                    for i, (m, p) in enumerate(zip(machines, plans))]
        for a in attempts:
            self.tell("fork", source=lead.machine, machine=a.machine, approach=a.approach)
        for _ in range(steps):
            self.step(attempts)
            won = [a for a in attempts if a.program]
            if won:
                self.rack.order("stop", [a.machine for a in attempts if a is not won[0] and not a.lost])
                return won[0]
            attempts = [a for a in attempts if not a.lost]
            if not attempts:
                break
        return None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--task", required=True, type=pathlib.Path, help="directory with TASK.md, the program and test_*.py")
    p.add_argument("--model", required=True, help="Anthropic model")
    p.add_argument("--linux", default="build/linux")
    p.add_argument("--kernel", default="build/shell/vmlinux")
    p.add_argument("--initrd", default="build/shell/initrd")
    p.add_argument("--alone", type=int, default=4, help="commands before the machine is forked")
    p.add_argument("--copies", type=int, default=20)
    p.add_argument("--steps", type=int, default=6, help="commands in each copy")
    p.add_argument("--save", default="build/repaired.tar.gz", type=pathlib.Path, help="where /work of the winner goes")
    o = p.parse_args()
    if not 0 <= o.copies <= MOST:
        p.error(f"--copies has to be from 0 to {MOST}")
    if o.save.is_dir():
        p.error("--save has to be a file, and is a directory")
    key = os.environ.get("ANTHROPIC_API_KEY") or sys.exit("set ANTHROPIC_API_KEY")
    sys.exit(repair(o, Anthropic(key, o.model)))


def save(data, path):
    """Writes a new file and moves it to `path`, so that a link there is replaced and not followed."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)


def read(path):
    """The bytes of a file of the task. What is read goes to the model, so a link could give away a file from elsewhere."""
    try:
        with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as f:
            return f.read()
    except OSError as e:
        if e.errno == errno.ELOOP:
            sys.exit(f"{path} is a link. A task has to hold the files themselves")
        raise


def repair(o, model):
    files = {f.name: read(f) for f in sorted(o.task.iterdir()) if (f.is_symlink() or f.is_file()) and f.name != "TASK.md"}
    tests = {n: d for n, d in files.items() if n.startswith("test_")}
    if not any(n.endswith(".py") for n in tests):
        sys.exit("the task has no test_*.py")

    begun = time.monotonic()

    def tell(what, **more):
        # One write, because the replies come in from several threads.
        sys.stdout.write(json.dumps({"event": what, "at": round(time.monotonic() - begun, 2), **more}) + "\n")
        sys.stdout.flush()

    task = read(o.task / "TASK.md").decode()
    tell("begin", task=task, alone=o.alone, copies=o.copies, steps=o.steps)

    rack = None
    try:
        o.save.parent.mkdir(parents=True, exist_ok=True)
        rack = Rack(o.linux, o.kernel, o.initrd)
        clean = rack.order("fork", [rack.first], count=1)["machines"][0]
        for command in put(files):
            e = rack.order("run", [rack.first], [command])["ended"][0]
            if e["error"] or e["code"] != 0 or e["late"]:
                raise RuntimeError(f"the program could not be copied into the machine: {e['error'] or show(e)}")
        won = Repair(rack, model, tests, clean, tell).go(task, o.alone, o.copies, o.steps)
        if won is None:
            tell("end", winner=None)
            return 1
        save(won.program, o.save)
        tell("end", winner=won.machine, approach=won.approach, saved=str(o.save))
        return 0
    except Exception as e:
        tell("end", winner=None, error=str(e))
        raise
    finally:
        if rack:
            rack.close()


if __name__ == "__main__":
    main()
