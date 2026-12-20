"""College FRS attendance API.

Persistence uses PostgreSQL when ``FRS_DATABASE_URL`` (or ``DATABASE_URL``) is
set, and falls back to SQLite for local development and the test suite.
Face verification uses the existing OpenCV YuNet + SFace models in ``models/``
and the existing OCR card reader in the ``idverify`` package.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import logging
import math
import os
import re
import secrets
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import jwt
import numpy as np
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

from idverify import config
from idverify.face import FaceError
from idverify.store import AttendanceLog

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

logger = logging.getLogger("frs")
logging.basicConfig(level=os.getenv("FRS_LOG_LEVEL", "INFO"))


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


DATA_HOME = Path(os.getenv("FRS_DATA_HOME", str(ROOT / "data"))).resolve()
DATA_HOME.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("FRS_DATABASE_URL") or os.getenv("DATABASE_URL") or ""

IS_PRODUCTION = os.getenv("FRS_ENV", "development").lower() == "production"
SECRET = os.getenv("FRS_JWT_SECRET", "")
if len(SECRET) < 32:
    # Dev-only generated secret. Set FRS_JWT_SECRET to a stable random value in deployment.
    SECRET = secrets.token_urlsafe(48)
    if IS_PRODUCTION:
        raise RuntimeError("FRS_JWT_SECRET must be set to at least 32 characters in production")
ADMIN_USER = os.getenv("FRS_ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("FRS_ADMIN_PASSWORD", "ChangeMe123!")
if IS_PRODUCTION and (
    not os.getenv("FRS_ADMIN_PASSWORD")
    or ADMIN_PASSWORD == "ChangeMe123!"
    or len(ADMIN_PASSWORD) < 12
):
    raise RuntimeError("FRS_ADMIN_PASSWORD must be set to a strong password (12+ characters) in production")
TOKEN_HOURS = _env_int("FRS_TOKEN_HOURS", 12)
QR_SIGNING_SECRET = os.getenv("FRS_QR_SECRET", SECRET)
if len(QR_SIGNING_SECRET) < 32:
    QR_SIGNING_SECRET = SECRET
QR_MAX_GPS_ACCURACY_M = _env_float("FRS_QR_MAX_GPS_ACCURACY_M", 50)
QR_ISSUER = "college-frs"
MAX_UPLOAD_BYTES = _env_int("FRS_MAX_UPLOAD_MB", 10) * 1024 * 1024
CORS_ORIGINS = [o.strip() for o in os.getenv(
    "FRS_CORS_ORIGINS", "http://localhost:8080,http://127.0.0.1:8080,http://localhost:5500,http://127.0.0.1:5500"
).split(",") if o.strip()]

try:
    LOCAL_TZ = ZoneInfo(os.getenv("FRS_TIMEZONE", "")) if os.getenv("FRS_TIMEZONE") else datetime.now().astimezone().tzinfo
except Exception:
    LOCAL_TZ = datetime.now().astimezone().tzinfo or timezone.utc


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return salt.hex() + ":" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split(":", 1)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), 310_000
        ).hex()
        return hmac.compare_digest(actual, digest_hex)
    except (ValueError, TypeError):
        return False


def validate_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    if len(password) > 128:
        raise ValueError("Password must be at most 128 characters")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ValueError("Password must contain at least one letter and one number")
    return password


def local_day_bounds(day: date) -> tuple[str, str]:
    """Return UTC ISO bounds [start, end) for a local calendar day."""
    start_local = datetime(day.year, day.month, day.day, tzinfo=LOCAL_TZ)
    end_local = start_local + timedelta(days=1)
    return (
        start_local.astimezone(timezone.utc).isoformat(timespec="seconds"),
        end_local.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


def local_today_iso() -> str:
    return datetime.now(LOCAL_TZ).date().isoformat()


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_date_param(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise HTTPException(422, f"{name} must use YYYY-MM-DD format")


def csv_safe(value) -> str:
    """Neutralise spreadsheet formula prefixes in exported text cells."""
    if value is None:
        return ""
    text = str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #
# Imported after env setup so FRS_DATA_HOME is applied.
from backend.repository import (  # noqa: E402
    AttendanceContext,
    DuplicateAttendanceError,
    DuplicateStudentError,
    Repository,
    RepositoryError,
    parse_iso,
)

IMAGE_DIR = os.getenv("FRS_IMAGE_DIR") or None

try:
    repo = Repository(DATA_HOME, database_url=DATABASE_URL, images_dir=IMAGE_DIR)
except RepositoryError as exc:  # pragma: no cover - deployment error
    logger.error("Database initialisation failed: %s", exc)
    raise

if repo.ensure_admin(ADMIN_USER, hash_password(ADMIN_PASSWORD)):
    logger.warning("Created administrator account '%s'. Change FRS_ADMIN_PASSWORD before deployment.", ADMIN_USER)


def get_face_engine():
    global face_engine
    with _engine_lock:
        if face_engine is None:
            from idverify.face import FaceEngine

            face_engine = FaceEngine()
        return face_engine


face_engine = None
_engine_lock = threading.Lock()
# Backwards-compatible alias used by older tests/imports.
store = repo

bearer = HTTPBearer(auto_error=False)
app = FastAPI(title="College FRS Attendance API", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(RequestValidationError)
async def validation_handler(_: Request, exc: RequestValidationError):
    problems = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()) if p not in ("body", "query", "path"))
        problems.append(f"{loc}: {err.get('msg')}" if loc else str(err.get("msg")))
    return JSONResponse(status_code=422, content={"detail": "; ".join(problems) or "Invalid request"})


@app.exception_handler(RepositoryError)
async def repository_handler(_: Request, exc: RepositoryError):
    logger.exception("Database failure")
    return JSONResponse(status_code=503, content={"detail": "Database is temporarily unavailable"})


@app.exception_handler(Exception)
async def unhandled_handler(_: Request, exc: Exception):
    logger.exception("Unhandled API error")
    return JSONResponse(status_code=500, content={"detail": "Unexpected server error"})


# --------------------------------------------------------------------------- #
# Schemas
# --------------------------------------------------------------------------- #
class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _strong(cls, value: str) -> str:
        return validate_password(value)


class StudentBody(BaseModel):
    student_id: str = Field(min_length=1, max_length=64)
    full_name: str = Field(min_length=1, max_length=160)
    username: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("student_id")
    @classmethod
    def _sid(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9._/\-]{0,63}", cleaned):
            raise ValueError("Student ID may contain letters, numbers and . _ / - only")
        return cleaned

    @field_validator("full_name")
    @classmethod
    def _name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Full name is required")
        return cleaned

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        cleaned = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9._\-]{3,80}", cleaned):
            raise ValueError("Username may contain letters, numbers and . _ - only (3-80 characters)")
        return cleaned

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        return validate_password(value)


class QRSessionBody(BaseModel):
    label: str = Field(default="Class attendance", min_length=1, max_length=120)
    duration_minutes: int = Field(default=10, ge=1, le=120)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    radius_m: float = Field(default=100, ge=20, le=2000)


class ResetPasswordBody(BaseModel):
    password: str = Field(min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        return validate_password(value)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def create_access_token(user: dict) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "sub": str(user["id"]),
            "role": user["role"],
            "iat": now,
            "exp": now + TOKEN_HOURS * 3600,
            "jti": secrets.token_urlsafe(12),
        },
        SECRET,
        algorithm="HS256",
    )


def get_user(creds: HTTPAuthorizationCredentials = Depends(bearer)) -> dict:
    if not creds:
        raise HTTPException(401, "Sign in required")
    try:
        data = jwt.decode(creds.credentials, SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid or expired session")
    user = repo.get_user_by_id(data.get("sub"))
    if not user or not user.get("active"):
        raise HTTPException(401, "Account is unavailable")
    return user


def admin(user: dict = Depends(get_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Administrator access required")
    return user


def student(user: dict = Depends(get_user)) -> dict:
    if user["role"] != "student":
        raise HTTPException(403, "Student access required")
    if not user.get("student_id"):
        raise HTTPException(409, "Your account is not linked to a student record")
    return user


async def read_image_upload(upload: UploadFile, label: str):
    raw = await upload.read(MAX_UPLOAD_BYTES + 1)
    if not raw:
        raise HTTPException(422, f"{label} is required")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"{label} must be under {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    import cv2

    image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise HTTPException(400, f"{label} is not a valid image")
    return image


def verify_live_face(image, enrolled_person) -> float:
    """Compare a live capture with the enrolled face using the OpenCV SFace model."""
    try:
        engine = get_face_engine()
        live = engine.embed(image, single=True, min_face_px=config.MIN_FACE_PX)
        return float(engine.similarity(live.vector, enrolled_person.embedding))
    except FaceError as exc:
        raise HTTPException(422, str(exc))
    except Exception:  # model missing, decode errors, etc.
        logger.exception("Face engine failure")
        raise HTTPException(503, "Face verification service is unavailable. Try again later.")


# Simple in-memory login throttling: 8 failed attempts per account/client in 10 min.
_login_failures: dict[str, list[float]] = {}
_login_lock = threading.Lock()
LOGIN_WINDOW = 600
LOGIN_MAX_FAILURES = 8


def _login_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}|{username.strip().lower()}"


def _check_login_allowed(key: str) -> None:
    now = time.time()
    with _login_lock:
        fails = [t for t in _login_failures.get(key, []) if now - t < LOGIN_WINDOW]
        _login_failures[key] = fails
        if len(fails) >= LOGIN_MAX_FAILURES:
            wait = int(LOGIN_WINDOW - (now - fails[-1])) + 1
            raise HTTPException(429, f"Too many failed sign-in attempts. Try again in {wait} seconds.")


def _record_login_failure(key: str) -> None:
    with _login_lock:
        _login_failures.setdefault(key, []).append(time.time())


def _clear_login_failures(key: str) -> None:
    with _login_lock:
        _login_failures.pop(key, None)


# --------------------------------------------------------------------------- #
# Health and authentication
# --------------------------------------------------------------------------- #
@app.get("/api/health")
def health():
    models_ok = all(
        (config.models_dir() / n).is_file()
        for n in (config.DETECTOR_FILE, config.RECOGNIZER_FILE)
    )
    return {
        "status": "ok",
        "service": "college-frs-attendance",
        "database": repo.dialect,
        "face_models_present": models_ok,
        "version": app.version,
    }


# Friendly alias used by the Android helper script.
@app.get("/health")
def health_alias():
    return health()


@app.post("/api/auth/login")
def login(body: LoginBody, request: Request):
    username = body.username.strip()
    key = _login_key(request, username)
    _check_login_allowed(key)
    user = repo.get_user_by_username(username)
    if not user or not user.get("active") or not verify_password(body.password, user["password_hash"]):
        _record_login_failure(key)
        raise HTTPException(401, "Incorrect username or password")
    _clear_login_failures(key)
    repo.touch_login(user["id"])
    token = create_access_token(user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": TOKEN_HOURS * 3600,
        "role": user["role"],
        "username": user["username"],
        "student_id": user["student_id"],
        "full_name": user.get("full_name"),
    }


@app.get("/api/auth/me")
def auth_me(user: dict = Depends(get_user)):
    return {
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "student_id": user.get("student_id"),
        "full_name": user.get("full_name"),
    }


@app.post("/api/auth/change-password")
def change_password(body: ChangePasswordBody, user: dict = Depends(get_user)):
    if not verify_password(body.current_password, user["password_hash"]):
        raise HTTPException(400, "Current password is incorrect")
    if body.current_password == body.new_password:
        raise HTTPException(400, "New password must be different from the current password")
    repo.update_password(user["id"], hash_password(body.new_password))
    return {"message": "Password updated"}


# --------------------------------------------------------------------------- #
# Admin: students and face enrollment
# --------------------------------------------------------------------------- #
@app.post("/api/admin/students", status_code=201)
def create_student(body: StudentBody, admin_user: dict = Depends(admin)):
    with repo._lock:
        existing_user = repo.get_student(body.student_id)
        if existing_user:
            raise HTTPException(409, "Student ID already has a login account")
        if repo.get_person(body.student_id):
            raise HTTPException(409, "Student ID already enrolled in face database")
        try:
            created = repo.create_student(
                body.student_id, body.full_name, body.username, hash_password(body.password)
            )
        except DuplicateStudentError as exc:
            raise HTTPException(409, str(exc))
    return {
        "message": "Student login created. Enroll their face next.",
        "student_id": created["student_id"],
        "username": created["username"],
        "full_name": created["full_name"],
    }


@app.get("/api/admin/students")
def list_students(_: dict = Depends(admin)):
    return repo.list_students()


@app.post("/api/admin/students/{student_id}/activate")
def activate_student(student_id: str, _: dict = Depends(admin)):
    if not repo.set_student_active(student_id, True):
        raise HTTPException(404, "Student not found")
    return {"status": "active", "student_id": student_id}


@app.post("/api/admin/students/{student_id}/deactivate")
def deactivate_student(student_id: str, _: dict = Depends(admin)):
    if not repo.set_student_active(student_id, False):
        raise HTTPException(404, "Student not found")
    return {"status": "deactivated", "student_id": student_id}


@app.post("/api/admin/students/{student_id}/reset-password")
def reset_student_password(student_id: str, body: ResetPasswordBody, _: dict = Depends(admin)):
    if not repo.reset_student_password(student_id, hash_password(body.password)):
        raise HTTPException(404, "Student not found")
    return {"status": "password_reset", "student_id": student_id}


@app.delete("/api/admin/students/{student_id}")
def delete_student(student_id: str, _: dict = Depends(admin)):
    if not repo.delete_student(student_id):
        raise HTTPException(404, "Student not found")
    return {"status": "deleted", "student_id": student_id}


@app.post("/api/admin/students/{student_id}/enroll")
async def enroll_student(
    student_id: str,
    card: UploadFile = File(...),
    live_face: UploadFile = File(...),
    _: dict = Depends(admin),
):
    """Read the ID card with OCR, match the live face to the card, and enroll."""
    student_id = student_id.strip()
    account = repo.get_student(student_id)
    if not account:
        # Allow matching a differently-cased ID, but never enroll an unknown student.
        raise HTTPException(404, "Create the student login before enrolling a face")
    card_img = await read_image_upload(card, "ID card image")
    face_img = await read_image_upload(live_face, "Live face image")
    scanned_id: Optional[str] = None
    previous_person = None
    try:
        from idverify.engine import EnrollError, IdentitySystem

        system = IdentitySystem(home=DATA_HOME, store=repo)
        # If the card reads a different ID than the route account, refuse before writing.
        scan = system.reader.scan(card_img)
        scanned_id = (scan.fields.id_number or "").strip()
        if not scanned_id:
            raise HTTPException(
                422,
                "Could not read an ID number from the card: "
                + (", ".join(scan.warnings) or "no text found"),
            )
        if scanned_id.upper() != student_id.upper():
            raise HTTPException(
                400, "ID read from card does not match the supplied student ID"
            )
        previous_person = repo.get_person(scanned_id)
        result = system.enroll(card_img, face_img)
        if result.id_number.strip().upper() != student_id.upper():
            if previous_person is not None:
                repo.upsert_person(previous_person)
            else:
                repo.delete_person(result.id_number)
            raise HTTPException(400, "ID read from card does not match the supplied student ID")
        if result.id_number != student_id:
            repo.normalize_student_id(student_id, result.id_number)
        repo.update_login_full_name(result.id_number, result.full_name)
        return {
            "message": "Face enrolled",
            "student_id": result.id_number,
            "full_name": result.full_name,
            "card_match_score": round(float(result.live_vs_card), 4),
        }
    except HTTPException:
        raise
    except EnrollError as exc:
        raise HTTPException(422, str(exc))
    except FaceError as exc:
        raise HTTPException(422, str(exc))
    except Exception:
        logger.exception("Enrollment failed")
        raise HTTPException(422, "Enrollment failed. Check the images and try again.")


# --------------------------------------------------------------------------- #
# Admin: QR sessions
# --------------------------------------------------------------------------- #
@app.post("/api/admin/qr-sessions", status_code=201)
def create_qr_session(body: QRSessionBody, admin_user: dict = Depends(admin)):
    """Create a signed, short-lived QR session tied to an administrator-set venue."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    session_id = uuid.uuid4().hex
    jti = secrets.token_urlsafe(24)
    label = " ".join(body.label.split())
    expires = now + timedelta(minutes=body.duration_minutes)
    payload = {
        "typ": "attendance_qr",
        "iss": QR_ISSUER,
        "sid": session_id,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
    }
    qr_token = jwt.encode(payload, QR_SIGNING_SECRET, algorithm="HS256")
    created_at_iso = now.isoformat(timespec="seconds")
    expires_at_iso = expires.isoformat(timespec="seconds")
    repo.create_qr_session(
        session_id=session_id,
        label=label,
        token_jti=jti,
        created_at=created_at_iso,
        expires_at=expires_at_iso,
        latitude=body.latitude,
        longitude=body.longitude,
        radius_m=body.radius_m,
        created_by=admin_user["username"],
    )
    import qrcode

    image = qrcode.make(qr_token)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return {
        "session_id": session_id,
        "label": label,
        "qr_token": qr_token,
        "qr_png_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
        "created_at": created_at_iso,
        "expires_at": expires_at_iso,
        "radius_m": body.radius_m,
        "latitude": body.latitude,
        "longitude": body.longitude,
    }


