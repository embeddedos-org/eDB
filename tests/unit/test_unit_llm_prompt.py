"""The LLM prompt names every action eBot may run."""

import re

from edb.ebot.llm_translator import SYSTEM_PROMPT
from edb.query.parser import QueryParser


def test_each_type_lists_the_actions_the_parser_accepts():
    listed = [set(a.split("|")) for a in re.findall(r'"action": "([\w|]+)"', SYSTEM_PROMPT)]
    # eBot refuses raw SQL, and changing tables is left to the SQL routes.
    not_offered = {"raw", "create_table", "drop_table"}
    assert listed == [
        QueryParser.VALID_SQL_ACTIONS - not_offered,
        QueryParser.VALID_DOC_ACTIONS,
        QueryParser.VALID_KV_ACTIONS,
    ]
