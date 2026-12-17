"""The shipped deployment files carry no usable secret (eDB#443).

docker-compose.yml fell back to "change-me-in-production" for EDB_JWT_SECRET
and EDB_ENCRYPTION_KEY, and .env.example set both to a placeholder. A secret
that is published in the repository signs an admin token for anyone, and
EDBConfig only generates a random one when the setting is empty.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRETS = ("EDB_JWT_SECRET", "EDB_ENCRYPTION_KEY")


@pytest.mark.parametrize("name", SECRETS)
def test_compose_has_no_fallback_value_for_a_secret(name):
    lines = [
        line.strip()
        for line in (ROOT / "docker-compose.yml").read_text(encoding="utf-8").splitlines()
        if line.strip().startswith(f"- {name}=")
    ]
    assert len(lines) == 1
    # ${NAME:?message} stops Compose when NAME is unset or empty. Anything else
    # (a literal, or a ${NAME:-fallback}) can put a known value in the container.
    assert re.fullmatch(rf"- {name}=\$\{{{name}:\?[^}}]+\}}", lines[0]), lines[0]


@pytest.mark.parametrize("name", SECRETS)
def test_env_example_sets_no_secret(name):
    assigned = [
        line
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        if line.split("=", 1)[0].strip() == name
    ]
    assert assigned == []
