"""
tripwise/db.py
~~~~~~~~~~~~~~
Destination database: data/destinations.csv → SQLite → DataFrame.

Responsibilities
----------------
- init_db / load_attractions / _sync_bundled  – attraction data lifecycle
- validate_attractions / import_attractions   – user CSV upload
- reset_attractions                           – restore bundled data
- save_trip / list_trips                      – per-user saved trip persistence
- set_meta / get_multiplier                   – destination cost-level metadata

Authentication is handled by :mod:`tripwise.auth`; this module re-exports
its public symbols for backward-compatibility so callers may still do::

    from tripwise.db import register_user, authenticate_user
"""

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd

from .config import INTERESTS
# Re-export auth helpers so existing imports keep working unchanged
from .auth import (           # noqa: F401  (re-exported for callers)
    DB_PATH as _AUTH_DB_PATH,
    register_user,
    authenticate_user,
    get_user_by_username,
    hash_password,
    verify_password,
    init_users_table,
)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "data" / "destinations.csv"
DB_PATH = ROOT / "data" / "tripwise.db"

# ---------------------------------------------------------------------------
# Schema constants (used by app.py sidebar)
# ---------------------------------------------------------------------------
REQUIRED_COLS = [
    "destination", "name", "tags", "activity_type",
    "entry_cost", "rating", "visit_hours", "lat", "lon",
]
NUMERIC_COLS = ["entry_cost", "rating", "visit_hours", "lat", "lon"]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _csv_hash(csv_path=CSV_PATH) -> str:
    return hashlib.md5(Path(csv_path).read_bytes()).hexdigest()


