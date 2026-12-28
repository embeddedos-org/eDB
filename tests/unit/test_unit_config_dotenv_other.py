"""Another tool's variable in .env does not stop eDB from starting."""

import pytest
from pydantic import ValidationError

from edb.config import EDBConfig


@pytest.fixture
def dotenv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EDB_DB_PATH", raising=False)
    return tmp_path / ".env"


def test_other_variables_are_ignored(dotenv):
    dotenv.write_text("COMPOSE_PROJECT_NAME=demo\nEDB_DB_PATH=from-dotenv.db\n")
    assert EDBConfig(jwt_secret="s", encryption_key="k").db_path == "from-dotenv.db"


def test_a_misspelt_edb_setting_is_still_refused(dotenv):
    dotenv.write_text("EDB_DB_PAHT=x.db\n")
    with pytest.raises(ValidationError, match="edb_db_paht"):
        EDBConfig(jwt_secret="s", encryption_key="k")
