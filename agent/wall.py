#!/usr/bin/env python3
"""Shows a run of agent/repair.py in the browser, while it goes on or afterwards."""
import argparse
import http.server
import pathlib
import time
import urllib.parse

PAGE = pathlib.Path(__file__).with_name("wall.html")
MOST = 1 << 20  # bytes of the run in one answer


class Wall(http.server.BaseHTTPRequestHandler):
    run: pathlib.Path
    names: set[str]

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        # Another site could give its own name this address, to read the run in the user's browser.
        name = self.headers.get("Host", "").rsplit(":", 1)[0].lower()
        if name not in self.names:
            self.answer(403, "text/plain", b"this name is not allowed: see --name\n")
        elif url.path == "/":
            self.answer(200, "text/html; charset=utf-8", PAGE.read_bytes())
        elif url.path == "/run":
            at = urllib.parse.parse_qs(url.query).get("from", ["0"])[0]
            if at.isdecimal() and len(at) < 16:
                self.answer(200, "application/x-ndjson", self.lines(int(at)))
            else:
                self.answer(400, "text/plain", b"from has to be a number\n")
        else:
            self.answer(404, "text/plain", b"not found\n")

    def lines(self, at):
        """The whole lines of the run from byte `at` on."""
        try:
            with self.run.open("rb") as f:
                f.seek(at)
                data = f.read(MOST)
                if b"\n" not in data:
                    data += f.readline()
        except FileNotFoundError:
            return b""
        return data[:data.rfind(b"\n") + 1]

    def age(self):
        """Seconds since the last event of the run."""
        try:
            return max(0, round(time.time() - self.run.stat().st_mtime, 2))
        except FileNotFoundError:
            return 0

    def answer(self, code, kind, body):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Age", str(self.age()))
        self.send_header("X-Content-Type-Options", "nosniff")
        # What the AI and its machines print is shown as text only. This is a second line of defence.
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=pathlib.Path, help="file with what agent/repair.py printed. It may still grow, or not be there yet")
    p.add_argument("--port", type=int, default=7080)
    p.add_argument("--name", action="append", default=[], help="another host name that the wall is reached under, such as a proxy's")
    o = p.parse_args()
    Wall.run = o.run
    Wall.names = {"127.0.0.1", "localhost", *(n.lower() for n in o.name)}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", o.port), Wall)
    print(f"http://127.0.0.1:{server.server_port}/ shows the run, and /?replay=10 plays it again at 10 times the speed", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
