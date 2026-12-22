"""decrypt() derives a passphrase's key once per salt."""

import pytest
from cryptography.exceptions import InvalidTag

from edb.security.encryption import EncryptionManager


@pytest.fixture
def derivations(monkeypatch):
    calls = []
    real = EncryptionManager._derive_key_with_salt

    def counting(self, password, salt):
        calls.append(salt)
        return real(self, password, salt)

    monkeypatch.setattr(EncryptionManager, "_derive_key_with_salt", counting)
    return calls


def test_its_own_values_need_no_derivation(derivations):
    enc = EncryptionManager("passphrase")
    assert [enc.decrypt(enc.encrypt(str(i))) for i in range(3)] == ["0", "1", "2"]
    assert derivations == []


def test_values_of_an_earlier_run_need_one(derivations):
    old = EncryptionManager("passphrase")
    stored = [old.encrypt(str(i)) for i in range(3)]
    assert [EncryptionManager("passphrase").decrypt(s) for s in stored[:1]] == ["0"]
    derivations.clear()
    enc = EncryptionManager("passphrase")
    assert [enc.decrypt(s) for s in stored] == ["0", "1", "2"]
    assert len(derivations) == 1


def test_the_kept_ciphers_are_bounded(monkeypatch, derivations):
    monkeypatch.setattr(EncryptionManager, "_MAX_CIPHERS", 2)
    stored = [EncryptionManager("p").encrypt(str(i)) for i in range(4)]
    enc = EncryptionManager("p")
    assert [enc.decrypt(s) for s in stored] == ["0", "1", "2", "3"]
    assert len(enc._ciphers) <= 2


def test_a_wrong_passphrase_still_fails_each_time():
    stored = EncryptionManager("right").encrypt("secret")
    enc = EncryptionManager("wrong")
    for _ in range(2):
        with pytest.raises(InvalidTag):
            enc.decrypt(stored)
