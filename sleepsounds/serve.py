"""Tiny LAN web server for the reports folder (with HTTP Range support so audio can seek on iPhones)."""
from __future__ import annotations

import os
import re
import socket
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .util import lan_ip, log


class RangeHandler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
                      ".json": "application/json", ".html": "text/html; charset=utf-8"}

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def end_headers(self):
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_GET(self):
        rng = self.headers.get("Range")
        path = self.translate_path(self.path)
        m = re.match(r"bytes=(\d*)-(\d*)$", rng or "")
        if not (m and os.path.isfile(path)):
            return super().do_GET()
        size = os.path.getsize(path)
        a, b = m.groups()
        if a == "" and b == "":
            return super().do_GET()
        if a == "":                       # suffix range: last N bytes
            start, end = max(0, size - int(b)), size - 1
        else:
            start, end = int(a), (int(b) if b else size - 1)
        end = min(end, size - 1)
        if start > end or start >= size:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.end_headers()
            return
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    buf = f.read(min(65536, left))
                    if not buf:
                        break
                    self.wfile.write(buf)
                    left -= len(buf)
        except (BrokenPipeError, ConnectionResetError):
            pass


def make_server(reports_dir: Path, port: int = 8080, bind: str = "0.0.0.0") -> ThreadingHTTPServer:
    reports_dir.mkdir(parents=True, exist_ok=True)
    if not (reports_dir / "index.html").exists():
        from .report import write_index
        write_index(reports_dir)
    handler = partial(RangeHandler, directory=str(reports_dir))
    return ThreadingHTTPServer((bind, port), handler)


def serve(reports_dir: Path, port: int = 8080, bind: str = "0.0.0.0"):
    srv = make_server(reports_dir, port, bind)
    ip = lan_ip()
    log(f"serving {reports_dir}")
    print(f"\nOpen on your phone (same Wi-Fi/LAN):  http://{ip}:{port}/")
    print(f"or:                                   http://{socket.gethostname()}.local:{port}/\n", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
