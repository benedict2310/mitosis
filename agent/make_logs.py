#!/usr/bin/env python3
"""Makes the log files in agent/tasks/logs. This is the answer to that task, so the AI does not get it."""
import hashlib
import json
import pathlib
import random


def varint(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    return bytes(out + bytes([n]))


def signed(n):
    return varint(n * 2 if n >= 0 else -n * 2 - 1)


def crc(data):
    c = 0xFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c << 1 ^ 0x2F if c & 128 else c << 1) & 255
    return c


def pack(rows, seed):
    """Version 2. `rows` have a time, a channel, a value in tenths and whether it is doubtful."""
    body = bytearray(varint(len(rows)))
    time = step = 0
    seen = {}
    for at, channel, value, doubtful in rows:
        body += signed(at - time - step)
        time, step = at, at - time
        last, before = seen.get(channel, (0, 0))
        body.append(channel << 1 | doubtful)
        body += signed(value - 2 * last + before)
        seen[channel] = value, last
    key = seed
    for i in range(len(body)):
        body[i] ^= key
        key = key * 5 + 17 & 255
    data = b"WL\2" + bytes([seed]) + body
    return data + bytes([crc(data)])


def rows(r, count):
    at = r.randrange(1_600_000_000, 1_700_000_000)
    values = [r.randrange(-200, 900) for _ in range(4)]
    out = []
    for _ in range(count):
        at += 60 + r.choice([0, 0, 0, 1, -1, r.randrange(400)])
        c = r.randrange(4)
        values[c] += r.randrange(-9, 10)
        out.append((at, c, values[c], r.random() < 0.1))
    return out


def text(rows):
    return "".join(f"{at},{c},{v / 10:.1f},{'?' if d else ''}\n" for at, c, v, d in rows)


def main():
    here = pathlib.Path(__file__).parent / "tasks/logs"
    # Named like tests, so that agent/repair.py puts them back before it runs the tests.
    r = random.Random(2)
    sums = {}
    for name, count in (("a", 12), ("b", 60), ("c", 300), ("d", 900), ("e", 2000)):
        made = rows(r, count)
        (here / f"test_{name}.log").write_bytes(pack(made, r.randrange(256)))
        if name in "ab":
            (here / f"test_{name}.csv").write_text(text(made))
        else:
            sums[name] = hashlib.sha256(text(made).encode()).hexdigest()
    old = "".join(f"{at} {c} {v}{' ?' if d else ''}\n" for at, c, v, d in rows(r, 5))
    (here / "test_old.log").write_text("WL1\n" + old)
    print(json.dumps(sums, indent=4))


if __name__ == "__main__":
    main()
