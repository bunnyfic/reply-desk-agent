from hashlib import sha256

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

try:
    from keyring.backends.Windows import WinVaultKeyring
except (ImportError, OSError):
    WinVaultKeyring = None

try:
    from win32ctypes.pywin32.pywintypes import error as WindowsCredentialError
except ImportError:
    WindowsCredentialError = OSError

SERVICE_NAME = "Reply Desk"
LEGACY_ACCOUNT_NAME = "Groq API key"
GMAIL_REFRESH_ACCOUNT_PREFIX = "Gmail refresh token "


def _account_name(user_id: str) -> str:
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("A signed-in user is required to identify the API key.")
    digest = sha256(user_id.encode("utf-8")).hexdigest()
    return f"Groq API key {digest}"


def _gmail_account_name(user_id: str) -> str:
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("A signed-in user is required to identify the Gmail token.")
    digest = sha256(user_id.encode("utf-8")).hexdigest()
    return f"{GMAIL_REFRESH_ACCOUNT_PREFIX}{digest}"


class CredentialStoreError(RuntimeError):
    pass


def _windows_credential_manager() -> object:
    try:
        backend = keyring.get_keyring()
    except (KeyringError, RuntimeError) as error:
        raise CredentialStoreError(
            "Windows Credential Manager is unavailable."
        ) from error
    is_windows_backend = (
        isinstance(backend, WinVaultKeyring)
        if WinVaultKeyring is not None
        else backend.__class__.__name__ == "WinVaultKeyring"
    )
    if not is_windows_backend:
        raise CredentialStoreError(
            "A secure Windows Credential Manager backend is required; "
            "the API key was not saved."
        )
    return backend


def windows_credential_manager_available() -> bool:
    try:
        _windows_credential_manager()
    except CredentialStoreError:
        return False
    return True


def load_groq_api_key(user_id: str) -> str | None:
    backend = _windows_credential_manager()
    try:
        return backend.get_password(SERVICE_NAME, _account_name(user_id))
    except (KeyringError, OSError, WindowsCredentialError) as error:
        raise CredentialStoreError(
            "Could not read the saved API key from Windows Credential Manager."
        ) from error


def save_groq_api_key(user_id: str, api_key: str) -> None:
    cleaned_key = api_key.strip()
    if not cleaned_key:
        raise ValueError("Enter an API key before saving it.")

    account_name = _account_name(user_id)
    backend = _windows_credential_manager()
    try:
        backend.set_password(SERVICE_NAME, account_name, cleaned_key)
    except (KeyringError, OSError, WindowsCredentialError) as error:
        raise CredentialStoreError(
            "Could not save the API key in Windows Credential Manager."
        ) from error


def clear_groq_api_key(user_id: str) -> None:
    account_name = _account_name(user_id)
    backend = _windows_credential_manager()
    try:
        backend.delete_password(SERVICE_NAME, account_name)
    except PasswordDeleteError:
        return
    except (KeyringError, OSError, WindowsCredentialError) as error:
        raise CredentialStoreError(
            "Could not clear the API key from Windows Credential Manager."
        ) from error


def load_gmail_refresh_token(user_id: str) -> str | None:
    backend = _windows_credential_manager()
    try:
        return backend.get_password(SERVICE_NAME, _gmail_account_name(user_id))
    except (KeyringError, OSError, WindowsCredentialError) as error:
        raise CredentialStoreError(
            "Could not read the saved Gmail token from Windows Credential Manager."
        ) from error


def save_gmail_refresh_token(user_id: str, refresh_token: str) -> None:
    cleaned_token = refresh_token.strip()
    if not cleaned_token:
        raise ValueError("A Gmail refresh token is required.")
    backend = _windows_credential_manager()
    try:
        backend.set_password(
            SERVICE_NAME,
            _gmail_account_name(user_id),
            cleaned_token,
        )
    except (KeyringError, OSError, WindowsCredentialError) as error:
        raise CredentialStoreError(
            "Could not save the Gmail token in Windows Credential Manager."
        ) from error


def clear_gmail_refresh_token(user_id: str) -> None:
    backend = _windows_credential_manager()
    try:
        backend.delete_password(SERVICE_NAME, _gmail_account_name(user_id))
    except PasswordDeleteError:
        return
    except (KeyringError, OSError, WindowsCredentialError) as error:
        raise CredentialStoreError(
            "Could not clear the Gmail token from Windows Credential Manager."
        ) from error


def copy_legacy_groq_api_key_to_user(user_id: str) -> bool:
    account_name = _account_name(user_id)
    backend = _windows_credential_manager()
    try:
        if backend.get_password(SERVICE_NAME, account_name) is not None:
            return False
        legacy_key = backend.get_password(SERVICE_NAME, LEGACY_ACCOUNT_NAME)
        if legacy_key is None:
            return False
        backend.set_password(SERVICE_NAME, account_name, legacy_key)
        return True
    except (KeyringError, OSError, WindowsCredentialError) as error:
        raise CredentialStoreError(
            "Could not copy the previously saved API key to this user account."
        ) from error
