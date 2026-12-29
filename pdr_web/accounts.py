"""Local accounts and manually granted exam access."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
from pathlib import Path
import re
import secrets
import sqlite3
import time


SESSION_SECONDS = 30 * 24 * 60 * 60
USERNAME_PATTERN = re.compile(r"^[a-z0-9._@+-]{3,100}$")


@contextmanager
def connect(path: Path):
    connection = sqlite3.connect(path, timeout=15)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_accounts(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            access_until INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL
        )""")
        connection.execute("""CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            expires_at INTEGER NOT NULL
        )""")
        connection.execute("""CREATE TABLE IF NOT EXISTS login_limits (
            login_key TEXT PRIMARY KEY,
            failed_count INTEGER NOT NULL,
            first_failed_at INTEGER NOT NULL,
            blocked_until INTEGER NOT NULL
        )""")


def normalize_username(username: str) -> str:
    value = username.strip().lower()
    if not USERNAME_PATTERN.fullmatch(value):
        raise ValueError("Login must be 3-100 letters, digits, or ._@+-")
    return value


def password_hash(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Password must contain at least 12 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return f"scrypt:16384:8:1:{salt.hex()}:{digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = stored.split(":")
        if scheme != "scrypt":
            return False
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p)
        )
        return hmac.compare_digest(actual, bytes.fromhex(expected))
    except (ValueError, TypeError):
        return False


def create_user(path: Path, username: str, days: int = 0) -> str:
    username = normalize_username(username)
    if days < 0:
        raise ValueError("Access days must be nonnegative")
    password = secrets.token_urlsafe(20)
    now = int(time.time())
    with connect(path) as connection:
        connection.execute(
            "INSERT INTO users (username, password_hash, access_until, created_at) VALUES (?, ?, ?, ?)",
            (username, password_hash(password), now + days * 86400 if days else 0, now),
        )
    return password


def set_access(path: Path, username: str, days: int) -> int:
    username = normalize_username(username)
    if days < 0:
        raise ValueError("Access days must be nonnegative")
    until = int(time.time()) + days * 86400 if days else 0
    with connect(path) as connection:
        cursor = connection.execute("UPDATE users SET access_until = ? WHERE username = ?", (until, username))
        if cursor.rowcount != 1:
            raise ValueError("Unknown login")
    return until


def reset_password(path: Path, username: str) -> str:
    username = normalize_username(username)
    password = secrets.token_urlsafe(20)
    with connect(path) as connection:
        cursor = connection.execute(
            "UPDATE users SET password_hash = ? WHERE username = ?", (password_hash(password), username)
        )
        if cursor.rowcount != 1:
            raise ValueError("Unknown login")
        connection.execute("DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE username = ?)", (username,))
    return password


def list_users(path: Path) -> list[dict]:
    with connect(path) as connection:
        return [dict(row) for row in connection.execute(
            "SELECT username, access_until, created_at FROM users ORDER BY username"
        )]


class LoginBlocked(Exception):
    pass


def login(path: Path, username: str, password: str, client_key: str) -> tuple[str, dict] | None:
    username = username.strip().lower()
    now = int(time.time())
    limit_key = hashlib.sha256(f"{client_key}:{username}".encode("utf-8")).hexdigest()
    with connect(path) as connection:
        limit = connection.execute("SELECT * FROM login_limits WHERE login_key = ?", (limit_key,)).fetchone()
        if limit and limit["blocked_until"] > now:
            raise LoginBlocked()
        user = connection.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        # Equalize the expensive password check for unknown logins.
        stored = user["password_hash"] if user else _DUMMY_HASH
        valid = verify_password(password, stored) and user is not None
        if not valid:
            count = limit["failed_count"] + 1 if limit and now - limit["first_failed_at"] < 900 else 1
            first = limit["first_failed_at"] if count > 1 else now
            blocked_until = now + 900 if count >= 5 else 0
            connection.execute("""INSERT INTO login_limits VALUES (?, ?, ?, ?)
                ON CONFLICT(login_key) DO UPDATE SET failed_count=excluded.failed_count,
                first_failed_at=excluded.first_failed_at, blocked_until=excluded.blocked_until""",
                (limit_key, count, first, blocked_until),
            )
            return None
        connection.execute("DELETE FROM login_limits WHERE login_key = ?", (limit_key,))
        token = secrets.token_urlsafe(32)
        connection.execute(
            "INSERT INTO sessions VALUES (?, ?, ?)",
            (hashlib.sha256(token.encode("ascii")).hexdigest(), user["id"], now + SESSION_SECONDS),
        )
        return token, {"id": user["id"], "username": user["username"], "access_until": user["access_until"]}


def session_user(path: Path, token: str | None) -> dict | None:
    if not token or len(token) > 100:
        return None
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect(path) as connection:
        row = connection.execute("""SELECT users.id, users.username, users.access_until
            FROM sessions JOIN users ON sessions.user_id = users.id
            WHERE sessions.token_hash = ? AND sessions.expires_at > ?""",
            (digest, int(time.time())),
        ).fetchone()
        return dict(row) if row else None


def logout(path: Path, token: str | None) -> None:
    if token and len(token) <= 100:
        with connect(path) as connection:
            connection.execute(
                "DELETE FROM sessions WHERE token_hash = ?", (hashlib.sha256(token.encode("utf-8")).hexdigest(),)
            )


_DUMMY_HASH = "scrypt:16384:8:1:00000000000000000000000000000000:" + hashlib.scrypt(
    b"unused-dummy-password", salt=bytes(16), n=16384, r=8, p=1
).hex()
