"""getting-started.md lists each setting with its default."""

import re
from pathlib import Path

from pydantic import SecretStr

from edb.config import EDBConfig

ROOT = Path(__file__).parents[2]


def test_every_setting_is_listed_with_its_default():
    text = (ROOT / "docs" / "getting-started.md").read_text(encoding="utf-8")
    rows = dict(re.findall(r"^\| `(EDB_\w+)` \| (.+?) \|", text, flags=re.M))
    expected = {}
    for name, field in EDBConfig.model_fields.items():
        default = field.default
        if isinstance(default, SecretStr):
            default = default.get_secret_value()
        if isinstance(default, bool):
            default = str(default).lower()
        expected[f"EDB_{name.upper()}"] = f"`{default}`" if default != "" else "none"
    # Generated for each run when left out, which the table says in words.
    for name in ("EDB_JWT_SECRET", "EDB_ENCRYPTION_KEY"):
        assert rows.pop(name)
        del expected[name]
    assert rows == expected
