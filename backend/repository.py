"""Unified persistence layer for the attendance backend.

Two backends are supported:

* **PostgreSQL** (production / college server) - selected with
  ``FRS_DATABASE_URL=postgresql://user:password@host:5432/dbname`` or the
  standard ``DATABASE_URL`` variable.
* **SQLite** (zero-config local development and the automated test suite) -
  used when no PostgreSQL URL is configured. It reuses the existing
  ``idverify.store.Store`` tables so desktop data is preserved.

Both backends expose the same repository API and the same person/attendance
store interface that :class:`idverify.engine.IdentitySystem` expects, so the
existing OCR and OpenCV face-recognition code runs unchanged on either.

All timestamps are stored as UTC ISO-8601 text (``YYYY-MM-DDTHH:MM:SS+00:00``),
which sorts correctly with plain text comparison in both databases.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

from idverify.store import AttendanceLog, Person, Store as SqliteIdentityStore, VerificationLog
from idverify.util import ensure_dir


class RepositoryError(RuntimeError):
    """Base class for storage errors."""


class DuplicateStudentError(RepositoryError):
    """Username or student ID already exists."""


class DuplicateAttendanceError(RepositoryError):
    """Attendance was already recorded for this day/session."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def utc_iso(moment: Optional[datetime] = None) -> str:
    value = moment or utc_now()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _pack(vector: Optional[np.ndarray]) -> Optional[bytes]:
    if vector is None:
        return None
    return np.asarray(vector, dtype=np.float32).ravel().tobytes()


def _unpack(blob: Optional[bytes]) -> Optional[np.ndarray]:
    if not blob:
        return None
    return np.frombuffer(bytes(blob), dtype=np.float32)