@app.get("/api/admin/qr-sessions")
def list_qr_sessions(_: dict = Depends(admin)):
    return repo.list_qr_sessions()


@app.get("/api/admin/qr-sessions/{session_id}")
def get_qr_session(session_id: str, _: dict = Depends(admin)):
    session = repo.get_qr_session(session_id)
    if not session:
        raise HTTPException(404, "QR session not found")
    session["attendance_count"] = repo.count_qr_attendance(session_id)
    return session


@app.post("/api/admin/qr-sessions/{session_id}/deactivate")
def deactivate_qr_session(session_id: str, _: dict = Depends(admin)):
    if not repo.deactivate_qr_session(session_id):
        raise HTTPException(404, "QR session not found")
    return {"status": "deactivated", "session_id": session_id}


# --------------------------------------------------------------------------- #
# Student: attendance
# --------------------------------------------------------------------------- #
@app.post("/api/student/attendance/qr")
async def mark_qr_attendance(
    qr_token: str = Form(...),
    latitude: float = Form(...),
    longitude: float = Form(...),
    accuracy_m: float = Form(...),
    live_face: UploadFile = File(...),
    user: dict = Depends(student),
):
    """Require a valid admin QR, GPS inside the venue radius, and an enrolled-face match."""
    student_id = user.get("student_id")
    if not student_id:
        raise HTTPException(409, "Your account is not linked to a student record")
    if not all(math.isfinite(v) for v in (latitude, longitude, accuracy_m)) or not (
        -90 <= latitude <= 90 and -180 <= longitude <= 180
    ):
        raise HTTPException(422, "Invalid GPS coordinates")
    if accuracy_m <= 0 or accuracy_m > QR_MAX_GPS_ACCURACY_M:
        raise HTTPException(
            403,
            f"GPS accuracy must be within {QR_MAX_GPS_ACCURACY_M:.0f} metres. Try again outdoors.",
        )
    try:
        payload = jwt.decode(
            qr_token, QR_SIGNING_SECRET, algorithms=["HS256"],
            issuer=QR_ISSUER, options={"require": ["exp", "sid", "jti"]},
        )
        if payload.get("typ") != "attendance_qr":
            raise ValueError("wrong token type")
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(403, "QR code is invalid or expired. Scan the current class QR code.")
    session = repo.get_qr_session(payload.get("sid"), payload.get("jti"))
    if not session or not session.get("active"):
        raise HTTPException(403, "This attendance QR session is unavailable")
    expires_at = parse_iso(session.get("expires_at"))
    if not expires_at or datetime.now(timezone.utc) >= expires_at:
        raise HTTPException(403, "Attendance QR code has expired")
    distance = haversine_m(latitude, longitude, session["latitude"], session["longitude"])
    # Small allowance for measured GPS uncertainty, capped at 25 m; the configured radius is primary.
    allowed_distance = session["radius_m"] + min(accuracy_m, 25.0)
    if distance > allowed_distance:
        raise HTTPException(
            403,
            f"You are outside the attendance location radius ({distance:.0f}m away; "
            f'allowed {session["radius_m"]:.0f}m plus GPS tolerance).',
        )
    person = repo.get_person(student_id)
    if not person or person.embedding is None:
        raise HTTPException(409, "Face is not enrolled. Contact your college administrator.")
    image = await read_image_upload(live_face, "Live face image")
    score = verify_live_face(image, person)
    if score < config.FACE_ACCEPT_COSINE:
        raise HTTPException(403, "Face verification failed. Attendance was not recorded.")
    # Re-check after face verification in case the admin deactivated the QR meanwhile.
    fresh = repo.get_qr_session(payload.get("sid"), payload.get("jti"))
    fresh_expires = parse_iso(fresh.get("expires_at")) if fresh else None
    if (
        not fresh
        or not fresh.get("active")
        or not fresh_expires
        or datetime.now(timezone.utc) >= fresh_expires
    ):
        raise HTTPException(403, "This attendance QR session is no longer valid")
    stamp = now_utc_iso()
    entry = AttendanceLog(
        created_at=stamp,
        result="VERIFIED",
        id_number=student_id,
        full_name=person.full_name or user.get("full_name"),
        enrolled=True,
        live_vs_card=None,
        live_vs_enrolled=score,
        card_expired=False,
        reasons=[],
        warnings=[
            "GPS can be spoofed; production deployments should add device integrity and an active liveness challenge."
        ],
    )
    ctx = AttendanceContext(
        verification_method="qr+face+gps",
        qr_session_id=session["id"],
        gps_distance_m=distance,
        gps_accuracy_m=accuracy_m,
        latitude=latitude,
        longitude=longitude,
    )
    try:
        repo.record_attendance(entry, ctx)
    except DuplicateAttendanceError as exc:
        raise HTTPException(409, str(exc))
    return {
        "status": "VERIFIED",
        "student_id": student_id,
        "full_name": entry.full_name,
        "recorded_at": stamp,
        "similarity": round(score, 3),
        "qr_session_id": session["id"],
        "session_label": session["label"],
        "gps_distance_m": round(distance, 1),
        "verification_method": "qr+face+gps",
    }


