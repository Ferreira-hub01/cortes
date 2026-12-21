"""Local growth-profile storage.

The application supplies its database path or an existing sqlite3.Connection.
Call init(db) once at startup. This module stores only profile preferences and
manually entered follower observations; it does not request remote metrics.
When passed a connection, it leaves that connection open and preserves any
outer transaction. Use a connection (not a path) for an in-memory database.
"""
from __future__ import annotations

import os
import re
import sqlite3
import time
import unicodedata
from contextlib import contextmanager

DEFAULT_PROFILES = (
    ("masculino", "Masculino"),
    ("feminino", "Feminino"),
    ("achadinhos", "Achadinhos"),
)
DEFAULT_TARGET = 1000
DEFAULT_DAILY_LIMIT = 4
_MAX_INTEGER = 2**63 - 1

_ProfileDB = str | os.PathLike | sqlite3.Connection
_COLUMNS = """p.id, p.slug, p.name, p.handle, p.daily_limit, p.buffer_channel_id,
              p.paused, p.target, p.created_at, p.updated_at,
              f.followers, f.captured_at AS followers_at"""
_SELECT = f"""
SELECT {_COLUMNS}
FROM growth_profiles p
LEFT JOIN growth_profile_followers f ON f.id = (
    SELECT s.id FROM growth_profile_followers s
    WHERE s.profile_id = p.id
    ORDER BY s.captured_at DESC, s.id DESC LIMIT 1
)
"""


@contextmanager
def _connection(db: _ProfileDB, write: bool = False):
    owned = not isinstance(db, sqlite3.Connection)
    c = sqlite3.connect(os.fspath(db), timeout=30) if owned else db
    try:
        if owned:
            c.execute("PRAGMA foreign_keys=ON")
        if not write:
            yield c
            return
        nested = c.in_transaction
        if nested:
            c.execute("SAVEPOINT growth_profiles_operation")
        else:
            c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            if nested:
                c.execute("RELEASE SAVEPOINT growth_profiles_operation")
            else:
                c.commit()
        except BaseException:
            if nested:
                c.execute("ROLLBACK TO SAVEPOINT growth_profiles_operation")
                c.execute("RELEASE SAVEPOINT growth_profiles_operation")
            else:
                c.rollback()
            raise
    finally:
        if owned:
            c.close()


