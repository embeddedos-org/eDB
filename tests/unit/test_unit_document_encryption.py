# SPDX-License-Identifier: MIT
"""Field-encrypted documents through the DocumentStore and the database file.

EncryptionManager.encrypt_dict_fields() / decrypt_dict_fields() are eDB's
field-level encryption for data at rest. test_unit_encryption.py tests them on
plain dicts only; nothing checks the path they exist for: encrypt, store as a
document, read back (after reopening the file too), decrypt. These tests do,
against a real file database, and pin what that means for the store: the
plaintext never reaches the file, equal plaintexts are stored as different
values so a find() filter cannot match them, and a merge update that leaves an
encrypted field out keeps it decryptable.
"""

import logging
import sqlite3

import pytest

from edb.core.database import Database
from edb.security.encryption import EncryptionManager

# A fixed test key (not a real secret), so a second manager can be built from it.
KEY = bytes(range(32))
SECRET = "SSN 000-12-3456 café 日本"
FIELDS = ["ssn"]


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "enc.db")


@pytest.fixture
def mgr():
    return EncryptionManager(KEY)


@pytest.fixture
def db(path):
    database = Database(path)
    yield database
    database.close()


def _insert_encrypted(db, mgr, doc_id, plain):
    return db.docs.insert("people", mgr.encrypt_dict_fields(plain, FIELDS), doc_id=doc_id)


def test_the_plaintext_never_reaches_the_database_file(db, mgr, path):
    _insert_encrypted(db, mgr, "p1", {"name": "ada", "ssn": SECRET})
    db.close()
    raw = sqlite3.connect(path)
    try:
        (text,) = raw.execute(
            "SELECT data FROM _documents WHERE collection = 'people' AND doc_id = 'p1'"
        ).fetchone()
    finally:
        raw.close()
    assert "000-12-3456" not in text
    assert "ada" in text  # fields not named stay readable
    with open(path, "rb") as f:
        assert SECRET.encode("utf-8") not in f.read()


def test_a_stored_document_decrypts_back_to_the_original(db, mgr):
    plain = {"name": "ada", "ssn": SECRET, "age": 36}
    _insert_encrypted(db, mgr, "p1", plain)
    stored = db.docs.find_by_id("people", "p1")
    assert stored.data["ssn"] != SECRET
    assert stored.data["name"] == "ada" and stored.data["age"] == 36
    assert mgr.decrypt_dict_fields(stored.data, FIELDS) == plain


def test_encrypting_for_insert_leaves_the_callers_dict_plaintext(db, mgr):
    plain = {"ssn": SECRET}
    inserted = _insert_encrypted(db, mgr, "p1", plain)
    assert plain == {"ssn": SECRET}
    assert inserted.data["ssn"] != SECRET


def test_a_document_decrypts_after_reopening_with_the_same_key(db, mgr, path):
    _insert_encrypted(db, mgr, "p1", {"ssn": SECRET})
    db.close()
    with Database(path) as reopened:
        stored = reopened.docs.find_by_id("people", "p1")
        assert EncryptionManager(KEY).decrypt_dict_fields(stored.data, FIELDS) == {"ssn": SECRET}


def test_a_different_key_leaves_the_stored_ciphertext_and_warns(db, mgr, caplog):
    _insert_encrypted(db, mgr, "p1", {"ssn": SECRET})
    stored = db.docs.find_by_id("people", "p1")
    other = EncryptionManager(bytes(32))
    with caplog.at_level(logging.WARNING, logger="edb.security.encryption"):
        out = other.decrypt_dict_fields(stored.data, FIELDS)
    assert out == stored.data
    assert out["ssn"] != SECRET
    assert "Failed to decrypt field 'ssn'" in caplog.text


def test_equal_plaintexts_are_stored_as_different_values(db, mgr):
    # A fresh nonce per encryption: the store cannot tell the two apart, so a
    # filter on one stored ciphertext finds only that document, and a filter
    # on the plaintext finds neither.
    _insert_encrypted(db, mgr, "p1", {"ssn": SECRET})
    _insert_encrypted(db, mgr, "p2", {"ssn": SECRET})
    c1 = db.docs.find_by_id("people", "p1").data["ssn"]
    c2 = db.docs.find_by_id("people", "p2").data["ssn"]
    assert c1 != c2
    assert [d.id for d in db.docs.find("people", filter_dict={"ssn": c1})] == ["p1"]
    assert db.docs.find("people", filter_dict={"ssn": SECRET}) == []
    assert db.docs.count("people", filter_dict={"ssn": SECRET}) == 0


def test_a_merge_update_without_the_field_keeps_it_decryptable(db, mgr):
    _insert_encrypted(db, mgr, "p1", {"name": "ada", "ssn": SECRET})
    db.docs.update("people", "p1", {"name": "ada lovelace"})
    stored = db.docs.find_by_id("people", "p1")
    assert mgr.decrypt_dict_fields(stored.data, FIELDS) == {
        "name": "ada lovelace",
        "ssn": SECRET,
    }


def test_a_merge_update_with_a_new_ciphertext_replaces_the_old_one(db, mgr):
    _insert_encrypted(db, mgr, "p1", {"name": "ada", "ssn": SECRET})
    old = db.docs.find_by_id("people", "p1").data["ssn"]
    db.docs.update("people", "p1", mgr.encrypt_dict_fields({"ssn": "new-value"}, FIELDS))
    stored = db.docs.find_by_id("people", "p1")
    assert stored.data["ssn"] != old
    assert mgr.decrypt_dict_fields(stored.data, FIELDS) == {"name": "ada", "ssn": "new-value"}


def test_only_top_level_string_fields_are_encrypted_before_storing(db, mgr):
    # encrypt_dict_fields() names top-level keys only: a nested "ssn" and a
    # non-string value under a named key are stored as given.
    plain = {"ssn": 1234, "contact": {"ssn": SECRET}}
    _insert_encrypted(db, mgr, "p1", plain)
    stored = db.docs.find_by_id("people", "p1")
    assert stored.data == plain