@app.get("/api/student/me")
def me(user: dict = Depends(student)):
    p = repo.get_person(user["student_id"]) if user["student_id"] else None
    summary = repo.student_summary(user["student_id"]) if user["student_id"] else {}
    return {
        "username": user["username"],
        "student_id": user["student_id"],
        "full_name": (p.full_name if p else None) or user.get("full_name"),
        "enrolled": bool(p and p.embedding is not None),
        "summary": summary,
    }


@app.get("/api/student/attendance")
def student_history(user: dict = Depends(student)):
    return repo.student_history(user["student_id"])


@app.get("/api/student/attendance/summary")
def student_attendance_summary(user: dict = Depends(student)):
    return repo.student_summary(user["student_id"])


# --------------------------------------------------------------------------- #
# Admin: dashboard, attendance and reports
# --------------------------------------------------------------------------- #
@app.get("/api/admin/dashboard")
def dashboard(_: dict = Depends(admin)):
    today = datetime.now(LOCAL_TZ).date()
    start, end = local_day_bounds(today)
    data = repo.dashboard(start, end)
    data["date"] = today.isoformat()
    return data


def _resolve_range(date_from: Optional[str], date_to: Optional[str]) -> tuple[date, date]:
    today = datetime.now(LOCAL_TZ).date()
    if date_from:
        start_day = parse_date_param(date_from, "date_from")
    elif date_to:
        end_day_tmp = parse_date_param(date_to, "date_to")
        start_day = end_day_tmp - timedelta(days=29)
    else:
        start_day = today - timedelta(days=29)
    if date_to:
        end_day = parse_date_param(date_to, "date_to")
    else:
        end_day = today if start_day <= today else start_day
    if end_day < start_day:
        raise HTTPException(422, "date_to must be on or after date_from")
    if (end_day - start_day).days > 366:
        raise HTTPException(422, "Date range must be 366 days or fewer")
    return start_day, end_day


