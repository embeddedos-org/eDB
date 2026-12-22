"""An entry whose details are not JSON does not hide the rest of the log."""

import pytest

from edb.core.engine import StorageEngine
from edb.security.audit import AUDIT_TABLE, AuditLogger


@pytest.mark.parametrize("text", ["{oops", "", "NaN]"])
def test_the_stored_text_is_returned(text):
    engine = StorageEngine(":memory:")
    audit = AuditLogger(engine)
    for n in range(3):
        audit.log(event_type="t", action=f"a{n}", details={"n": n})
    engine.execute(f'UPDATE "{AUDIT_TABLE}" SET details = ? WHERE id = 2', (text,))
    engine.commit()

    logs = audit.get_logs()

    assert [entry["action"] for entry in logs] == ["a2", "a1", "a0"]
    assert logs[0]["details"] == {"n": 2} and logs[2]["details"] == {"n": 0}
    assert logs[1]["details"] == (text or None)
    assert audit.verify_chain()[0] is False
    engine.close()
