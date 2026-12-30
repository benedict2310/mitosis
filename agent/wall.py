#!/usr/bin/env python3
"""Shows a run of agent/repair.py in the browser, while it goes on or afterwards."""
import argparse
import contextlib
import http.server
import pathlib
import secrets
import socket
import sys
import threading
import time
import urllib.parse

PAGE = pathlib.Path(__file__).with_name("wall.html")
MOST = 1 << 20  # bytes of the run in one answer, and so of one event. Those of agent/repair.py are far smaller
CALLERS = 64  # connections at once. The page needs one


class Server(http.server.ThreadingHTTPServer):
    """Closes the oldest connection when there are too many, so that callers who never finish cannot keep others out."""
    request_queue_size = 128  # with the usual 5, a crowd makes others wait seconds to connect

    def __init__(self, *args):
        self.callers, self.lock = {}, threading.Lock()  # oldest first
        super().__init__(*args)

    def process_request(self, request, address):
        with self.lock:
            if len(self.callers) >= CALLERS:
                oldest = next(iter(self.callers))
                del self.callers[oldest]
                with contextlib.suppress(OSError):  # it may have left already
                    oldest.shutdown(socket.SHUT_RDWR)
            self.callers[request] = True
        super().process_request(request, address)

    def shutdown_request(self, request):
        with self.lock:
            self.callers.pop(request, None)
        super().shutdown_request(request)

    def handle_error(self, request, address):
        if not isinstance(sys.exception(), ConnectionError):  # callers may leave at any time
            super().handle_error(request, address)


class Wall(http.server.BaseHTTPRequestHandler):
    timeout = 10  # seconds without a byte from the caller
    run: pathlib.Path
    # Part of every address. Without it, other accounts on this computer and other sites in the browser could read the run.
    key: str

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        key, slash, page = url.path[1:].partition("/")
        if not secrets.compare_digest(key.encode(), self.key.encode()):
            self.answer(403, "text/plain", b"open the whole link that wall.py printed\n")
        elif not slash:
            # The page finds the run by an address relative to its own.
            self.answer(308, "text/plain", b"", {"Location": f"/{key}/" + (url.query and "?" + url.query)})
        elif page == "":
            self.answer(200, "text/html; charset=utf-8", PAGE.read_bytes())
        elif page == "run":
            at = urllib.parse.parse_qs(url.query).get("from", ["0"])[0]
            if not (at.isdecimal() and len(at) < 16):
                self.answer(400, "text/plain", b"from has to be a number\n")
            elif (lines := self.lines(int(at))) is None:
                self.answer(413, "text/plain", b"an event of the run is too long to show\n")
            else:
                self.answer(200, "application/x-ndjson", lines, {"X-Age": str(self.age())})
        else:
            self.answer(404, "text/plain", b"not found\n")

    def lines(self, at):
        """The whole lines of the run from byte `at` on, or None if the first is too long."""
        try:
            with self.run.open("rb") as f:
                f.seek(at)
                data = f.read(MOST)
        except FileNotFoundError:
            return b""
        if len(data) == MOST and b"\n" not in data:
            return None
        return data[:data.rfind(b"\n") + 1]

    def age(self):
        """Seconds since the last event of the run."""
        try:
            return max(0, round(time.time() - self.run.stat().st_mtime, 2))
        except FileNotFoundError:
            return 0

    def answer(self, code, kind, body, more={}):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in more.items():
            self.send_header(name, value)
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
    o = p.parse_args()
    Wall.run = o.run
    Wall.key = secrets.token_urlsafe(16)
    server = Server(("127.0.0.1", o.port), Wall)
    print(f"http://127.0.0.1:{server.server_port}/{Wall.key}/ shows the run. With ?replay=10 at the end, it plays again at 10 times the speed", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
