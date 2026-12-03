"""Names of the tables eDB creates for itself.

One list for code that has to recognise an eDB database file, such as
StorageEngine.backup_problem(). Plain strings, so importing this module pulls in
nothing else (eDB#317). The stores and the auth, audit and token modules still
spell their own names in their SQL; tests/unit/test_unit_tables.py checks that
these constants match what they create.
"""

from __future__ import annotations

# Created by Database() through its stores.
KV_TABLE = "_kv"
DOCUMENTS_TABLE = "_documents"
DOC_COLLECTIONS_TABLE = "_doc_collections"
GRAPH_NODES_TABLE = "_graph_nodes"
GRAPH_EDGES_TABLE = "_graph_edges"
FTS_META_TABLE = "_fts_meta"

# Created by the API's user, audit and token-blacklist modules.
USERS_TABLE = "_edb_users"
AUDIT_TABLE = "_edb_audit_log"
BLACKLIST_TABLE = "_edb_token_blacklist"

CORE_TABLES = (
    KV_TABLE,
    DOCUMENTS_TABLE,
    DOC_COLLECTIONS_TABLE,
    GRAPH_NODES_TABLE,
    GRAPH_EDGES_TABLE,
    FTS_META_TABLE,
)
API_TABLES = (USERS_TABLE, AUDIT_TABLE, BLACKLIST_TABLE)
EDB_TABLES = CORE_TABLES + API_TABLES
