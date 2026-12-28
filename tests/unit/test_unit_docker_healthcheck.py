"""The image's health check command succeeds only when /health answers 200."""

import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

DOCKERFILE = Path(__file__).parents[2] / "Dockerfile"


def check(port):
    line = re.search(r"^HEALTHCHECK .* CMD (\[.*\])$", DOCKERFILE.read_text("utf-8"), re.M)
    assert line is not None
    program, *arguments = json.loads(line[1])
    assert program == "python"
    env = {**os.environ, "EDB_API_PORT": str(port)}
    return subprocess.run([sys.executable, *arguments], env=env, capture_output=True, check=False)


@pytest.mark.parametrize(("status", "healthy"), [(200, True), (503, False)])
def test_the_check_follows_the_status(status, healthy):
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(status)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert (check(server.server_port).returncode == 0) is healthy
    finally:
        server.shutdown()
        server.server_close()
    assert asked == ["/health"]
    assert check(server.server_port).returncode != 0  # nothing listens any more
