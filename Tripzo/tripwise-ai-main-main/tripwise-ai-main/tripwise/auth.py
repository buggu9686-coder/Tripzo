"""
tripwise/auth.py
~~~~~~~~~~~~~~~~
User authentication & account management for TripWise AI.

Responsibilities
----------------
- hash_password / verify_password   – PBKDF2-HMAC-SHA256 credential handling
- init_users_table                  – ensures the ``users`` table exists in SQLite
- register_user                     – CREATE ACCOUNT / STORE ACCOUNT
- authenticate_user                 – LOGIN / VERIFY PASSWORD
- get_user_by_username              – profile look-up by username

The DB path defaults to the same ``data/tripwise.db`` used everywhere else in
the project, so users and trips are always stored in the same database file.
"""

import hashlib
import secrets
import sqlite3
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Default DB path (mirrors db.py so both modules use the same file)
# ---------------------------------------------------------------------------
_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = _ROOT / "data" / "tripwise.db"


# ---------------------------------------------------------------------------
# Password utilities
# ---------------------------------------------------------------------------

def hash_password(password: str, salt: str | None = None) -> str:
    """Return ``'<salt>:<hex-key>'`` using PBKDF2-HMAC-SHA256 (100 000 rounds).

    If *salt* is ``None`` a 16-byte cryptographically random salt is generated.
    """
    if salt is None:
        salt = secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt),
        100_000,
    )
    return f"{salt}:{key.hex()}"


def verify_password(stored_hash: str, password: str) -> bool:
    """Return ``True`` iff *password* matches the *stored_hash*.

    Uses :func:`secrets.compare_digest` to avoid timing-based side-channel
    attacks.
    """
    try:
        salt, key = stored_hash.split(":", 1)
        new_key = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt),
            100_000,
        )
        return secrets.compare_digest(key, new_key.hex())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Schema helper
# ---------------------------------------------------------------------------

def init_users_table(con: sqlite3.Connection) -> None:
    """Create the ``users`` table if it does not already exist."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS users (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            username      TEXT UNIQUE NOT NULL COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            full_name     TEXT,
            created_at    TEXT
        )"""
    )


# ---------------------------------------------------------------------------
# Public auth API
# ---------------------------------------------------------------------------

def register_user(
    username: str,
    password: str,
    full_name: str = "",
    db_path=DB_PATH,
) -> tuple[bool, str]:
    """Register a new user account (CREATE ACCOUNT / STORE ACCOUNT).

    Parameters
    ----------
    username:  Desired login name (≥ 3 chars, case-insensitive unique).
    password:  Plain-text password (≥ 4 chars); stored only as a salted hash.
    full_name: Optional display name; defaults to *username* when blank.
    db_path:   Path to the SQLite database file.

    Returns
    -------
    ``(True, success_message)`` or ``(False, error_message)``.
    """
    username = username.strip()
    if not username:
        return False, "Username cannot be empty."
    if len(username) < 3:
        return False, "Username must be at least 3 characters."
    if not password or len(password) < 4:
        return False, "Password must be at least 4 characters."

    pwd_hash = hash_password(password)
    now = datetime.now().isoformat(timespec="seconds")

    with sqlite3.connect(db_path) as con:
        init_users_table(con)
        try:
            con.execute(
                "INSERT INTO users (username, password_hash, full_name, created_at)"
                " VALUES (?, ?, ?, ?)",
                (username, pwd_hash, (full_name.strip() or username), now),
            )
            return True, f"Account '{username}' created successfully! Please log in."
        except sqlite3.IntegrityError:
            return False, f"Username '{username}' is already taken."
        except Exception as exc:
            return False, f"Registration failed: {exc}"


def authenticate_user(
    username: str,
    password: str,
    db_path=DB_PATH,
) -> tuple[bool, dict | str]:
    """Verify credentials for an existing user (LOGIN / VERIFY PASSWORD).

    Parameters
    ----------
    username: Account username (case-insensitive).
    password: Plain-text password to verify.
    db_path:  Path to the SQLite database file.

    Returns
    -------
    ``(True, user_dict)`` where *user_dict* has keys ``id``, ``username``,
    ``full_name``; or ``(False, error_message)`` on failure.
    """
    username = username.strip()
    if not username or not password:
        return False, "Please provide both username and password."

    with sqlite3.connect(db_path) as con:
        init_users_table(con)
        row = con.execute(
            "SELECT id, username, password_hash, full_name"
            " FROM users WHERE username=?",
            (username,),
        ).fetchone()

        if not row:
            return False, "Invalid username or password."

        user_id, uname, stored_hash, full_name = row
        if verify_password(stored_hash, password):
            return True, {
                "id": user_id,
                "username": uname,
                "full_name": full_name or uname,
            }
        return False, "Invalid username or password."


def get_user_by_username(username: str, db_path=DB_PATH) -> dict | None:
    """Return a profile dict for *username*, or ``None`` if not found.

    Keys: ``id``, ``username``, ``full_name``, ``created_at``.
    """
    with sqlite3.connect(db_path) as con:
        init_users_table(con)
        row = con.execute(
            "SELECT id, username, full_name, created_at"
            " FROM users WHERE username=?",
            (username,),
        ).fetchone()
    if row:
        return {
            "id": row[0],
            "username": row[1],
            "full_name": row[2],
            "created_at": row[3],
        }
    return None
