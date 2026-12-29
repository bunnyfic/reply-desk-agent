import pytest
from keyring.backends.Windows import WinVaultKeyring
from keyring.errors import PasswordDeleteError

import credential_store


class MemoryWindowsKeyring(WinVaultKeyring):
    def __init__(self):
        self.credentials = {}

    def get_password(self, service, username):
        return self.credentials.get((service, username))

    def set_password(self, service, username, password):
        self.credentials[(service, username)] = password

    def delete_password(self, service, username):
        try:
            del self.credentials[(service, username)]
        except KeyError as error:
            raise PasswordDeleteError(service) from error


def test_api_key_can_be_saved_loaded_and_cleared(monkeypatch):
    backend = MemoryWindowsKeyring()
    monkeypatch.setattr(credential_store.keyring, "get_keyring", lambda: backend)

    assert credential_store.load_groq_api_key("user-a") is None
    credential_store.save_groq_api_key("user-a", " test-key-not-real ")
    assert credential_store.load_groq_api_key("user-a") == "test-key-not-real"
    assert credential_store.load_groq_api_key("user-b") is None

    credential_store.clear_groq_api_key("user-a")
    assert credential_store.load_groq_api_key("user-a") is None


def test_api_key_is_not_saved_without_a_windows_backend(monkeypatch):
    monkeypatch.setattr(
        credential_store.keyring,
        "get_keyring",
        lambda: object(),
    )

    with pytest.raises(credential_store.CredentialStoreError):
        credential_store.save_groq_api_key("user-a", "test-key-not-real")


def test_windows_credential_manager_availability(monkeypatch):
    backend = MemoryWindowsKeyring()
    monkeypatch.setattr(credential_store.keyring, "get_keyring", lambda: backend)
    assert credential_store.windows_credential_manager_available()

    monkeypatch.setattr(credential_store.keyring, "get_keyring", object)
    assert not credential_store.windows_credential_manager_available()


def test_api_key_requires_a_user_identity(monkeypatch):
    backend = MemoryWindowsKeyring()
    monkeypatch.setattr(credential_store.keyring, "get_keyring", lambda: backend)

    with pytest.raises(ValueError, match="signed-in user"):
        credential_store.save_groq_api_key("", "test-key-not-real")


def test_legacy_api_key_can_be_copied_without_clearing_it(monkeypatch):
    backend = MemoryWindowsKeyring()
    monkeypatch.setattr(credential_store.keyring, "get_keyring", lambda: backend)
    backend.set_password(
        credential_store.SERVICE_NAME,
        credential_store.LEGACY_ACCOUNT_NAME,
        "test-key-not-real",
    )

    assert credential_store.copy_legacy_groq_api_key_to_user("user-a")
    assert credential_store.load_groq_api_key("user-a") == "test-key-not-real"
    assert backend.get_password(
        credential_store.SERVICE_NAME,
        credential_store.LEGACY_ACCOUNT_NAME,
    ) == "test-key-not-real"
    assert not credential_store.copy_legacy_groq_api_key_to_user("user-a")


def test_blank_api_key_cannot_be_saved(monkeypatch):
    backend = MemoryWindowsKeyring()
    monkeypatch.setattr(credential_store.keyring, "get_keyring", lambda: backend)

    with pytest.raises(ValueError, match="Enter an API key"):
        credential_store.save_groq_api_key("user-a", "  ")