@app.get("/api/admin/attendance")
def all_attendance(
    date_filter: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    student_id: Optional[str] = None,
    method: Optional[str] = None,
    result: Optional[str] = None,
    limit: int = Query(default=500, ge=1, le=5000),
    _: dict = Depends(admin),
):
    if date_filter:
        day = parse_date_param(date_filter, "date_filter")
        start, end = local_day_bounds(day)
        return repo.admin_attendance(date_from=start, date_to=end, student_id=student_id,
                                     method=method, result=result, limit=limit)
    start_iso = end_iso = None
    if date_from or date_to:
        start_day, end_day = _resolve_range(date_from, date_to)
        start_iso, _ = local_day_bounds(start_day)
        _, end_iso = local_day_bounds(end_day)
    return repo.admin_attendance(
        date_from=start_iso, date_to=end_iso, student_id=student_id, method=method,
        result=result, limit=limit,
    )


@app.get("/api/admin/reports/summary")
def report_summary(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    _: dict = Depends(admin),
):
    start_day, end_day = _resolve_range(date_from, date_to)
    start_iso, _ = local_day_bounds(start_day)
    _, end_iso = local_day_bounds(end_day)
    data = repo.report_summary(start_iso, end_iso, LOCAL_TZ)
    data["date_from"] = start_day.isoformat()
    data["date_to"] = end_day.isoformat()
    return data