def init(db: _ProfileDB) -> list[dict]:
    """Create namespaced tables and the three inactive defaults, idempotently."""
    with _connection(db, write=True) as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS growth_profiles (
                id INTEGER PRIMARY KEY,
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                handle TEXT NOT NULL DEFAULT '',
                daily_limit INTEGER NOT NULL DEFAULT 4 CHECK(daily_limit BETWEEN 4 AND 6),
                buffer_channel_id TEXT UNIQUE,
                paused INTEGER NOT NULL DEFAULT 1 CHECK(paused IN (0, 1)),
                target INTEGER NOT NULL DEFAULT 1000 CHECK(target > 0),
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                CHECK(paused = 1 OR buffer_channel_id IS NOT NULL)
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS growth_profile_followers (
                id INTEGER PRIMARY KEY,
                profile_id INTEGER NOT NULL REFERENCES growth_profiles(id),
                followers INTEGER NOT NULL CHECK(followers >= 0),
                captured_at INTEGER NOT NULL CHECK(captured_at >= 0),
                recorded_at INTEGER NOT NULL
            )
        """)
        c.execute("""
            CREATE INDEX IF NOT EXISTS growth_followers_latest
            ON growth_profile_followers(profile_id, captured_at DESC, id DESC)
        """)
        now = int(time.time())
        c.executemany("""
            INSERT INTO growth_profiles (slug, name, created_at, updated_at)
            VALUES (?, ?, ?, ?) ON CONFLICT(slug) DO NOTHING
        """, [(slug, name, now, now) for slug, name in DEFAULT_PROFILES])
        return _profiles(c)


def _as_dict(cursor, row) -> dict:
    result = dict(zip((d[0] for d in cursor.description), row))
    result["paused"] = bool(result["paused"])
    return result


def _profiles(c) -> list[dict]:
    cursor = c.execute(_SELECT + " ORDER BY p.id")
    return [_as_dict(cursor, row) for row in cursor.fetchall()]


def _identifier(value):
    # Integer IDs are the primary keys shared with the queue. Slugs are stable
    # lookup aliases, including the defaults used by the product radar.
    if isinstance(value, bool):
        raise ValueError("Perfil inválido")
    if isinstance(value, int):
        return "p.id", _integer(value, "Perfil", 1)
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return "p.id", _integer(value, "Perfil", 1)
    return "p.slug", _slug(value)


def _profile(c, profile_id) -> dict:
    column, identifier = _identifier(profile_id)
    # column is selected exclusively from the two fixed SQL identifiers above.
    cursor = c.execute(_SELECT + f" WHERE {column} = ?", (identifier,))
    row = cursor.fetchone()
    if row is None:
        raise ValueError("Perfil não encontrado")
    return _as_dict(cursor, row)


def list_profiles(db: _ProfileDB) -> list[dict]:
    """Return profile settings and latest manual snapshot; missing values are None."""
    with _connection(db) as c:
        return _profiles(c)


def get_profile(db: _ProfileDB, profile_id: int | str) -> dict:
    """Get a profile by integer ID or stable slug; raises ValueError if absent."""
    with _connection(db) as c:
        return _profile(c, profile_id)


def _integer(value, label, min_value=0, max_value=_MAX_INTEGER) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        value = int(value)
    if type(value) is not int or not min_value <= value <= max_value:
        raise ValueError(f"{label}: informe um número inteiro entre {min_value} e {max_value}")
    return value


def _text(value, label, max_length, optional=False) -> str:
    if not isinstance(value, str) or any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ValueError(f"{label} inválido")
    value = value.strip()
    if len(value) > max_length or (not optional and not value):
        raise ValueError(f"{label} inválido")
    return value


def _slug(value) -> str:
    value = _text(value, "Identificador do perfil", 64).lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value):
        raise ValueError("Identificador do perfil: use letras, números, hífen ou sublinhado")
    return value


def _slug_from_name(value) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    normalized = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")
    return _slug(normalized[:64].rstrip("-"))


def _handle(value) -> str:
    value = _text(value, "Usuário", 80, optional=True)
    if value and not re.fullmatch(r"@?[A-Za-z0-9_.-]+", value):
        raise ValueError("Usuário inválido; informe apenas o @perfil, sem link")
    return value


def _channel(value) -> str | None:
    if value is None:
        return None
    value = _text(value, "Canal Buffer", 256, optional=True)
    if not value:
        return None
    if any(ch.isspace() for ch in value):
        raise ValueError("Canal Buffer inválido")
    return value


def _pause(value) -> bool:
    if type(value) is not bool:
        raise ValueError("Estado pausado inválido")
    return value


def _validate_fields(values) -> dict:
    out = dict(
        name=_text(values["name"], "Nome do perfil", 100),
        handle=_handle(values["handle"]),
        daily_limit=_integer(values["daily_limit"], "Limite diário", 4, 6),
        buffer_channel_id=_channel(values["buffer_channel_id"]),
        paused=_pause(values["paused"]),
        target=_integer(values["target"], "Meta de seguidores", 1),
    )
    if not out["paused"] and not out["buffer_channel_id"]:
        raise ValueError("Vincule um canal Buffer antes de ativar o perfil")
    return out


def _check_channel(c, channel_id, exclude_id=None):
    if channel_id is None:
        return
    row = c.execute(
        "SELECT id FROM growth_profiles WHERE buffer_channel_id = ?", (channel_id,)
    ).fetchone()
    if row is not None and row[0] != exclude_id:
        raise ValueError("Canal Buffer já vinculado a outro perfil")


def _check_rebind(c, profile_id):
    # The sibling publication-queue module creates this table later. Prevent
    # changing account identity after ANY queue history, including completed
    # or cancelled entries, without requiring the queue module at startup.
    has_queue = c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='growth_publication_queue'"
    ).fetchone()
    if has_queue and c.execute(
        "SELECT 1 FROM growth_publication_queue WHERE profile_id = ? LIMIT 1", (profile_id,)
    ).fetchone():
        raise ValueError("Canal não pode ser alterado: o perfil já possui histórico na fila")


def create_profile(
    db: _ProfileDB, *, name: str, slug: str | None = None, handle: str = "",
    daily_limit: int = DEFAULT_DAILY_LIMIT, buffer_channel_id: str | None = None,
    paused: bool = True, target: int = DEFAULT_TARGET,
) -> dict:
    """Register one new profile; validates limits, unique binding and stable slug."""
    values = _validate_fields(locals())
    slug = _slug_from_name(values["name"]) if slug is None else _slug(slug)
    with _connection(db, write=True) as c:
        if c.execute("SELECT 1 FROM growth_profiles WHERE slug = ?", (slug,)).fetchone():
            raise ValueError("Identificador de perfil já cadastrado")
        _check_channel(c, values["buffer_channel_id"])
        now = int(time.time())
        cursor = c.execute("""
            INSERT INTO growth_profiles
            (slug, name, handle, daily_limit, buffer_channel_id, paused, target,
             created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (slug, values["name"], values["handle"], values["daily_limit"],
              values["buffer_channel_id"], int(values["paused"]), values["target"], now, now))
        return _profile(c, cursor.lastrowid)


def update_profile(db: _ProfileDB, profile_id: int | str, **fields) -> dict:
    """Edit profile settings; IDs/slugs and manual observations cannot be overwritten."""
    allowed = {"name", "handle", "daily_limit", "buffer_channel_id", "paused", "target"}
    if set(fields) - allowed:
        raise ValueError("Campo de perfil inválido ou imutável")
    with _connection(db, write=True) as c:
        previous = _profile(c, profile_id)
        values = _validate_fields({**previous, **fields})
        if values["buffer_channel_id"] != previous["buffer_channel_id"]:
            _check_rebind(c, previous["id"])
        _check_channel(c, values["buffer_channel_id"], exclude_id=previous["id"])
        if not fields:
            return previous
        c.execute("""
            UPDATE growth_profiles SET name=?, handle=?, daily_limit=?, buffer_channel_id=?,
                paused=?, target=?, updated_at=? WHERE id=?
        """, (values["name"], values["handle"], values["daily_limit"],
              values["buffer_channel_id"], int(values["paused"]), values["target"],
              int(time.time()), previous["id"]))
        return _profile(c, previous["id"])


def record_followers(db: _ProfileDB, profile_id: int | str, followers: int, *, captured_at: int | None = None) -> dict:
    """Append a manually observed follower count (epoch seconds; zero is valid).

    An older observation may be added later without overriding the newer count.
    Omit captured_at to timestamp the observation at the current time.
    """
    followers = _integer(followers, "Seguidores")
    now = int(time.time())
    captured_at = now if captured_at is None else _integer(captured_at, "Horário da observação", 0, now)
    with _connection(db, write=True) as c:
        profile = _profile(c, profile_id)
        c.execute("""
            INSERT INTO growth_profile_followers(profile_id, followers, captured_at, recorded_at)
            VALUES (?, ?, ?, ?)
        """, (profile["id"], followers, captured_at, now))
        return _summary(_profile(c, profile["id"]))


def followers_history(db: _ProfileDB, profile_id: int | str) -> list[dict]:
    """Return manual observations in chronological order."""
    with _connection(db) as c:
        profile = _profile(c, profile_id)
        cursor = c.execute("""
            SELECT id, followers, captured_at, recorded_at FROM growth_profile_followers
            WHERE profile_id=? ORDER BY captured_at, id
        """, (profile["id"],))
        return [dict(zip((d[0] for d in cursor.description), row)) for row in cursor.fetchall()]


def _summary(profile: dict) -> dict:
    count = profile["followers"]
    target = profile["target"]
    return {
        **profile,
        "connected": profile["buffer_channel_id"] is not None,
        "has_followers_snapshot": count is not None,
        "followers_source": "manual" if count is not None else None,
        "remaining": max(0, target - count) if count is not None else None,
        "progress_pct": min(100.0, round(100 * count / target, 2)) if count is not None else None,
        "target_reached": count >= target if count is not None else None,
    }


def profile_summary(db: _ProfileDB, profile_id: int | str) -> dict:
    return _summary(get_profile(db, profile_id))


def list_summaries(db: _ProfileDB) -> list[dict]:
    return [_summary(profile) for profile in list_profiles(db)]
