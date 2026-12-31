"""run_all_tests.py runs every test directory, with its own interpreter."""

import subprocess
import sys
from types import SimpleNamespace

import pytest
import run_all_tests


def test_the_command(monkeypatch):
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=3)

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(SystemExit) as exit_info:
        run_all_tests.main()
    assert exit_info.value.code == 3
    assert commands == [[sys.executable, "-m", "pytest", "tests", "-v"]]
