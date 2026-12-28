"""The Docker build context holds what the Dockerfile copies, and nothing else."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]


def test_the_context_is_an_allowlist_of_the_copied_paths():
    lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    rules = [line for line in lines if line and not line.startswith("#")]
    assert rules[0] == "*"  # .env, .git and databases included
    allowed = [rule[1:] for rule in rules if rule.startswith("!")]
    assert allowed == ["pyproject.toml", "src/edb/"]
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    for source in re.findall(r"^COPY (\S+)", dockerfile, re.M):
        assert any(path.startswith(source) for path in allowed), source
