"""The release-page requests against a small HTTP server on 127.0.0.1."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from plasma_assist.adapters import github

FILES = {"/download/asset.bin": b"x" * 200_000, "/releases/tag/v1.2.3": b"<html>release</html>"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/releases/latest":
            self.send_response(302)
            self.send_header("Location", "/releases/tag/v1.2.3")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = FILES.get(self.path)
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_headers()
        self.wfile.write(body or b"")


@pytest.fixture(scope="module")
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_latest_follows_the_redirect(server):
    assert github.latest(f"{server}/releases/latest") == f"{server}/releases/tag/v1.2.3"


def test_latest_of_a_missing_page(server):
    with pytest.raises(OSError):
        github.latest(f"{server}/nothing")


def test_fetch(server, tmp_path):
    github.fetch(f"{server}/download/asset.bin", tmp_path / "asset.bin")
    assert (tmp_path / "asset.bin").read_bytes() == FILES["/download/asset.bin"]


def test_fetch_of_a_missing_file(server, tmp_path):
    with pytest.raises(OSError):
        github.fetch(f"{server}/download/missing", tmp_path / "missing")


def test_fetch_refuses_a_file_that_is_too_large(server, tmp_path, monkeypatch):
    monkeypatch.setattr(github, "LARGEST", 100_000)
    with pytest.raises(OSError, match="larger than 100000 bytes"):
        github.fetch(f"{server}/download/asset.bin", tmp_path / "asset.bin")
