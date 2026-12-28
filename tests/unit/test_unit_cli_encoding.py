"""The CLI works when its output cannot encode an emoji."""

import os
import subprocess
import sys


def test_init_works_in_a_windows_code_page(tmp_path):
    path = tmp_path / "a.db"
    result = subprocess.run(
        [sys.executable, "-m", "edb", "init", "--db", str(path)],
        env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"},
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert b"? Database initialized successfully" in result.stdout
    assert path.exists()
