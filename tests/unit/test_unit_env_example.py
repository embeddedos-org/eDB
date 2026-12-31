""".env.example names every setting, and the ones it sets are valid."""

import re
from pathlib import Path

from edb.config import EDBConfig

EXAMPLE = Path(__file__).parents[2] / ".env.example"


def test_every_setting_is_named():
    named = set(re.findall(r"^(?:# ?)?(EDB_\w+)=", EXAMPLE.read_text(encoding="utf-8"), re.M))
    assert named == {f"EDB_{name.upper()}" for name in EDBConfig.model_fields}


def test_the_file_loads(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    assert EDBConfig().cors_origins == "http://localhost:3000"
