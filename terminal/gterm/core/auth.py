"""Local login with admin and viewer roles (personal-scale equivalent of single sign-on).

Plain English:
- Login is OFF until you create the first admin account (Access page). From then on every page asks you to sign in.
- Passwords are never stored: only a salted scrypt hash (a slow, one-way scramble), compared in constant time.
- After 5 wrong passwords for a username, that username is locked for 5 minutes.
- **admin** can do everything. **viewer** can browse and research but cannot change Settings or API keys, run code,
  manage MCP servers or users, or send paper-trading orders.
Users are stored in data/users.json on this machine.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime, timezone

from . import config

ROLES = ("admin", "viewer")
MIN_PASSWORD = 10
MAX_FAILS, LOCK_S = 5, 300
_fails: dict[str, list[float]] = {}


class AuthError(Exception):
    pass


def _path():
    return config.DATA_DIR / "users.json"


def _load() -> dict:
    p = _path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError:
        return {}


def _save(users: dict) -> None:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(users, indent=1))
    os.replace(tmp, _path())
    try:
        os.chmod(_path(), 0o600)
    except OSError:
        pass


def _hash(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()


def enabled() -> bool:
    return bool(_load())


def list_users() -> list[dict]:
    return [{"username": u, "role": d["role"], "created": d.get("created", "")} for u, d in sorted(_load().items())]


def _check_name(username: str) -> str:
    u = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,32}", u):
        raise AuthError("Username: 3–32 characters, letters, digits, . _ -")
    return u


def _check_password(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Password must be at least {MIN_PASSWORD} characters.")


def create_user(username: str, password: str, role: str = "viewer") -> None:
    users = _load()
    u = _check_name(username)
    if u in users:
        raise AuthError("That username already exists.")
    if role not in ROLES:
        raise AuthError("Unknown role.")
    if not users and role != "admin":
        raise AuthError("The first account must be an admin.")
    _check_password(password)
    salt = os.urandom(16)
    users[u] = {"role": role, "salt": salt.hex(), "hash": _hash(password, salt),
                "created": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    _save(users)


def verify(username: str, password: str) -> str | None:
    """Return the user's role if the password is right, else None. Applies the lockout."""
    u = username.strip().lower()
    now = time.time()
    recent = [t for t in _fails.get(u, []) if now - t < LOCK_S]
    if len(recent) >= MAX_FAILS:
        raise AuthError(f"Too many attempts. Try again in {int(LOCK_S - (now - recent[0])) // 60 + 1} minute(s).")
    d = _load().get(u)
    ok = d is not None and hmac.compare_digest(_hash(password, bytes.fromhex(d["salt"])), d["hash"])
    if not d:
        _hash(password, b"0" * 16)  # same work for unknown users, so timing doesn't reveal which usernames exist
    if ok:
        _fails.pop(u, None)
        return d["role"]
    _fails[u] = recent + [now]
    return None


def set_password(username: str, new_password: str) -> None:
    users = _load()
    u = username.strip().lower()
    if u not in users:
        raise AuthError("No such user.")
    _check_password(new_password)
    salt = os.urandom(16)
    users[u].update(salt=salt.hex(), hash=_hash(new_password, salt))
    _save(users)


def set_role(username: str, role: str) -> None:
    users = _load()
    u = username.strip().lower()
    if u not in users or role not in ROLES:
        raise AuthError("No such user or role.")
    if users[u]["role"] == "admin" and role != "admin" and sum(1 for d in users.values() if d["role"] == "admin") == 1:
        raise AuthError("Can't demote the last admin.")
    users[u]["role"] = role
    _save(users)


def delete_user(username: str) -> None:
    users = _load()
    u = username.strip().lower()
    if u not in users:
        return
    if users[u]["role"] == "admin" and sum(1 for d in users.values() if d["role"] == "admin") == 1 and len(users) > 1:
        raise AuthError("Can't delete the last admin while other users exist.")
    users.pop(u)
    _save(users)
