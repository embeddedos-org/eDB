# SPDX-License-Identifier: MIT
"""AuditLogger.log(details={}) stores {} rather than null.

log() tested ``details`` for truthiness, so an empty dict was stored as
NULL and read back as None, the same as an entry logged without details.
"""

import pytest

from edb.core.engine import StorageEngine
from edb.security.audit import AuditLogger


@pytest.fixture
def audit():
    engine = StorageEngine(":memory:")
    yield AuditLogger(engine)
    engine.close()


def test_empty_details_read_back_as_empty_dict(audit: AuditLogger) -> None:
    audit.log("admin", "x", details={})
    assert audit.get_logs()[0]["details"] == {}


def test_no_details_still_read_back_as_none(audit: AuditLogger) -> None:
    audit.log("admin", "x")
    assert audit.get_logs()[0]["details"] is None


def test_chain_verifies_with_empty_none_and_full_details(audit: AuditLogger) -> None:
    audit.log("admin", "a", details={})
    audit.log("admin", "b")
    audit.log("admin", "c", details={"k": 1})
    valid, message = audit.verify_chain()
    assert valid is True, message
