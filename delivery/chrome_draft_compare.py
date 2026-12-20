"""Serve the current Chrome draft comparison to the local browser once."""

import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Thread
import time
from zipfile import ZipFile

from chrome_draft import compare_package
from chrome_draft_evidence import finalize, write_record


PAGE = b'''<!doctype html><meta charset="utf-8">
<title>Launch Tower CRX comparison</title>
<form><label>Draft CRX <input type="file" required></label>
<button>Compare package</button></form><output role="status"></output>
<script>
document.querySelector("form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const result = document.querySelector("output");
    try {
        const response = await fetch("/", {
            method: "POST", headers: {"Content-Type": "application/octet-stream"},
            body: document.querySelector("input").files[0]
        });
        result.textContent = response.ok ? "Package matched" : "Package comparison failed";
    } catch {
        result.textContent = "Package comparison failed";
    }
});
</script>'''


AUDIT_PAGE = b'''<!doctype html><meta charset="utf-8">
<title>Launch Tower draft evidence</title>
<label>Audit JSON<textarea></textarea></label><button>Save evidence</button><output role="status"></output>
<script>
document.querySelector("button").onclick = async () => {
    const status = document.querySelector("output");
    try {
        const response = await fetch("/evidence", {
            method: "POST", headers: {"Content-Type": "application/json"},
            body: document.querySelector("textarea").value
        });
        status.textContent = response.ok ? "Evidence saved" : "Evidence failed";
    } catch { status.textContent = "Evidence failed"; }
};
</script>'''


class ComparisonHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *_args):
        pass

    def reply(self, status, content=b""):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'; "
                         "frame-ancestors 'none'; form-action 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(content)

    def local_page(self, path="/"):
        return self.path == path and self.headers.get("Host") == self.server.authority

    def do_GET(self):
        if self.local_page():
            self.reply(200, PAGE)
        elif self.local_page("/evidence") and self.server.audit:
            self.reply(200, AUDIT_PAGE)
        else:
            self.reply(404)

    def do_POST(self):
        audit = self.server.audit
        if self.headers.get("Origin") != "http://" + self.server.authority:
            self.reply(403)
            return
        if audit and self.local_page("/evidence") and self.headers.get("Content-Type") == "application/json":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 8192:
                    raise ValueError("invalid size")
                result = finalize(audit["record"], json.loads(self.rfile.read(size)))
                write_record(audit["path"], result)
            except (OSError, ValueError, TypeError, KeyError):
                self.reply(422)
                return
            self.server.finished = True
            self.reply(200)
            return
        if not (self.local_page() and not self.server.compared
                and self.headers.get("Content-Type") == "application/octet-stream"):
            self.reply(403)
            return
        self.server.compared = True
        self.server.finished = not audit
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= self.server.max_bytes:
                self.reply(413)
                return
            with tempfile.TemporaryFile() as downloaded:
                self.receive(downloaded, size)
                with open(self.server.archive, "rb") as archive:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: archive.read(1024 * 1024), b""):
                        digest.update(chunk)
                    if digest.hexdigest() != self.server.expected_digest:
                        raise ValueError("ZIP changed after preparation")
                    archive.seek(0)
                    compare_package(archive, downloaded)
                    if audit:
                        downloaded.seek(0)
                        crx = hashlib.sha256()
                        for chunk in iter(lambda: downloaded.read(1024 * 1024), b""):
                            crx.update(chunk)
                        audit["record"].update(crx_matched=True, crx_sha256=crx.hexdigest())
                        write_record(audit["path"], audit["record"])
        except (OSError, ValueError, TypeError, KeyError):
            self.reply(422)
            return
        self.reply(200)

    def receive(self, downloaded, remaining):
        deadline = time.monotonic() + 20
        while remaining:
            chunk = self.rfile.read1(min(remaining, 64 * 1024))
            if not chunk or time.monotonic() > deadline:
                raise ValueError("Incomplete CRX")
            downloaded.write(chunk)
            remaining -= len(chunk)


def start_comparison(package, audit=None, *, lifetime=300):
    """Serve a single comparison on an ephemeral loopback port."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(5)
        port = listener.getsockname()[1]
        path = Path(package["archive"])
        with ZipFile(path) as archive:
            expanded = sum(entry.file_size for entry in archive.infolist())
        settings = {
            "audit": audit, "lifetime": lifetime, "archive": str(path), "sha256": package["sha256"],
            "max_bytes": max(expanded, path.stat().st_size) + 8 * 1024 * 1024,
        }
        worker = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), str(listener.fileno())],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            pass_fds=(listener.fileno(),), start_new_session=True,
        )
        Thread(target=worker.wait, daemon=True).start()
        with worker.stdin:
            worker.stdin.write(json.dumps(settings).encode("utf-8"))
    return f"http://127.0.0.1:{port}/"


def serve_comparison(fd, settings):
    with HTTPServer(("127.0.0.1", 0), ComparisonHandler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = socket.socket(fileno=fd)
        server.authority = f"127.0.0.1:{server.socket.getsockname()[1]}"
        server.archive = settings["archive"]
        server.expected_digest = settings["sha256"]
        server.max_bytes = settings["max_bytes"]
        server.finished = False
        server.compared = False
        server.audit = settings.get("audit")
        server.timeout = 1
        deadline = time.monotonic() + settings.get("lifetime", 300)
        while not server.finished and time.monotonic() < deadline:
            server.handle_request()


if __name__ == "__main__":
    serve_comparison(int(sys.argv[1]), json.load(sys.stdin))
