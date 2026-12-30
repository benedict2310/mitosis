"""Reads the log files of a weather station. Each line of the text is: time, channel, value, and ? if it is doubtful."""


def read(data):
    if data[:4] == b"WL1\n":
        return old(data[4:].decode())
    raise ValueError("this version is not known")


def old(text):
    out = []
    for line in text.splitlines():
        at, channel, value, *doubtful = line.split()
        out.append(f"{at},{channel},{int(value) / 10:.1f},{'?' if doubtful else ''}\n")
    return "".join(out)
