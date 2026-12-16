"""Credenciais do hOn guardadas no Keychain do macOS (via keyring)."""

from __future__ import annotations

from pathlib import Path
import keyring
import os
import json
from cryptography.fernet import Fernet, InvalidToken

SERVICE = "arc-hon"
EMAIL_KEY = "__email__"


def _cipher() -> Fernet:
    key = os.environ.get("ARC_CREDENCIAL_CHAVE")
    if not key:
        path = Path.home() / ".config" / "arc" / "credential.key"
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            key = path.read_text().strip()
        except FileNotFoundError:
            key = Fernet.generate_key().decode()
            try:
                with path.open("x") as output:
                    output.write(key)
                path.chmod(0o600)
            except FileExistsError:
                key = path.read_text().strip()
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError):
        raise RuntimeError("ARC_CREDENCIAL_CHAVE inválida.") from None


def encrypt(email: str, password: str) -> str:
    payload = (email + "\n" + password).encode()
    return _cipher().encrypt(payload).decode()


def decrypt(value: str) -> tuple[str, str]:
    try:
        email, password = _cipher().decrypt(value.encode()).decode().split("\n", 1)
    except (InvalidToken, ValueError, UnicodeDecodeError):
        raise RuntimeError("Não foi possível abrir as credenciais hOn salvas.") from None
    return email, password


def encrypt_data(data: dict) -> str:
    return _cipher().encrypt(json.dumps(data, separators=(",", ":")).encode()).decode()


def decrypt_data(value: str) -> dict:
    try:
        data = json.loads(_cipher().decrypt(value.encode()))
    except (InvalidToken, ValueError, UnicodeDecodeError):
        raise RuntimeError("Não foi possível abrir as credenciais hOn salvas.") from None
    if not isinstance(data, dict):
        raise RuntimeError("As credenciais hOn salvas têm formato inválido.")
    return data


def save(email: str, password: str) -> None:
    keyring.set_password(SERVICE, EMAIL_KEY, email)
    keyring.set_password(SERVICE, email, password)


def load() -> tuple[str, str] | None:
    email = keyring.get_password(SERVICE, EMAIL_KEY)
    if not email:
        return None
    password = keyring.get_password(SERVICE, email)
    return (email, password) if password else None


def clear() -> None:
    creds = load()
    for key in [EMAIL_KEY, creds[0] if creds else None]:
        if key:
            try:
                keyring.delete_password(SERVICE, key)
            except keyring.errors.PasswordDeleteError:
                pass