def _kv_get(con: sqlite3.Connection, key: str):
    con.execute("CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)")
    row = con.execute("SELECT value FROM app_meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _kv_set(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("INSERT OR REPLACE INTO app_meta VALUES (?,?)", (key, value))


# ---------------------------------------------------------------------------
# Attraction data lifecycle
# ---------------------------------------------------------------------------

def _resolve_db(db_path):
    return DB_PATH if db_path is None else db_path


def init_db(csv_path=CSV_PATH, db_path=None):
    """Bootstrap the database from the bundled CSV."""
    db_path = _resolve_db(db_path)
    df = pd.read_csv(csv_path)
    with sqlite3.connect(db_path) as con:
        df.to_sql("attractions", con, if_exists="replace", index=False)
        _kv_set(con, "bundled_hash", _csv_hash(csv_path))
    return db_path


def _sync_bundled(db_path) -> None:
    """Add any new destinations from the bundled CSV that the DB is missing.

    Never overwrites or removes rows the user has stored manually.
    """
    h = _csv_hash()
    with sqlite3.connect(db_path) as con:
        if _kv_get(con, "bundled_hash") == h:
            return
        cur = pd.read_sql("SELECT * FROM attractions", con)
        bundled = pd.read_csv(CSV_PATH).drop(columns=["id"], errors="ignore")
        missing = bundled[~bundled["destination"].isin(cur["destination"])]
        if len(missing):
            merged = (
                pd.concat([cur.drop(columns=["id"], errors="ignore"), missing])
                .reset_index(drop=True)
            )
            merged.insert(0, "id", range(1, len(merged) + 1))
            merged.to_sql("attractions", con, if_exists="replace", index=False)
        _kv_set(con, "bundled_hash", h)


def load_attractions(db_path=None) -> pd.DataFrame:
    """Return the full attractions table as a DataFrame, initialising if needed."""
    db_path = _resolve_db(db_path)
    if not Path(db_path).exists():
        init_db(db_path=db_path)
    else:
        _sync_bundled(db_path)
    with sqlite3.connect(db_path) as con:
        return pd.read_sql("SELECT * FROM attractions", con)


# ---------------------------------------------------------------------------
# User-supplied attraction data
# ---------------------------------------------------------------------------

def validate_attractions(df: pd.DataFrame):
    """Return ``(clean_df, warnings)``.  Raises :exc:`ValueError` if unusable."""
    df = df.copy()
    df.columns = [c.strip().lower() for c in df.columns]
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError("Missing required column(s): " + ", ".join(missing))
    df = df[[c for c in df.columns if c in REQUIRED_COLS or c == "id"]]
    for c in NUMERIC_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    bad = df[df[NUMERIC_COLS + ["destination", "name", "tags"]].isna().any(axis=1)]
    if len(bad):
        raise ValueError(
            f"{len(bad)} row(s) have empty/non-numeric values "
            f"(first bad row: {bad.index[0] + 2} in the file)."
        )
    if (df["rating"] < 0).any() or (df["rating"] > 5).any():
        raise ValueError("rating must be between 0 and 5.")
    if (df["entry_cost"] < 0).any() or (df["visit_hours"] <= 0).any():
        raise ValueError("entry_cost must be >= 0 and visit_hours must be > 0.")
    for c in ["destination", "name", "tags", "activity_type"]:
        df[c] = df[c].astype(str).str.strip()
    df["tags"] = df["tags"].str.lower().str.replace(r"\s*\|\s*", "|", regex=True)
    unknown = sorted(
        {t for tags in df["tags"] for t in tags.split("|")} - set(INTERESTS)
    )
    warnings = []
    if unknown:
        warnings.append(
            "Ignored by the recommender (not in the interest list): " + ", ".join(unknown)
        )
    return df.drop(columns=["id"], errors="ignore"), warnings


def import_attractions(df: pd.DataFrame, mode: str = "merge", db_path=None):
    """Store validated user data.

    *mode* ``'merge'`` adds / updates rows by ``(destination, name)``.
    *mode* ``'replace'`` wipes the table first.

    Returns ``(rows_in_table, warnings)``.
    """
    db_path = _resolve_db(db_path)
    clean, warnings = validate_attractions(df)
    existing = (
        pd.DataFrame(columns=REQUIRED_COLS)
        if mode == "replace"
        else load_attractions(db_path)
    )
    existing = existing.drop(columns=["id"], errors="ignore")
    merged = (
        pd.concat([existing, clean])
        .drop_duplicates(["destination", "name"], keep="last")
        .reset_index(drop=True)
    )
    merged.insert(0, "id", range(1, len(merged) + 1))
    with sqlite3.connect(db_path) as con:
        merged.to_sql("attractions", con, if_exists="replace", index=False)
        _kv_set(con, "bundled_hash", _csv_hash())
    return len(merged), warnings


def reset_attractions(db_path=None):
    """Restore the database to the bundled ``data/destinations.csv`` state."""
    return init_db(db_path=_resolve_db(db_path))


# ---------------------------------------------------------------------------
# Saved trips (per-user)
# ---------------------------------------------------------------------------

def save_trip(
    inputs: dict,
    result: dict,
    db_path=None,
    username: str = "guest",
) -> int:
    """Persist a planned trip to ``saved_trips`` and return its row id.

    Parameters
    ----------
    inputs:   Dict with keys ``destination``, ``budget``, ``days``, ``people``,
              ``interests``, and optional ``origin``.
    result:   Return value of :func:`tripwise.planner.plan_trip`.
    db_path:  Path to the SQLite database file.
    username: Account that owns this trip; defaults to ``'guest'``.
    """
    db_path = _resolve_db(db_path)
    with sqlite3.connect(db_path) as con:
        con.execute(
            """CREATE TABLE IF NOT EXISTS saved_trips (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at     TEXT,
                username       TEXT,
                origin         TEXT,
                destination    TEXT,
                budget         REAL,
                days           INTEGER,
                people         INTEGER,
                interests      TEXT,
                stay           TEXT,
                transport      TEXT,
                local          TEXT,
                distance_km    REAL,
                estimated_total REAL,
                fits           INTEGER,
                places         TEXT,
                plan_json      TEXT
            )"""
        )
        # Migrate older tables that lack newer columns
        cols = [r[1] for r in con.execute("PRAGMA table_info(saved_trips)").fetchall()]
        if "username" not in cols:
            try:
                con.execute("ALTER TABLE saved_trips ADD COLUMN username TEXT DEFAULT 'guest'")
            except Exception:
                pass
        if "origin" not in cols:
            try:
                con.execute("ALTER TABLE saved_trips ADD COLUMN origin TEXT DEFAULT ''")
            except Exception:
                pass

        t = result["trip"]
        origin = (inputs.get("origin") or result.get("origin") or "").strip()
        cur = con.execute(
            "INSERT INTO saved_trips "
            "(created_at,username,origin,destination,budget,days,people,interests,"
            "stay,transport,local,distance_km,estimated_total,fits,places,plan_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                datetime.now().isoformat(timespec="seconds"),
                username or "guest",
                origin,
                inputs["destination"],
                inputs["budget"],
                inputs["days"],
                inputs["people"],
                ",".join(inputs["interests"]),
                t.stay,
                t.transport,
                t.local,
                t.distance_km,
                result["breakdown"]["TOTAL"],
                int(result["fits"]),
                ", ".join(result["places"]["name"]),
                json.dumps(
                    {
                        "origin": origin,
                        "breakdown": result["breakdown"],
                        "itinerary": result["itinerary"],
                        "changes": result["changes"],
                    },
                    default=float,
                ),
            ),
        )
        return cur.lastrowid


