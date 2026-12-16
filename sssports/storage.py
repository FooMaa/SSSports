"""Local application data and OS-managed Garmin credentials."""
import json
import os
from pathlib import Path
import sys
import tempfile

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
        return True
    except (KeyringError, RuntimeError, OSError):
        return False


def delete_key():
    try:
        keyring.delete_password(SERVICE, ACCOUNT)
        return True
    except PasswordDeleteError:
        return True
    except (KeyringError, RuntimeError, OSError):
        return False
