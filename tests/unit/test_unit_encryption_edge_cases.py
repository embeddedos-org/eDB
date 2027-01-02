# SPDX-License-Identifier: MIT
"""Edge cases of EncryptionManager not pinned by test_unit_encryption.py.

Covers the ciphertext layout (nonce + ciphertext + 16-byte tag, with the salt
in front in password mode, lengths counted in UTF-8 bytes), large and unusual
plaintexts, an empty password, password text that is not normalised, tokens
from one key mode refused by the other, truncated tokens, and the decrypt side
of the dict helpers (warning naming the field, caller's dict untouched).
"""

import base64
import logging

import pytest
from cryptography.exceptions import InvalidTag

from edb.security.encryption import EncryptionManager

TAG_SIZE = 16  # AES-GCM authentication tag
RAW_KEY = bytes(range(32))


def _decoded_len(token: str) -> int:
    return len(base64.b64decode(token))


@pytest.fixture(scope="module")
def pw_manager() -> EncryptionManager:
    # Password managers run PBKDF2 (480k iterations); build one per module.
    return EncryptionManager("module password")


@pytest.mark.parametrize("plaintext", ["", "a", "é" * 10, "🔐" * 3])
def test_raw_key_token_is_nonce_ciphertext_and_tag(plaintext):
    token = EncryptionManager(RAW_KEY).encrypt(plaintext)
    expected = EncryptionManager.NONCE_SIZE + len(plaintext.encode("utf-8")) + TAG_SIZE
    assert _decoded_len(token) == expected


def test_password_token_carries_salt_before_nonce(pw_manager):
    plaintext = "é" * 10  # 20 UTF-8 bytes
    token = pw_manager.encrypt(plaintext)
    assert _decoded_len(token) == (
        EncryptionManager.SALT_SIZE + EncryptionManager.NONCE_SIZE + 20 + TAG_SIZE
    )
    # Each password token from one manager carries that manager's salt.
    salts = {base64.b64decode(pw_manager.encrypt("x"))[:16] for _ in range(3)}
    assert salts == {base64.b64decode(token)[:16]}


def test_one_mebibyte_plaintext_round_trips():
    mgr = EncryptionManager(RAW_KEY)
    plaintext = "0123456789abcdef" * 65536
    token = mgr.encrypt(plaintext)
    assert _decoded_len(token) == 12 + len(plaintext) + TAG_SIZE
    assert mgr.decrypt(token) == plaintext


@pytest.mark.parametrize(
    "plaintext",
    ["a\x00b", "line1\nline2\r\n\ttab", "🔐🧪 emoji", "​ zero width", "\U0010ffff"],
)
def test_unusual_text_round_trips(plaintext):
    mgr = EncryptionManager(RAW_KEY)
    assert mgr.decrypt(mgr.encrypt(plaintext)) == plaintext


def test_empty_password_is_password_mode_not_a_generated_key():
    # "" is a str, so it is a password (salt in the token), unlike None.
    token = EncryptionManager("").encrypt("v")
    assert _decoded_len(token) == 16 + 12 + 1 + TAG_SIZE
    assert EncryptionManager("").decrypt(token) == "v"
    assert _decoded_len(EncryptionManager().encrypt("v")) == 12 + 1 + TAG_SIZE


def test_unicode_password_is_not_normalised():
    composed, decomposed = "café-pässwörd", "café-pässwörd"
    token = EncryptionManager(composed).encrypt("secret")
    assert EncryptionManager(composed).decrypt(token) == "secret"
    with pytest.raises(InvalidTag):
        EncryptionManager(decomposed).decrypt(token)


def test_password_token_refused_by_a_raw_key_manager(pw_manager):
    token = pw_manager.encrypt("secret")
    with pytest.raises(InvalidTag):
        EncryptionManager(RAW_KEY).decrypt(token)


def test_raw_key_token_refused_by_a_password_manager(pw_manager):
    token = EncryptionManager(RAW_KEY).encrypt("secret")
    with pytest.raises(InvalidTag):
        pw_manager.decrypt(token)


def test_password_manager_key_is_not_the_raw_password_bytes(pw_manager):
    # The key is derived (PBKDF2), 32 bytes, and salted per manager.
    assert len(pw_manager.key) == 32
    assert pw_manager.key != b"module password".ljust(32, b"\0")
    assert EncryptionManager("module password").key != pw_manager.key


@pytest.mark.parametrize("keep", [0, 12, 12 + TAG_SIZE - 1])
def test_truncated_token_is_refused(keep):
    mgr = EncryptionManager(RAW_KEY)
    raw = base64.b64decode(mgr.encrypt("integrity"))
    with pytest.raises((InvalidTag, ValueError)):
        mgr.decrypt(base64.b64encode(raw[:keep]).decode("ascii"))


def test_flipped_nonce_byte_is_refused():
    mgr = EncryptionManager(RAW_KEY)
    raw = bytearray(base64.b64decode(mgr.encrypt("integrity")))
    raw[0] ^= 0x01
    with pytest.raises(InvalidTag):
        mgr.decrypt(base64.b64encode(bytes(raw)).decode("ascii"))


def test_decrypt_dict_fields_warns_naming_the_field_and_keeps_the_input(caplog):
    mgr = EncryptionManager(RAW_KEY)
    good = mgr.encrypt("shh")
    data = {"ok": good, "bad": EncryptionManager().encrypt("other key"), "n": 5}
    with caplog.at_level(logging.WARNING, logger="edb.security.encryption"):
        out = mgr.decrypt_dict_fields(data, ["ok", "bad", "n", "missing"])
    assert out["ok"] == "shh"
    assert out["bad"] == data["bad"]
    assert out["n"] == 5
    assert "missing" not in out
    assert data["ok"] == good  # caller's dict not mutated
    assert [r.getMessage().split(":")[0] for r in caplog.records] == [
        "Failed to decrypt field 'bad'"
    ]
