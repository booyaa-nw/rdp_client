"""パスワードをWindows資格情報マネージャーに保存する。"""

import contextlib

import keyring
import keyring.errors

_SERVICE = "rdp_client"


def load(profile_id: str) -> str | None:
    return keyring.get_password(_SERVICE, profile_id)


def save(profile_id: str, password: str) -> None:
    keyring.set_password(_SERVICE, profile_id, password)


def delete(profile_id: str) -> None:
    """削除する。保存していなければ何もしない。"""
    with contextlib.suppress(keyring.errors.PasswordDeleteError):
        keyring.delete_password(_SERVICE, profile_id)
