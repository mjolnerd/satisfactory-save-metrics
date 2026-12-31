"""Development only: rereads the newest save every 10 seconds and serves the
metrics on port 9878. Used by compose.yml.

Usage: python3 dev/reader.py <saves directory> [parser directory]
"""
import http.server
import pathlib
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = pathlib.Path(tempfile.mkdtemp(), "metrics.prom")


class Metrics(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = OUT.read_bytes() if OUT.exists() else b""
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main():
    saves = sys.argv[1]
    parser = sys.argv[2] if len(sys.argv) > 2 else str(ROOT / "sat_sav_parse")
    subprocess.run([sys.executable, ROOT / "fetch_parser.py", parser], check=True)
    threading.Thread(target=http.server.ThreadingHTTPServer(("", 9878), Metrics).serve_forever, daemon=True).start()
    while True:
        # A new process each time, so changes to the script are picked up.
        subprocess.run([sys.executable, ROOT / "satisfactory_factory.py", "--saves", saves, "--parser", parser, "--out", OUT])
        time.sleep(10)


if __name__ == "__main__":
    main()
