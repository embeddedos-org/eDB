"""examples/quickstart.py runs and shows every store."""

import os
import subprocess
import sys
from pathlib import Path

import edb

EXAMPLE = Path(__file__).parents[2] / "examples" / "quickstart.py"


def test_the_example_runs():
    package = str(Path(edb.__file__).parents[1])
    result = subprocess.run(
        [sys.executable, str(EXAMPLE)],
        env={**os.environ, "PYTHONPATH": package, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Engineers: ['Alice', 'Charlie']" in result.stdout
    assert "Alice and her reports: ['Alice', 'Bob', 'Charlie']" in result.stdout
    assert "Path to Charlie: ['alice', 'bob', 'charlie']" in result.stdout
    assert "Notes about backup: ['n1']" in result.stdout
    assert "Transaction committed successfully" in result.stdout
