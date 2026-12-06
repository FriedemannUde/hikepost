import json

import keyring
from keyring.errors import KeyringError

SERVICE = "hikepost"


class SecretStoreError(Exception):
    pass


def store_secret(account: str, value: dict[str, str]) -> None:
    try:
        keyring.set_password(SERVICE, account, json.dumps(value))
    except KeyringError as error:
        raise SecretStoreError(f"Cannot write {account} credentials to the Keychain") from error


def load_secret(account: str) -> dict[str, str] | None:
    try:
        stored = keyring.get_password(SERVICE, account)
    except KeyringError as error:
        raise SecretStoreError(f"Cannot read {account} credentials from the Keychain") from error
    if stored is None:
        return None
    try:
        value = json.loads(stored)
    except json.JSONDecodeError as error:
        raise SecretStoreError(f"Stored {account} credentials are corrupt") from error
    if not isinstance(value, dict) or not all(
        isinstance(key, str) and isinstance(item, str) for key, item in value.items()
    ):
        raise SecretStoreError(f"Stored {account} credentials are corrupt")
    return value
