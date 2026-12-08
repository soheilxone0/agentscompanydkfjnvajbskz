"""Small local encrypted credential store.

Only ciphertext is stored in SQLite.  A separate owner-readable key resides in
COMPANY_DATA_DIR/.vault.key, or is supplied via COMPANY_VAULT_KEY.  This is
protection against accidental disclosure in database exports, not against an
attacker who controls the server or can read both files.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from .config import Settings
from .db import Database


class VaultError(ValueError):
    pass


class Vault:
    def __init__(self, settings: Settings, db: Database):
        self.settings, self.db = settings, db

    def _fernet(self) -> Fernet:
        supplied = os.getenv("COMPANY_VAULT_KEY", "").strip()
        if supplied:
            try:
                return Fernet(supplied.encode())
            except ValueError as exc:
                raise VaultError("Invalid COMPANY_VAULT_KEY") from exc
        self.settings.ensure_dirs()
        path: Path = self.settings.data_dir / ".vault.key"
        # O_EXCL avoids one process silently replacing another's key.
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        try:
            return Fernet(path.read_bytes().strip())
        except (ValueError, OSError) as exc:
            raise VaultError("Unable to read the local vault key") from exc

    def put(self, credential_id: str, secret: str, *, audience: Optional[str] = None) -> None:
        if not secret or "\n" in secret or "\r" in secret:
            raise VaultError("A non-empty, single-line secret is required")
        # Model credentials are bound to their provider and endpoint inside the
        # ciphertext. A later config edit cannot redirect them to another server.
        payload = secret if audience is None else json.dumps(
            {"version": 1, "audience": audience, "secret": secret}, separators=(",", ":"))
        ciphertext = self._fernet().encrypt(payload.encode())
        self.db.execute("INSERT INTO credentials (credential_id,ciphertext) VALUES (?,?) "
                        "ON CONFLICT(credential_id) DO UPDATE SET ciphertext=excluded.ciphertext",
                        (credential_id, ciphertext))

    def get(self, credential_id: str, *, audience: Optional[str] = None) -> Optional[str]:
        rows = self.db.query("SELECT ciphertext FROM credentials WHERE credential_id=?", (credential_id,))
        if not rows:
            return None
        try:
            value = self._fernet().decrypt(rows[0]["ciphertext"]).decode()
        except (InvalidToken, UnicodeDecodeError) as exc:
            raise VaultError("The vault key cannot decrypt this credential") from exc
        if audience is None:
            return value
        try:
            data = json.loads(value)
        except (ValueError, TypeError):
            data = None
        if (not isinstance(data, dict) or data.get("version") != 1 or data.get("audience") != audience
                or not isinstance(data.get("secret"), str) or not data["secret"]):
            # Includes pre-binding credentials: fail closed instead of guessing
            # which provider originally received them.
            raise VaultError("Model credential is not bound to this provider and endpoint; re-enter it for this destination")
        return data["secret"]

    def has(self, credential_id: str) -> bool:
        return bool(self.db.query("SELECT 1 FROM credentials WHERE credential_id=?", (credential_id,)))

    def delete(self, credential_id: str) -> None:
        self.db.execute("DELETE FROM credentials WHERE credential_id=?", (credential_id,))
