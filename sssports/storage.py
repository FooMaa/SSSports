"""Local application data and OS-managed Garmin credentials."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
from time import time

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

SERVICE = "SSSports Garmin Connect"
ACCOUNT = "personal-api-key"


def directory():
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "SSSports"
    if os.name == "nt":
        return Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "SSSports"
    return Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "sssports"


def load():
    try:
        data = json.loads((directory() / "profile.json").read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save(data):
    home = directory()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=home, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(data, handle, ensure_ascii=False, allow_nan=False)
            handle.close()
            os.replace(temporary, home / "profile.json")
        finally:
            temporary.unlink(missing_ok=True)


def read_key():
    try:
        return keyring.get_password(SERVICE, ACCOUNT)
    except (KeyringError, RuntimeError, OSError):
        return None


def write_key(key):
    try:
        keyring.set_password(SERVICE, ACCOUNT, key)
        return read_key() == key
    except (KeyringError, RuntimeError, OSError):
        return False


def delete_secret(account):
    try:
        keyring.delete_password(SERVICE, account)
        return True
    except PasswordDeleteError:
        return True
    except (KeyringError, RuntimeError, OSError):
        return False


# This entry is separate from the long-lived API key and the JSON profile.
TOKEN_ACCOUNT = "personal-api-session"


def read_session(key):
    try:
        raw = keyring.get_password(SERVICE, TOKEN_ACCOUNT)
        if raw:
            session = json.loads(raw)
            if (session["key_id"] == sha256(key.encode()).hexdigest()
                    and session["until"] > time() and isinstance(session["token"], str)):
                return session["token"]
    except (KeyringError, RuntimeError, OSError, TypeError, KeyError, ValueError):
        pass
    return None


def write_session(key, token):
    try:
        payload = json.dumps({"key_id": sha256(key.encode()).hexdigest(), "token": token,
                              "until": time() + 23 * 3600})
        keyring.set_password(SERVICE, TOKEN_ACCOUNT, payload)
    except (KeyringError, RuntimeError, OSError):
        # The next refresh can still request a token with the saved key.
        pass


def delete_key():
    session_deleted = delete_secret(TOKEN_ACCOUNT)
    return delete_secret(ACCOUNT) and session_deleted