def _loads_list(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _as_iso(value: Any) -> Any:
    """Normalise datetime/timestamp values returned by a driver to UTC ISO text."""
    if isinstance(value, datetime):
        return utc_iso(value)
    return value


@dataclass
class AttendanceContext:
    """Extra QR/GPS audit fields for one attendance row."""

    verification_method: str = "face"
    qr_session_id: Optional[str] = None
    gps_distance_m: Optional[float] = None
    gps_accuracy_m: Optional[float] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None


APP_TABLES_SQLITE = """
CREATE TABLE IF NOT EXISTS app_users (
  id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','student')),
  student_id TEXT UNIQUE, full_name TEXT, active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, last_login_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_app_users_student ON app_users(student_id);
CREATE TABLE IF NOT EXISTS attendance_daily_guard (
  student_id TEXT NOT NULL, attendance_date TEXT NOT NULL,
  attendance_id INTEGER NOT NULL, PRIMARY KEY(student_id, attendance_date)
);
CREATE TABLE IF NOT EXISTS qr_sessions (
  id TEXT PRIMARY KEY, label TEXT NOT NULL, token_jti TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  latitude REAL NOT NULL, longitude REAL NOT NULL, radius_m REAL NOT NULL,
  created_by TEXT
);
CREATE TABLE IF NOT EXISTS qr_attendance_guard (
  session_id TEXT NOT NULL, student_id TEXT NOT NULL, attendance_id INTEGER NOT NULL,
  PRIMARY KEY(session_id, student_id)
);
"""

APP_TABLES_POSTGRES = """
CREATE TABLE IF NOT EXISTS app_users (
  id SERIAL PRIMARY KEY, username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','student')),
  student_id TEXT UNIQUE, full_name TEXT, active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, last_login_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_app_users_student ON app_users(student_id);
CREATE TABLE IF NOT EXISTS attendance_daily_guard (
  student_id TEXT NOT NULL, attendance_date TEXT NOT NULL,
  attendance_id INTEGER NOT NULL, PRIMARY KEY(student_id, attendance_date)
);
CREATE TABLE IF NOT EXISTS qr_sessions (
  id TEXT PRIMARY KEY, label TEXT NOT NULL, token_jti TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL, expires_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  latitude DOUBLE PRECISION NOT NULL, longitude DOUBLE PRECISION NOT NULL,
  radius_m DOUBLE PRECISION NOT NULL, created_by TEXT
);
CREATE TABLE IF NOT EXISTS qr_attendance_guard (
  session_id TEXT NOT NULL, student_id TEXT NOT NULL, attendance_id INTEGER NOT NULL,
  PRIMARY KEY(session_id, student_id)
);
"""

IDENTITY_TABLES_POSTGRES = """
CREATE TABLE IF NOT EXISTS persons (
  id SERIAL PRIMARY KEY, id_number TEXT NOT NULL UNIQUE, full_name TEXT,
  date_of_birth TEXT, date_of_expiry TEXT, sex TEXT, nationality TEXT,
  embedding BYTEA NOT NULL, card_embedding BYTEA, portrait_path TEXT,
  card_path TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_persons_id_number ON persons(id_number);
CREATE TABLE IF NOT EXISTS verifications (
  id SERIAL PRIMARY KEY, created_at TEXT NOT NULL, result TEXT NOT NULL,
  id_number TEXT, full_name TEXT, enrolled INTEGER NOT NULL DEFAULT 0,
  live_vs_card DOUBLE PRECISION, live_vs_enrolled DOUBLE PRECISION,
  card_expired INTEGER, reasons TEXT, warnings TEXT,
  source TEXT DEFAULT 'face', person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_verifications_at ON verifications(created_at DESC);
CREATE TABLE IF NOT EXISTS attendances (
  id SERIAL PRIMARY KEY, created_at TEXT NOT NULL, result TEXT NOT NULL,
  id_number TEXT, full_name TEXT, enrolled INTEGER NOT NULL DEFAULT 0,
  live_vs_card DOUBLE PRECISION, live_vs_enrolled DOUBLE PRECISION,
  card_expired INTEGER, reasons TEXT, warnings TEXT, card_path TEXT, face_path TEXT,
  qr_session_id TEXT, gps_distance_m DOUBLE PRECISION, gps_accuracy_m DOUBLE PRECISION,
  latitude DOUBLE PRECISION, longitude DOUBLE PRECISION,
  verification_method TEXT DEFAULT 'face'
);
CREATE INDEX IF NOT EXISTS idx_attendances_at ON attendances(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_attendances_student ON attendances(id_number);
"""

_ATTENDANCE_EXTRA_COLUMNS = {
    "qr_session_id": "TEXT",
    "gps_distance_m": "DOUBLE PRECISION",
    "gps_accuracy_m": "DOUBLE PRECISION",
    "latitude": "DOUBLE PRECISION",
    "longitude": "DOUBLE PRECISION",
    "verification_method": "TEXT DEFAULT 'face'",
}


class _Connection:
    """Tiny DB-API wrapper that accepts ``?`` placeholders on both backends."""

    def __init__(self, dialect: str, conn: Any, lock: threading.RLock) -> None:
        self.dialect = dialect
        self.conn = conn
        self.lock = lock

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.dialect == "postgresql" else sql

    def execute(self, sql: str, params: tuple = ()):
        cur = self.conn.cursor()
        cur.execute(self._sql(sql), tuple(params))
        return cur

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        try:
            self.conn.rollback()
        except Exception:  # pragma: no cover - best effort
            pass


class Repository:
    """Shared repository for PostgreSQL and SQLite."""

    def __init__(
        self,
        data_home: Path,
        database_url: Optional[str] = None,
        images_dir: Optional[str] = None,
    ) -> None:
        self.data_home = ensure_dir(Path(data_home))
        self.images_dir = ensure_dir(Path(images_dir) if images_dir else self.data_home / "images")
        self.home = self.data_home
        self._lock = threading.RLock()
        url = (database_url or "").strip()
        if url.lower().startswith(("postgres://", "postgresql://")):
            self.dialect = "postgresql"
            self._connect_postgres(url)
            self.db_path = "postgresql"
        else:
            self.dialect = "sqlite"
            self._connect_sqlite()
            self.db_path = str(self.data_home / "idverify.db")
        self._init_schema()

    # ------------------------------------------------------------------ #
    # Connections and schema
    # ------------------------------------------------------------------ #
    def _connect_postgres(self, url: str) -> None:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:  # pragma: no cover - depends on deployment
            raise RepositoryError(
                "psycopg is required for PostgreSQL. Install backend/requirements.txt."
            ) from exc
        self._psycopg = psycopg
        self._dict_row = dict_row
        try:
            raw = psycopg.connect(url, row_factory=dict_row)
        except Exception as exc:
            raise RepositoryError(f"Cannot connect to PostgreSQL: {exc}") from exc
        self._db = _Connection("postgresql", raw, self._lock)

    def _connect_sqlite(self) -> None:
        # Reuse the desktop store's schema for persons/verifications/attendances.
        self._sqlite_identity = SqliteIdentityStore(self.data_home)
        raw = self._sqlite_identity._conn
        raw.row_factory = sqlite3.Row
        self._db = _Connection("sqlite", raw, self._lock)
        self._sqlite_identity._conn = raw  # type: ignore[assignment]

    def _init_schema(self) -> None:
        with self._lock:
            if self.dialect == "postgresql":
                raw = self._db.conn
                with raw.cursor() as cur:
                    cur.execute(IDENTITY_TABLES_POSTGRES)
                    cur.execute(APP_TABLES_POSTGRES)
                    # Additive migrations for databases created by older builds.
                    cur.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'attendances'"
                    )
                    cols = {r["column_name"] for r in cur.fetchall()}
                    for col, ddl in _ATTENDANCE_EXTRA_COLUMNS.items():
                        if col not in cols:
                            cur.execute(f"ALTER TABLE attendances ADD COLUMN {col} {ddl}")
                    cur.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'app_users'"
                    )
                    user_cols = {r["column_name"] for r in cur.fetchall()}
                    if "full_name" not in user_cols:
                        cur.execute("ALTER TABLE app_users ADD COLUMN full_name TEXT")
                    if "last_login_at" not in user_cols:
                        cur.execute("ALTER TABLE app_users ADD COLUMN last_login_at TEXT")
                    cur.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'qr_sessions'"
                    )
                    qr_cols = {r["column_name"] for r in cur.fetchall()}
                    if "created_by" not in qr_cols:
                        cur.execute("ALTER TABLE qr_sessions ADD COLUMN created_by TEXT")
                raw.commit()
            else:
                conn = self._db.conn
                conn.executescript(APP_TABLES_SQLITE)
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(attendances)")}
                for col, ddl in _ATTENDANCE_EXTRA_COLUMNS.items():
                    if col not in cols:
                        conn.execute(f"ALTER TABLE attendances ADD COLUMN {col} {ddl}")
                user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(app_users)")}
                if "full_name" not in user_cols:
                    conn.execute("ALTER TABLE app_users ADD COLUMN full_name TEXT")
                if "last_login_at" not in user_cols:
                    conn.execute("ALTER TABLE app_users ADD COLUMN last_login_at TEXT")
                qr_cols = {r["name"] for r in conn.execute("PRAGMA table_info(qr_sessions)")}
                if "created_by" not in qr_cols:
                    conn.execute("ALTER TABLE qr_sessions ADD COLUMN created_by TEXT")
                conn.commit()

    # ------------------------------------------------------------------ #
    # Row helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _user(row: Any) -> Optional[dict]:
        if row is None:
            return None
        data = dict(row)
        data["active"] = bool(data.get("active", 0))
        return data

    @staticmethod
    def _attendance_row(row: Any) -> dict:
        data = dict(row)
        for key in ("created_at", "expires_at", "updated_at", "last_login_at"):
            if key in data:
                data[key] = _as_iso(data[key])
        data["enrolled"] = bool(data.get("enrolled", 0))
        if data.get("active") is not None:
            data["active"] = bool(data["active"])
        return data

    # ------------------------------------------------------------------ #
    # Users / auth
    # ------------------------------------------------------------------ #
    def ensure_admin(self, username: str, password_hash: str) -> bool:
        with self._lock:
            row = self._db.execute("SELECT id FROM app_users WHERE username=?", (username,)).fetchone()
            if row:
                return False
            self._db.execute(
                "INSERT INTO app_users(username,password_hash,role,full_name,active,created_at) "
                "VALUES(?,?,?,?,1,?)",
                (username, password_hash, "admin", "Administrator", utc_iso()),
            )
            self._db.commit()
            return True

    def get_user_by_username(self, username: str) -> Optional[dict]:
        with self._lock:
            row = self._db.execute("SELECT * FROM app_users WHERE username=?", (username,)).fetchone()
        return self._user(row)

    def get_user_by_id(self, user_id: Any) -> Optional[dict]:
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        with self._lock:
            row = self._db.execute("SELECT * FROM app_users WHERE id=?", (uid,)).fetchone()
        return self._user(row)

    def touch_login(self, user_id: int) -> None:
        with self._lock:
            self._db.execute("UPDATE app_users SET last_login_at=? WHERE id=?", (utc_iso(), user_id))
            self._db.commit()

    def update_password(self, user_id: int, password_hash: str) -> None:
        with self._lock:
            self._db.execute("UPDATE app_users SET password_hash=? WHERE id=?", (password_hash, user_id))
            self._db.commit()

    def create_student(
        self, student_id: str, full_name: str, username: str, password_hash: str
    ) -> dict:
        with self._lock:
            existing = self._db.execute(
                "SELECT id FROM app_users WHERE username=? OR student_id=?",
                (username, student_id),
            ).fetchone()
            if existing:
                raise DuplicateStudentError("Username or student ID already exists")
            cur = self._db.execute(
                "INSERT INTO app_users(username,password_hash,role,student_id,full_name,active,created_at) "
                "VALUES(?,?,?,?,?,1,?) RETURNING id",
                (username, password_hash, "student", student_id, full_name, utc_iso()),
            )
            new_id = cur.fetchone()["id"]
            self._db.commit()
        return {"id": new_id, "student_id": student_id, "username": username, "full_name": full_name}

    def list_students(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT u.username, u.student_id, u.full_name AS login_full_name, u.active, "
                "u.created_at, u.last_login_at, p.full_name AS card_full_name, p.updated_at, "
                "CASE WHEN p.id IS NOT NULL THEN 1 ELSE 0 END AS enrolled "
                "FROM app_users u LEFT JOIN persons p ON p.id_number = u.student_id "
                "WHERE u.role='student' ORDER BY u.student_id"
            ).fetchall()
        out: list[dict] = []
        for row in rows:
            item = self._attendance_row(row)
            item["full_name"] = item.get("card_full_name") or item.get("login_full_name")
            item["enrolled"] = bool(item.get("enrolled"))
            item["active"] = bool(item.get("active"))
            out.append(item)
        return out

    def get_student(self, student_id: str) -> Optional[dict]:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM app_users WHERE role='student' AND student_id=?", (student_id,)
            ).fetchone()
        return self._user(row)

    def set_student_active(self, student_id: str, active: bool) -> bool:
        with self._lock:
            cur = self._db.execute(
                "UPDATE app_users SET active=? WHERE role='student' AND student_id=?",
                (1 if active else 0, student_id),
            )
            self._db.commit()
            return cur.rowcount > 0

    def reset_student_password(self, student_id: str, password_hash: str) -> bool:
        with self._lock:
            cur = self._db.execute(
                "UPDATE app_users SET password_hash=? WHERE role='student' AND student_id=?",
                (password_hash, student_id),
            )
            self._db.commit()
            return cur.rowcount > 0

    def delete_student(self, student_id: str) -> bool:
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM app_users WHERE role='student' AND student_id=?", (student_id,)
            )
            self.delete_person(student_id)
            self._db.commit()
            return cur.rowcount > 0

    def count_active_students(self) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*) AS n FROM app_users WHERE role='student' AND active=1"
            ).fetchone()
        return int(dict(row)["n"])

    def update_login_full_name(self, student_id: str, full_name: Optional[str]) -> None:
        if not full_name:
            return
        with self._lock:
            self._db.execute(
                "UPDATE app_users SET full_name=? WHERE role='student' AND student_id=? "
                "AND (full_name IS NULL OR full_name='')",
                (full_name, student_id),
            )
            self._db.commit()

    def normalize_student_id(self, old_id: str, new_id: str) -> None:
        if old_id == new_id:
            return
        with self._lock:
            self._db.execute(
                "UPDATE app_users SET student_id=? WHERE student_id=?", (new_id, old_id)
            )
            self._db.commit()

    # ------------------------------------------------------------------ #
    # Persons (IdentitySystem store-compatible interface)
    # ------------------------------------------------------------------ #
    def get_person(self, id_number: str) -> Optional[Person]:
        if not id_number:
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM persons WHERE id_number=?", (id_number,)
            ).fetchone()
        return self._row_to_person(row) if row else None

    def list_persons(self) -> list[Person]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM persons ORDER BY updated_at DESC").fetchall()
        return [self._row_to_person(r) for r in rows]

    def count_persons(self) -> int:
        with self._lock:
            row = self._db.execute("SELECT COUNT(*) AS n FROM persons").fetchone()
        return int(dict(row)["n"])

    def upsert_person(self, person: Person) -> Person:
        stamp = utc_iso()
        with self._lock:
            existing = self.get_person(person.id_number)
            if existing is None:
                cur = self._db.execute(
                    "INSERT INTO persons (id_number, full_name, date_of_birth, date_of_expiry, "
                    "sex, nationality, embedding, card_embedding, portrait_path, card_path, "
                    "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
                    (
                        person.id_number, person.full_name, person.date_of_birth,
                        person.date_of_expiry, person.sex, person.nationality,
                        _pack(person.embedding), _pack(person.card_embedding),
                        person.portrait_path, person.card_path, stamp, stamp,
                    ),
                )
                person.row_id = cur.fetchone()["id"]
                person.created_at = stamp
            else:
                self._db.execute(
                    "UPDATE persons SET full_name=?, date_of_birth=?, date_of_expiry=?, "
                    "sex=?, nationality=?, embedding=?, card_embedding=?, portrait_path=?, "
                    "card_path=?, updated_at=? WHERE id_number=?",
                    (
                        person.full_name, person.date_of_birth, person.date_of_expiry,
                        person.sex, person.nationality, _pack(person.embedding),
                        _pack(person.card_embedding), person.portrait_path,
                        person.card_path, stamp, person.id_number,
                    ),
                )
                person.row_id = existing.row_id
                person.created_at = existing.created_at
            person.updated_at = stamp
            self._db.commit()
        return person

    def delete_person(self, id_number: str) -> bool:
        with self._lock:
            cur = self._db.execute("DELETE FROM persons WHERE id_number=?", (id_number,))
            self._db.commit()
            return cur.rowcount > 0

    def log_verification(self, entry: VerificationLog) -> int:
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO verifications (created_at, result, id_number, full_name, enrolled, "
                "live_vs_card, live_vs_enrolled, card_expired, reasons, warnings, source, person_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL) RETURNING id",
                (
                    _as_iso(entry.created_at) or utc_iso(), entry.result, entry.id_number,
                    entry.full_name, int(entry.enrolled),
                    None if entry.live_vs_card is None else round(float(entry.live_vs_card), 6),
                    None if entry.live_vs_enrolled is None else round(float(entry.live_vs_enrolled), 6),
                    None if entry.card_expired is None else int(entry.card_expired),
                    json.dumps(entry.reasons), json.dumps(entry.warnings), entry.source or "face",
                ),
            )
            new_id = cur.fetchone()["id"]
            self._db.commit()
        entry.row_id = new_id
        return new_id

    def recent_verifications(self, limit: int = 50) -> list[VerificationLog]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM verifications ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
        out: list[VerificationLog] = []
        for row in rows:
            r = dict(row)
            out.append(
                VerificationLog(
                    row_id=r["id"], created_at=_as_iso(r["created_at"]), result=r["result"],
                    id_number=r["id_number"], full_name=r["full_name"],
                    enrolled=bool(r["enrolled"]), live_vs_card=r["live_vs_card"],
                    live_vs_enrolled=r["live_vs_enrolled"],
                    card_expired=bool(r["card_expired"]) if r["card_expired"] is not None else None,
                    reasons=_loads_list(r["reasons"]), warnings=_loads_list(r["warnings"]),
                    source=r.get("source") or "face",
                )
            )
        return out

    @staticmethod
    def _row_to_person(row: Any) -> Person:
        r = dict(row)
        return Person(
            row_id=r["id"], id_number=r["id_number"], full_name=r["full_name"],
            date_of_birth=r["date_of_birth"], date_of_expiry=r["date_of_expiry"],
            sex=r["sex"], nationality=r["nationality"],
            embedding=_unpack(r["embedding"]), card_embedding=_unpack(r["card_embedding"]),
            portrait_path=r["portrait_path"], card_path=r["card_path"],
            created_at=_as_iso(r["created_at"]), updated_at=_as_iso(r["updated_at"]),
        )

    def close(self) -> None:
        with self._lock:
            try:
                self._db.conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    # Attendance
    # ------------------------------------------------------------------ #
    def _insert_attendance(self, entry: AttendanceLog, ctx: AttendanceContext) -> int:
        cur = self._db.execute(
            "INSERT INTO attendances (created_at, result, id_number, full_name, enrolled, "
            "live_vs_card, live_vs_enrolled, card_expired, reasons, warnings, card_path, "
            "face_path, qr_session_id, gps_distance_m, gps_accuracy_m, latitude, longitude, "
            "verification_method) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
            (
                _as_iso(entry.created_at) or utc_iso(), entry.result, entry.id_number,
                entry.full_name, int(entry.enrolled),
                None if entry.live_vs_card is None else round(float(entry.live_vs_card), 6),
                None if entry.live_vs_enrolled is None else round(float(entry.live_vs_enrolled), 6),
                None if entry.card_expired is None else int(entry.card_expired),
                json.dumps(entry.reasons), json.dumps(entry.warnings),
                entry.card_path, entry.face_path, ctx.qr_session_id, ctx.gps_distance_m,
                ctx.gps_accuracy_m, ctx.latitude, ctx.longitude, ctx.verification_method,
            ),
        )
        return cur.fetchone()["id"]

    def log_attendance(self, entry: AttendanceLog) -> int:
        with self._lock:
            new_id = self._insert_attendance(entry, AttendanceContext())
            self._db.commit()
        entry.row_id = new_id
        return new_id

    def record_attendance(
        self,
        entry: AttendanceLog,
        ctx: AttendanceContext,
        *,
        daily_guard: bool = False,
        attendance_date: Optional[str] = None,
    ) -> int:
        """Atomically insert an attendance row, enforcing duplicate guards."""
        with self._lock:
            try:
                if ctx.qr_session_id:
                    dup = self._db.execute(
                        "SELECT attendance_id FROM qr_attendance_guard WHERE session_id=? AND student_id=?",
                        (ctx.qr_session_id, entry.id_number),
                    ).fetchone()
                    if dup:
                        raise DuplicateAttendanceError(
                            "Attendance is already recorded for this class session"
                        )
                if daily_guard:
                    dup = self._db.execute(
                        "SELECT attendance_id FROM attendance_daily_guard "
                        "WHERE student_id=? AND attendance_date=?",
                        (entry.id_number, attendance_date),
                    ).fetchone()
                    if dup:
                        raise DuplicateAttendanceError(
                            "Attendance has already been recorded for today"
                        )
                new_id = self._insert_attendance(entry, ctx)
                if ctx.qr_session_id:
                    self._db.execute(
                        "INSERT INTO qr_attendance_guard(session_id, student_id, attendance_id) "
                        "VALUES(?,?,?)",
                        (ctx.qr_session_id, entry.id_number, new_id),
                    )
                if daily_guard:
                    self._db.execute(
                        "INSERT INTO attendance_daily_guard(student_id, attendance_date, attendance_id) "
                        "VALUES(?,?,?)",
                        (entry.id_number, attendance_date, new_id),
                    )
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        entry.row_id = new_id
        return new_id

    def student_history(self, student_id: str, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT a.id, a.created_at, a.result, a.live_vs_enrolled, a.verification_method, "
                "a.qr_session_id, a.gps_distance_m, q.label AS session_label "
                "FROM attendances a LEFT JOIN qr_sessions q ON q.id = a.qr_session_id "
                "WHERE a.id_number=? ORDER BY a.created_at DESC, a.id DESC LIMIT ?",
                (student_id, int(limit)),
            ).fetchall()
        return [self._attendance_row(r) for r in rows]

    def student_summary(self, student_id: str) -> dict:
        history = self.student_history(student_id, limit=10000)
        present = [r for r in history if r.get("result") == "VERIFIED"]
        days = sorted({str(r["created_at"])[:10] for r in present})
        return {
            "total_records": len(history),
            "present_days": len(days),
            "last_present_at": present[0]["created_at"] if present else None,
            "first_present_at": present[-1]["created_at"] if present else None,
        }

    def admin_attendance(
        self,
        *,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        student_id: Optional[str] = None,
        method: Optional[str] = None,
        result: Optional[str] = None,
        limit: int = 1000,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if date_from:
            clauses.append("a.created_at >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("a.created_at < ?")
            params.append(date_to)
        if student_id:
            clauses.append("a.id_number = ?")
            params.append(student_id)
        if method:
            clauses.append("COALESCE(a.verification_method,'face') = ?")
            params.append(method)
        if result:
            clauses.append("a.result = ?")
            params.append(result)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = (
            "SELECT a.*, q.label AS session_label FROM attendances a "
            "LEFT JOIN qr_sessions q ON q.id = a.qr_session_id"
            + where
            + " ORDER BY a.created_at DESC, a.id DESC LIMIT ?"
        )
        params.append(int(limit))
        with self._lock:
            rows = self._db.execute(sql, tuple(params)).fetchall()
        out = []
        for row in rows:
            item = self._attendance_row(row)
            item["verification_method"] = item.get("verification_method") or "face"
            out.append(item)
        return out

    def dashboard(self, today_start: str, tomorrow_start: str) -> dict:
        with self._lock:
            total = self._db.execute(
                "SELECT COUNT(*) AS n FROM app_users WHERE role='student' AND active=1"
            ).fetchone()
            enrolled = self._db.execute(
                "SELECT COUNT(*) AS n FROM persons p JOIN app_users u "
                "ON u.student_id = p.id_number AND u.role='student' AND u.active=1"
            ).fetchone()
            present = self._db.execute(
                "SELECT COUNT(DISTINCT id_number) AS n FROM attendances "
                "WHERE created_at >= ? AND created_at < ? AND result='VERIFIED'",
                (today_start, tomorrow_start),
            ).fetchone()
            recent = self._db.execute(
                "SELECT a.id, a.created_at, a.id_number, a.full_name, a.result, "
                "a.live_vs_enrolled, a.verification_method, a.gps_distance_m, "
                "q.label AS session_label FROM attendances a "
                "LEFT JOIN qr_sessions q ON q.id = a.qr_session_id "
                "ORDER BY a.created_at DESC, a.id DESC LIMIT 30"
            ).fetchall()
            active_qr = self._db.execute(
                "SELECT COUNT(*) AS n FROM qr_sessions WHERE active=1 AND expires_at > ?",
                (utc_iso(),),
            ).fetchone()
        total_n = int(dict(total)["n"])
        present_n = int(dict(present)["n"])
        return {
            "total_students": total_n,
            "enrolled_students": int(dict(enrolled)["n"]),
            "present_today": present_n,
            "absent_today": max(total_n - present_n, 0),
            "active_qr_sessions": int(dict(active_qr)["n"]),
            "recent": [self._attendance_row(r) for r in recent],
        }

    def report_summary(self, start_iso: str, end_iso: str, local_tz: Any = None) -> dict:
        """Attendance summary for the UTC range, grouped by local calendar day."""
        with self._lock:
            students = self._db.execute(
                "SELECT u.student_id, COALESCE(p.full_name, u.full_name, '') AS full_name "
                "FROM app_users u LEFT JOIN persons p ON p.id_number=u.student_id "
                "WHERE u.role='student' AND u.active=1 ORDER BY u.student_id"
            ).fetchall()
            rows = self._db.execute(
                "SELECT id_number, created_at, result FROM attendances "
                "WHERE created_at >= ? AND created_at < ? ORDER BY created_at",
                (start_iso, end_iso),
            ).fetchall()
            per_day_rows = self._db.execute(
                "SELECT created_at, id_number FROM attendances "
                "WHERE created_at >= ? AND created_at < ? AND result='VERIFIED'",
                (start_iso, end_iso),
            ).fetchall()
        per_student: dict[str, set[str]] = {}
        day_counts: dict[str, set[str]] = {}
        local_tz = local_tz or datetime.now().astimezone().tzinfo or timezone.utc
        for row in rows:
            item = dict(row)
            if item["result"] == "VERIFIED" and item["id_number"]:
                moment = parse_iso(item["created_at"])
                day = moment.astimezone(local_tz).date().isoformat() if moment else str(item["created_at"])[:10]
                per_student.setdefault(item["id_number"], set()).add(day)
                day_counts.setdefault(day, set()).add(item["id_number"])
        student_rows = []
        present_slots = 0
        for stu in students:
            s = dict(stu)
            days = sorted(per_student.get(s["student_id"], set()))
            present_slots += len(days)
            student_rows.append({
                "student_id": s["student_id"],
                "full_name": s["full_name"],
                "present_days": len(days),
                "last_present_on": days[-1] if days else None,
            })
        total_students = len(student_rows)
        class_days = len(day_counts)
        possible = max(class_days, 1) * total_students
        return {
            "date_from": start_iso[:10],
            "date_to": end_iso[:10],
            "total_students": total_students,
            "class_days": class_days,
            "total_verified_records": sum(1 for r in rows if dict(r)["result"] == "VERIFIED"),
            "attendance_percent": round((present_slots / possible) * 100, 1) if total_students else 0.0,
            "daily": [
                {"date": d, "present": len(ids)}
                for d, ids in sorted(day_counts.items())
            ],
            "students": student_rows,
        }

    # ------------------------------------------------------------------ #
    # QR sessions
    # ------------------------------------------------------------------ #
    def create_qr_session(
        self,
        session_id: str,
        label: str,
        token_jti: str,
        created_at: str,
        expires_at: str,
        latitude: float,
        longitude: float,
        radius_m: float,
        created_by: Optional[str],
    ) -> dict:
        with self._lock:
            self._db.execute(
                "INSERT INTO qr_sessions(id,label,token_jti,created_at,expires_at,active,"
                "latitude,longitude,radius_m,created_by) VALUES(?,?,?,?,?,1,?,?,?,?)",
                (session_id, label, token_jti, created_at, expires_at, latitude, longitude, radius_m, created_by),
            )
            self._db.commit()
        return {
            "session_id": session_id, "id": session_id, "label": label, "token_jti": token_jti,
            "created_at": created_at, "expires_at": expires_at, "active": True,
            "latitude": latitude, "longitude": longitude, "radius_m": radius_m,
            "created_by": created_by,
        }

    def list_qr_sessions(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT q.id, q.label, q.created_at, q.expires_at, q.active, q.latitude, "
                "q.longitude, q.radius_m, q.created_by, "
                "(SELECT COUNT(*) FROM qr_attendance_guard g WHERE g.session_id=q.id) AS attendance_count "
                "FROM qr_sessions q ORDER BY q.created_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        out = []
        now = utc_now()
        for row in rows:
            item = self._attendance_row(row)
            expires = parse_iso(item.get("expires_at"))
            expired = bool(expires and expires <= now)
            item["expired"] = expired
            item["usable"] = bool(item.get("active")) and not expired
            item["status"] = "active" if item["usable"] else ("expired" if expired else "deactivated")
            out.append(item)
        return out

    def get_qr_session(self, session_id: Optional[str], jti: Optional[str] = None) -> Optional[dict]:
        if not session_id:
            return None
        with self._lock:
            if jti is not None:
                row = self._db.execute(
                    "SELECT * FROM qr_sessions WHERE id=? AND token_jti=?", (session_id, jti)
                ).fetchone()
            else:
                row = self._db.execute(
                    "SELECT * FROM qr_sessions WHERE id=?", (session_id,)
                ).fetchone()
        return self._attendance_row(row) if row else None

    def deactivate_qr_session(self, session_id: str) -> bool:
        with self._lock:
            cur = self._db.execute(
                "UPDATE qr_sessions SET active=0 WHERE id=?", (session_id,)
            )
            self._db.commit()
            return cur.rowcount > 0

    def count_qr_attendance(self, session_id: str) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*) AS n FROM qr_attendance_guard WHERE session_id=?", (session_id,)
            ).fetchone()
        return int(dict(row)["n"])