@app.get("/api/admin/attendance/export")
def export_attendance(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    student_id: Optional[str] = None,
    method: Optional[str] = None,
    _: dict = Depends(admin),
):
    start_day, end_day = _resolve_range(date_from, date_to)
    start_iso, _ = local_day_bounds(start_day)
    _, end_iso = local_day_bounds(end_day)
    rows = repo.admin_attendance(
        date_from=start_iso, date_to=end_iso, student_id=student_id, method=method, limit=50000
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "id", "recorded_at_utc", "student_id", "full_name", "result", "method",
        "similarity", "qr_session", "gps_distance_m", "gps_accuracy_m", "latitude", "longitude",
    ])
    for row in rows:
        writer.writerow([
            row.get("id"), row.get("created_at"), csv_safe(row.get("id_number")),
            csv_safe(row.get("full_name")), csv_safe(row.get("result")),
            csv_safe(row.get("verification_method") or "face"),
            "" if row.get("live_vs_enrolled") is None else round(float(row["live_vs_enrolled"]), 4),
            csv_safe(row.get("session_label")),
            "" if row.get("gps_distance_m") is None else round(float(row["gps_distance_m"]), 1),
            "" if row.get("gps_accuracy_m") is None else round(float(row["gps_accuracy_m"]), 1),
            "" if row.get("latitude") is None else row.get("latitude"),
            "" if row.get("longitude") is None else row.get("longitude"),
        ])
    filename = f"attendance_{start_day.isoformat()}_{end_day.isoformat()}.csv"
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
