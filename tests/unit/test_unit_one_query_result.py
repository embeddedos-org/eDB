"""There is one QueryResult: the one RelationalStore returns."""

from edb.core import models, relational


def test_models_does_not_define_another_query_result():
    assert not hasattr(models, "QueryResult")
    assert relational.QueryResult(affected_rows=2).affected_rows == 2
