"""End-to-end tests for the college FRS attendance API.

Uses the real OCR card reader and the real OpenCV YuNet + SFace face models;
no verification step is mocked.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("FRS_DATA_HOME", tempfile.mkdtemp(prefix="frs-api-test-"))
os.environ.setdefault("FRS_ADMIN_USERNAME", "admin")
os.environ.setdefault("FRS_ADMIN_PASSWORD", "ChangeMe123!")
os.environ.setdefault("FRS_JWT_SECRET", "test-only-jwt-secret-value-123456789012")
os.environ.setdefault("FRS_QR_SECRET", "test-only-qr-secret-value-123456789012")

from fastapi.testclient import TestClient  # noqa: E402

from backend.app import app  # noqa: E402
from conftest import BIDEN, OBAMA, build_card  # noqa: E402

client = TestClient(app)
ADMIN_USER = os.getenv("FRS_ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("FRS_ADMIN_PASSWORD", "ChangeMe123!")


def admin_headers() -> dict:
    r = client.post("/api/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def make_student(prefix: str = "STU") -> dict:
    suffix = uuid.uuid4().hex[:8].upper()
    data = {
        "student_id": f"{prefix}-{suffix}",
        "full_name": "Test Student",
        "username": f"user_{suffix.lower()}",
        "password": "StudentPass123",
    }
    r = client.post("/api/admin/students", headers=admin_headers(), json=data)
    assert r.status_code == 201, r.text
    r = client.post(
        "/api/auth/login",
        json={"username": data["username"], "password": data["password"]},
    )
    assert r.status_code == 200, r.text
    data["token"] = r.json()["access_token"]
    return data


def enroll(data: dict, tmp_path: Path) -> dict:
    suffix = data["student_id"]
    card = build_card(tmp_path / f"{suffix}.png", id_number=suffix, name="Test Student")
    with card.open("rb") as cf, OBAMA.open("rb") as ff:
        r = client.post(
            f"/api/admin/students/{suffix}/enroll",
            headers=admin_headers(),
            files={"card": ("card.png", cf, "image/png"), "live_face": ("face.jpg", ff, "image/jpeg")},
        )
    assert r.status_code == 200, r.text
    return r.json()


def create_qr(**overrides) -> dict:
    body = {
        "label": "Period 1",
        "duration_minutes": 10,
        "latitude": 14.6819,
        "longitude": 77.6006,
        "radius_m": 100,
    }
    body.update(overrides)
    r = client.post("/api/admin/qr-sessions", headers=admin_headers(), json=body)
    assert r.status_code == 201, r.text
    return r.json()


def submit_qr(student_token: str, qr_token: str, face_path: Path,
              lat: float = 14.6819, lon: float = 77.6006, acc: float = 12.0):
    with face_path.open("rb") as ff:
        return client.post(
            "/api/student/attendance/qr",
            headers={"Authorization": f"Bearer {student_token}"},
            data={"qr_token": qr_token, "latitude": str(lat), "longitude": str(lon), "accuracy_m": str(acc)},
            files={"live_face": ("face.jpg", ff, "image/jpeg")},
        )


# --------------------------------------------------------------------------- #
# Health, auth and validation
# --------------------------------------------------------------------------- #
def test_health_reports_database_and_models():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["database"] in ("sqlite", "postgresql")
    assert body["face_models_present"] is True


def test_login_rejects_bad_password_and_unknown_user():
    r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong-password"})
    assert r.status_code == 401
    r = client.post("/api/auth/login", json={"username": "no-such-user", "password": "whatever123"})
    assert r.status_code == 401


def test_weak_student_inputs_are_rejected():
    headers = admin_headers()
    base = {"student_id": "S-1", "full_name": "A Student", "username": "student_one", "password": "weak"}
    r = client.post("/api/admin/students", headers=headers, json=base)
    assert r.status_code == 422
    base["password"] = "StrongPass1"
    base["username"] = "bad username!"
    r = client.post("/api/admin/students", headers=headers, json=base)
    assert r.status_code == 422


def test_protected_endpoints_require_roles():
    assert client.get("/api/admin/dashboard").status_code == 401
    student = make_student()
    r = client.get("/api/admin/dashboard", headers={"Authorization": f"Bearer {student['token']}"})
    assert r.status_code == 403
    r = client.get("/api/student/attendance", headers=admin_headers())
    assert r.status_code == 403


def test_duplicate_student_username_and_id_rejected():
    student = make_student("DUP")
    r = client.post(
        "/api/admin/students",
        headers=admin_headers(),
        json={
            "student_id": student["student_id"],
            "full_name": "Other",
            "username": "another_user_" + uuid.uuid4().hex[:6],
            "password": "StrongPass123",
        },
    )
    assert r.status_code == 409
    r = client.post(
        "/api/admin/students",
        headers=admin_headers(),
        json={
            "student_id": "NEW-" + uuid.uuid4().hex[:6],
            "full_name": "Other",
            "username": student["username"],
            "password": "StrongPass123",
        },
    )
    assert r.status_code == 409


def test_student_can_change_password():
    student = make_student()
    headers = {"Authorization": f"Bearer {student['token']}"}
    r = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "wrong", "new_password": "NewStrongPass1"},
    )
    assert r.status_code == 400
    r = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": student["password"], "new_password": "NewStrongPass1"},
    )
    assert r.status_code == 200
    assert client.post(
        "/api/auth/login", json={"username": student["username"], "password": student["password"]}
    ).status_code == 401
    assert client.post(
        "/api/auth/login", json={"username": student["username"], "password": "NewStrongPass1"}
    ).status_code == 200


# --------------------------------------------------------------------------- #
# Enrollment with real OCR + face models
# --------------------------------------------------------------------------- #
def test_enroll_student_uses_ocr_and_card_face_match(tmp_path):
    student = make_student("ENR")
    result = enroll(student, tmp_path)
    assert result["student_id"] == student["student_id"]
    assert result["card_match_score"] >= 0.45
    me = client.get("/api/student/me", headers={"Authorization": f"Bearer {student['token']}"})
    assert me.status_code == 200
    assert me.json()["enrolled"] is True
    roster = client.get("/api/admin/students", headers=admin_headers()).json()
    row = next(x for x in roster if x["student_id"] == student["student_id"])
    assert row["enrolled"] is True


def test_enroll_rejects_mismatched_card_id_and_impostor_face(tmp_path):
    student = make_student("BAD")
    card = build_card(tmp_path / "other.png", id_number="SOME-OTHER-ID", name="Other Person")
    with card.open("rb") as cf, OBAMA.open("rb") as ff:
        r = client.post(
            f"/api/admin/students/{student['student_id']}/enroll",
            headers=admin_headers(),
            files={"card": ("card.png", cf, "image/png"), "live_face": ("face.jpg", ff, "image/jpeg")},
        )
    assert r.status_code == 400
    # Same student ID on card, but a different person's live face must be refused.
    own_card = build_card(tmp_path / "own.png", id_number=student["student_id"], name="Test Student")
    with own_card.open("rb") as cf, BIDEN.open("rb") as ff:
        r = client.post(
            f"/api/admin/students/{student['student_id']}/enroll",
            headers=admin_headers(),
            files={"card": ("card.png", cf, "image/png"), "live_face": ("face.jpg", ff, "image/jpeg")},
        )
    assert r.status_code == 422


def test_enroll_rejects_invalid_image_and_unknown_student(tmp_path):
    student = make_student("IMG")
    r = client.post(
        f"/api/admin/students/{student['student_id']}/enroll",
        headers=admin_headers(),
        files={"card": ("card.png", b"not an image", "image/png"), "live_face": ("face.jpg", b"nope", "image/jpeg")},
    )
    assert r.status_code == 400
    with OBAMA.open("rb") as f:
        r = client.post(
            "/api/admin/students/NO-SUCH-STUDENT/enroll",
            headers=admin_headers(),
            files={"card": ("card.png", f, "image/jpeg"), "live_face": ("face.jpg", b"x", "image/jpeg")},
        )
    assert r.status_code == 404


# --------------------------------------------------------------------------- #
# QR + GPS + face attendance
# --------------------------------------------------------------------------- #
def test_qr_attendance_end_to_end_and_duplicate_guard(tmp_path):
    student = make_student("QR")
    enroll(student, tmp_path)
    qr = create_qr(label="Math 101")
    headers = {"Authorization": f"Bearer {student['token']}"}

    qr_token = qr["qr_token"]
    # Wrong person's face is rejected and must not create a record.
    bad = submit_qr(student["token"], qr_token, BIDEN, lat=14.6819, lon=77.6006)
    assert bad.status_code == 403
    assert "Face verification failed" in bad.json()["detail"]
    history = client.get("/api/student/attendance", headers=headers).json()
    assert history == []

    # Outside the geofence is rejected (~1.1 km north).
    far = submit_qr(student["token"], qr_token, OBAMA, lat=14.6919, lon=77.6006)
    assert far.status_code == 403
    assert "outside the attendance location radius" in far.json()["detail"]

    # Poor GPS accuracy is rejected.
    poor = submit_qr(student["token"], qr_token, OBAMA, lat=14.6819, lon=77.6006, acc=250)
    assert poor.status_code == 403

    # Valid QR, valid GPS, real matching face -> recorded.
    ok = submit_qr(student["token"], qr_token, OBAMA, lat=14.6822, lon=77.6009, acc=15)
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["status"] == "VERIFIED"
    assert body["session_label"] == "Math 101"
    assert body["verification_method"] == "qr+face+gps"
    assert body["similarity"] >= 0.45
    assert body["gps_distance_m"] < 100

    # Duplicate scan for the same session is rejected.
    again = submit_qr(student["token"], qr_token, OBAMA)
    assert again.status_code == 409

    history = client.get("/api/student/attendance", headers=headers).json()
    assert len(history) == 1
    assert history[0]["result"] == "VERIFIED"
    assert history[0]["session_label"] == "Math 101"

    summary = client.get("/api/student/attendance/summary", headers=headers).json()
    assert summary["present_days"] == 1

    # Admin report includes the record.
    report = client.get("/api/admin/attendance", headers=admin_headers(), params={"student_id": student["student_id"]})
    assert report.status_code == 200
    assert len(report.json()) == 1
    assert report.json()[0]["verification_method"] == "qr+face+gps"


def test_qr_rejects_expired_deactivated_and_forged_tokens(tmp_path):
    student = make_student("QRS")
    enroll(student, tmp_path)
    headers = {"Authorization": f"Bearer {student['token']}"}

    qr = create_qr(label="Short session")
    forged = submit_qr(student["token"], "not-a-jwt", OBAMA)
    assert forged.status_code == 403

    r = client.post(f"/api/admin/qr-sessions/{qr['session_id']}/deactivate", headers=admin_headers())
    assert r.status_code == 200
    blocked = submit_qr(student["token"], qr["qr_token"], OBAMA)
    assert blocked.status_code == 403
    assert "unavailable" in blocked.json()["detail"]

    # Expired token signed with the configured QR secret.
    import jwt
    from backend import app as app_module

    expired_token = jwt.encode(
        {
            "typ": "attendance_qr",
            "iss": "college-frs",
            "sid": qr["session_id"],
            "jti": "expired-jti",
            "iat": int(time.time()) - 600,
            "exp": int(time.time()) - 60,
        },
        app_module.QR_SIGNING_SECRET,
        algorithm="HS256",
    )
    r = client.post(
        "/api/student/attendance/qr",
        headers=headers,
        data={"qr_token": expired_token, "latitude": "14.6819", "longitude": "77.6006", "accuracy_m": "5"},
        files={"live_face": ("face.jpg", OBAMA.read_bytes(), "image/jpeg")},
    )
    assert r.status_code == 403


def test_qr_rejects_student_without_face_enrollment(tmp_path):
    student = make_student("NOENR")
    qr = create_qr()
    r = submit_qr(student["token"], qr["qr_token"], OBAMA)
    assert r.status_code == 409
    assert "not enrolled" in r.json()["detail"].lower()


def test_deactivated_student_cannot_login_or_use_token(tmp_path):
    student = make_student("DEACT")
    headers = {"Authorization": f"Bearer {student['token']}"}
    r = client.post(f"/api/admin/students/{student['student_id']}/deactivate", headers=admin_headers())
    assert r.status_code == 200
    assert client.post(
        "/api/auth/login", json={"username": student["username"], "password": student["password"]}
    ).status_code == 401
    assert client.get("/api/student/me", headers=headers).status_code == 401
    r = client.post(f"/api/admin/students/{student['student_id']}/activate", headers=admin_headers())
    assert r.status_code == 200
    assert client.post(
        "/api/auth/login", json={"username": student["username"], "password": student["password"]}
    ).status_code == 200


def test_admin_reset_password_and_delete_student():
    student = make_student("RST")
    headers = admin_headers()
    r = client.post(
        f"/api/admin/students/{student['student_id']}/reset-password",
        headers=headers,
        json={"password": "ResetPass123"},
    )
    assert r.status_code == 200
    assert client.post(
        "/api/auth/login", json={"username": student["username"], "password": "ResetPass123"}
    ).status_code == 200
    r = client.delete(f"/api/admin/students/{student['student_id']}", headers=headers)
    assert r.status_code == 200
    assert client.post(
        "/api/auth/login", json={"username": student["username"], "password": "ResetPass123"}
    ).status_code == 401
    assert client.delete(f"/api/admin/students/{student['student_id']}", headers=headers).status_code == 404


# --------------------------------------------------------------------------- #
# Dashboard, reports, CSV export
# --------------------------------------------------------------------------- #
def test_dashboard_and_reports_after_attendance(tmp_path):
    student = make_student("REP")
    enroll(student, tmp_path)
    qr = create_qr(label="Report class")
    assert submit_qr(student["token"], qr["qr_token"], OBAMA).status_code == 200

    dash = client.get("/api/admin/dashboard", headers=admin_headers())
    assert dash.status_code == 200
    body = dash.json()
    assert body["total_students"] >= 1
    assert body["present_today"] >= 1
    assert any(x["id_number"] == student["student_id"] for x in body["recent"])

    sessions = client.get("/api/admin/qr-sessions", headers=admin_headers()).json()
    row = next(x for x in sessions if x["id"] == qr["session_id"])
    assert row["usable"] is True
    assert row["attendance_count"] == 1

    summary = client.get("/api/admin/reports/summary", headers=admin_headers())
    assert summary.status_code == 200
    data = summary.json()
    assert data["total_students"] >= 1
    assert data["total_verified_records"] >= 1
    assert any(s["student_id"] == student["student_id"] and s["present_days"] >= 1 for s in data["students"])
    assert len(data["daily"]) >= 1

    export = client.get("/api/admin/attendance/export", headers=admin_headers())
    assert export.status_code == 200
    assert "text/csv" in export.headers["content-type"]
    assert student["student_id"] in export.text
    assert "recorded_at_utc" in export.text.splitlines()[0]

    bad_range = client.get(
        "/api/admin/reports/summary", headers=admin_headers(), params={"date_from": "2026-12-10", "date_to": "2026-12-01"}
    )
    assert bad_range.status_code == 422


def test_qr_session_validation_bounds():
    headers = admin_headers()
    r = client.post(
        "/api/admin/qr-sessions",
        headers=headers,
        json={"label": "Bad", "duration_minutes": 0, "latitude": 0, "longitude": 0, "radius_m": 100},
    )
    assert r.status_code == 422
    r = client.post(
        "/api/admin/qr-sessions",
        headers=headers,
        json={"label": "Bad", "duration_minutes": 10, "latitude": 200, "longitude": 0, "radius_m": 100},
    )
    assert r.status_code == 422
    r = client.post(
        "/api/admin/qr-sessions",
        headers=headers,
        json={"label": "Bad", "duration_minutes": 10, "latitude": 0, "longitude": 0, "radius_m": 5},
    )
    assert r.status_code == 422
