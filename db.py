import sqlite3
import json
from datetime import datetime
from typing import Optional, List, Dict, Any


class Database:
    def __init__(self, path: str):
        self.path = path
        self._init()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init(self):
        with self._conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    discord_id      INTEGER PRIMARY KEY,
                    zipcode         TEXT NOT NULL,
                    lat             REAL NOT NULL,
                    lon             REAL NOT NULL,
                    current_group   INTEGER,
                    zip_last_changed TEXT
                );

                CREATE TABLE IF NOT EXISTS groups (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id  INTEGER,
                    role_id     INTEGER,
                    name        TEXT,
                    center_lat  REAL,
                    center_lon  REAL,
                    radius_km   REAL,
                    member_ids  TEXT,       -- JSON array of discord_ids
                    status      TEXT DEFAULT 'active',   -- active | archived | deleted
                    archived_at TEXT,
                    destroy_at  TEXT,
                    created_at  TEXT DEFAULT (datetime('now'))
                );
            """)

    # ── Users ──────────────────────────────────────────────────────────────

    def get_user(self, discord_id: int) -> Optional[Dict]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE discord_id = ?", (discord_id,)
            ).fetchone()
            return dict(row) if row else None

    def upsert_user(self, discord_id: int, zipcode: str, lat: float, lon: float):
        now = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.execute("""
                INSERT INTO users (discord_id, zipcode, lat, lon, zip_last_changed)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(discord_id) DO UPDATE SET
                    zipcode = excluded.zipcode,
                    lat = excluded.lat,
                    lon = excluded.lon,
                    zip_last_changed = excluded.zip_last_changed
            """, (discord_id, zipcode, lat, lon, now))

    def remove_user(self, discord_id: int):
        with self._conn() as conn:
            conn.execute("DELETE FROM users WHERE discord_id = ?", (discord_id,))

    def get_all_users(self) -> List[Dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM users").fetchall()
            return [dict(r) for r in rows]

    def clear_all_user_groups(self):
        with self._conn() as conn:
            conn.execute("UPDATE users SET current_group = NULL")

    def set_user_group(self, discord_ids: List[int], group_id: int):
        with self._conn() as conn:
            conn.executemany(
                "UPDATE users SET current_group = ? WHERE discord_id = ?",
                [(group_id, uid) for uid in discord_ids]
            )

    # ── Groups ─────────────────────────────────────────────────────────────

    def create_group(
        self, channel_id: int, role_id: int, name: str,
        center_lat: float, center_lon: float, radius_km: float,
        member_ids: List[int]
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute("""
                INSERT INTO groups (channel_id, role_id, name, center_lat, center_lon, radius_km, member_ids)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (channel_id, role_id, name, center_lat, center_lon, radius_km,
                  json.dumps(member_ids)))
            return cur.lastrowid

    def get_group(self, group_id: int) -> Optional[Dict]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM groups WHERE id = ?", (group_id,)
            ).fetchone()
            return dict(row) if row else None

    def update_group_stats(self, group_id: int, center_lat: float, center_lon: float, radius_km: float):
        with self._conn() as conn:
            conn.execute(
                "UPDATE groups SET center_lat = ?, center_lon = ?, radius_km = ? WHERE id = ?",
                (center_lat, center_lon, radius_km, group_id)
            )

    def update_group_members(self, group_id: int, member_ids: List[int]):
        with self._conn() as conn:
            conn.execute(
                "UPDATE groups SET member_ids = ? WHERE id = ?",
                (json.dumps(member_ids), group_id)
            )

    def get_active_groups(self) -> List[Dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM groups WHERE status = 'active'"
            ).fetchall()
            return [dict(r) for r in rows]

    def archive_group(self, group_id: int, destroy_at: str):
        now = datetime.utcnow().isoformat()
        with self._conn() as conn:
            conn.execute("""
                UPDATE groups SET status = 'archived', archived_at = ?, destroy_at = ?
                WHERE id = ?
            """, (now, destroy_at, group_id))

    def get_expired_groups(self, now_iso: str) -> List[Dict]:
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT * FROM groups
                WHERE status = 'archived' AND destroy_at <= ?
            """, (now_iso,)).fetchall()
            return [dict(r) for r in rows]

    def get_all_groups_by_status(self, status: str) -> List[Dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM groups WHERE status = ?", (status,)
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_group(self, group_id: int):

        with self._conn() as conn:
            conn.execute(
                "UPDATE groups SET status = 'deleted' WHERE id = ?", (group_id,)
            )