def list_trips(db_path=None, username: str | None = None) -> pd.DataFrame:
    """Return saved trips as a DataFrame.

    If *username* is given, only that user's trips are returned.
    If *username* is ``None``, all trips are returned (admin view).
    """
    db_path = _resolve_db(db_path)
    with sqlite3.connect(db_path) as con:
        try:
            cols = [r[1] for r in con.execute("PRAGMA table_info(saved_trips)").fetchall()]
            if not cols:
                return pd.DataFrame()
            origin_sel = "origin," if "origin" in cols else ""
            select = (
                f"SELECT id,created_at,username,{origin_sel}destination,budget,days,people,"
                "interests,distance_km,estimated_total,fits,places FROM saved_trips"
            )
            if "username" in cols and username is not None:
                return pd.read_sql(
                    select + " WHERE username=? ORDER BY id DESC",
                    con,
                    params=(username,),
                )
            if "username" in cols:
                return pd.read_sql(select + " ORDER BY id DESC", con)
            # Legacy table without username column
            return pd.read_sql(
                "SELECT id,created_at,destination,budget,days,people,"
                "interests,estimated_total,fits,places FROM saved_trips ORDER BY id DESC",
                con,
            )
        except Exception:
            return pd.DataFrame()


# ---------------------------------------------------------------------------
# Destination metadata & custom destinations
# ---------------------------------------------------------------------------

def set_meta(destination: str, country: str, multiplier: float, db_path=None) -> None:
    """Persist the cost-level multiplier for a destination fetched online or created by user."""
    db_path = _resolve_db(db_path)
    with sqlite3.connect(db_path) as con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS destination_meta "
            "(destination TEXT PRIMARY KEY, country TEXT, multiplier REAL)"
        )
        con.execute(
            "INSERT OR REPLACE INTO destination_meta VALUES (?,?,?)",
            (destination, country, float(multiplier)),
        )


def get_multiplier(destination: str, db_path=None) -> float | None:
    """Return the stored price-level multiplier for *destination*, or ``None``."""
    db_path = _resolve_db(db_path)
    if not Path(db_path).exists():
        return None
    with sqlite3.connect(db_path) as con:
        try:
            row = con.execute(
                "SELECT multiplier FROM destination_meta WHERE destination=?",
                (destination,),
            ).fetchone()
        except sqlite3.OperationalError:
            return None
    return row[0] if row else None


def save_custom_destination(
    destination: str,
    rows,
    multiplier: float = 1.0,
    country: str = "",
    db_path=None,
) -> tuple[int, list[str]]:
    """Validate and save a user-created destination and its attractions into SQLite."""
    db_path = _resolve_db(db_path)
    dest = " ".join(str(destination).split())
    if not dest:
        raise ValueError("Destination name is required.")
    df = rows.copy() if isinstance(rows, pd.DataFrame) else pd.DataFrame(rows)
    if df.empty:
        raise ValueError("Add at least one place/attraction before saving.")
    df["destination"] = dest
    total_rows, warnings = import_attractions(df, mode="merge", db_path=db_path)
    set_meta(dest, country, multiplier, db_path=db_path)
    return total_rows, warnings


def delete_destination(destination: str, db_path=None) -> int:
    """Remove all attractions and metadata for *destination* from SQLite."""
    db_path = _resolve_db(db_path)
    if not Path(db_path).exists():
        return 0
    with sqlite3.connect(db_path) as con:
        cur = con.execute("DELETE FROM attractions WHERE destination=?", (destination,))
        deleted = cur.rowcount or 0
        try:
            con.execute("DELETE FROM destination_meta WHERE destination=?", (destination,))
        except sqlite3.OperationalError:
            pass
        _kv_set(con, "bundled_hash", _csv_hash())
    return deleted


def save_geocode(place: str, lat: float, lon: float, db_path=None) -> None:
    """Cache geocoded coordinates for a city/origin in SQLite."""
    db_path = _resolve_db(db_path)
    name = place.strip()
    if not name:
        return
    with sqlite3.connect(db_path) as con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS geocode_cache "
            "(place TEXT PRIMARY KEY COLLATE NOCASE, lat REAL, lon REAL)"
        )
        con.execute(
            "INSERT OR REPLACE INTO geocode_cache VALUES (?,?,?)",
            (name, float(lat), float(lon)),
        )


def load_geocode_cache(db_path=None) -> dict[str, tuple[float, float]]:
    """Return cached ``{place: (lat, lon)}`` entries from SQLite."""
    db_path = _resolve_db(db_path)
    if not Path(db_path).exists():
        return {}
    with sqlite3.connect(db_path) as con:
        try:
            rows = con.execute("SELECT place, lat, lon FROM geocode_cache").fetchall()
            return {r[0]: (float(r[1]), float(r[2])) for r in rows}
        except sqlite3.OperationalError:
            return {}
