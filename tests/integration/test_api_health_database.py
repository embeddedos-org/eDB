"""GET /health answers 503 when the database cannot be read."""

import logging
import sqlite3


def test_a_database_that_fails_is_unhealthy(app_client, monkeypatch, caplog):
    engine = app_client.app.state.edb.database.engine

    def fail(*args):
        raise sqlite3.OperationalError("disk I/O error")

    assert app_client.get("/health").json()["status"] == "healthy"
    monkeypatch.setattr(engine, "fetchone", fail)
    with caplog.at_level(logging.ERROR, logger="edb.api"):
        response = app_client.get("/health")
    assert (response.status_code, response.json()["status"]) == (503, "unhealthy")
    assert "disk I/O error" in caplog.text
    assert "disk" not in response.text
