"""What the services log while they start reaches the log."""

import os
import subprocess
import sys

_SERVER = """
from fastapi.testclient import TestClient
from edb.api.app import create_app
with TestClient(create_app()):
    pass
"""


def test_the_created_admin_is_logged(tmp_path):
    # In a process of its own: pytest has already set up logging in this one.
    env = {
        **os.environ,
        "EDB_DB_PATH": str(tmp_path / "edb.db"),
        "EDB_JWT_SECRET": "test-secret-key-minimum-32-bytes-ok!",
        "EDB_ENCRYPTION_KEY": "test",
        "EDB_CREATE_ADMIN": "true",
        "EDB_ADMIN_USERNAME": "admin",
        "EDB_ADMIN_PASSWORD": "Admin@12345678!",
        "EDB_LOG_LEVEL": "INFO",
    }
    run = subprocess.run(
        [sys.executable, "-c", _SERVER], env=env, capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr
    assert "INFO:edb.auth.users:Admin user 'admin' created." in run.stderr
