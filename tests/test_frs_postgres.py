"""PostgreSQL integration test.

Starts a real PostgreSQL server with the optional ``pgserver`` package (which
bundles PostgreSQL binaries) and runs the full API flow in a fresh Python
process with ``FRS_DATABASE_URL`` pointing at it. Skipped when ``pgserver`` is
not installed.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pgserver = pytest.importorskip("pgserver")


@pytest.fixture(scope="module")
def postgres_uri(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("pgdata")
    server = pgserver.get_server(data_dir)
    try:
        yield server.get_uri()
    finally:
        server.cleanup()


CHILD_SCRIPT = r"""
import os, sys, tempfile, uuid
from pathlib import Path
ROOT = Path(sys.argv[1])
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["FRS_DATABASE_URL"] = os.environ["TEST_PG_URI"]
os.environ["FRS_DATA_HOME"] = tempfile.mkdtemp(prefix="frs-pg-home-")
os.environ["FRS_ADMIN_USERNAME"] = "admin"
os.environ["FRS_ADMIN_PASSWORD"] = "ChangeMe123!"
os.environ["FRS_JWT_SECRET"] = "test-only-jwt-secret-value-123456789012"
os.environ["FRS_QR_SECRET"] = "test-only-qr-secret-value-123456789012"

from fastapi.testclient import TestClient
from backend.app import app, repo
from conftest import BIDEN, OBAMA, build_card

assert repo.dialect == "postgresql", repo.dialect
client = TestClient(app)
health = client.get("/api/health").json()
assert health["database"] == "postgresql", health

login = client.post("/api/auth/login", json={"username": "admin", "password": "ChangeMe123!"})
assert login.status_code == 200, login.text
admin_h = {"Authorization": "Bearer " + login.json()["access_token"]}

suffix = uuid.uuid4().hex[:8].upper()
sid = f"PG-{suffix}"
student = {
    "student_id": sid, "full_name": "Postgres Student",
    "username": f"pg_{suffix.lower()}", "password": "StudentPass123",
}
r = client.post("/api/admin/students", headers=admin_h, json=student)
assert r.status_code == 201, r.text
r = client.post("/api/auth/login", json={"username": student["username"], "password": student["password"]})
assert r.status_code == 200, r.text
student_h = {"Authorization": "Bearer " + r.json()["access_token"]}
token = r.json()["access_token"]

tmp = Path(tempfile.mkdtemp(prefix="frs-pg-card-"))
card = build_card(tmp / "card.png", id_number=sid, name="Postgres Student")
with card.open("rb") as cf, OBAMA.open("rb") as ff:
    r = client.post(
        f"/api/admin/students/{sid}/enroll", headers=admin_h,
        files={"card": ("card.png", cf, "image/png"), "live_face": ("face.jpg", ff, "image/jpeg")},
    )
assert r.status_code == 200, r.text
assert r.json()["card_match_score"] >= 0.45

qr = client.post("/api/admin/qr-sessions", headers=admin_h, json={
    "label": "PG class", "duration_minutes": 10,
    "latitude": 14.6819, "longitude": 77.6006, "radius_m": 100,
})
assert qr.status_code == 201, qr.text
qr = qr.json()

def submit(face_path, lat=14.6819, lon=77.6006, acc=10):
    with face_path.open("rb") as ff:
        return client.post(
            "/api/student/attendance/qr", headers=student_h,
            data={"qr_token": qr["qr_token"], "latitude": str(lat), "longitude": str(lon), "accuracy_m": str(acc)},
            files={"live_face": ("face.jpg", ff, "image/jpeg")},
        )

assert submit(BIDEN).status_code == 403
assert submit(OBAMA, lat=14.72).status_code == 403
ok = submit(OBAMA)
assert ok.status_code == 200, ok.text
assert ok.json()["status"] == "VERIFIED"
assert submit(OBAMA).status_code == 409

history = client.get("/api/student/attendance", headers=student_h).json()
assert len(history) == 1 and history[0]["session_label"] == "PG class"
assert client.get("/api/student/me", headers=student_h).json()["enrolled"] is True
dash = client.get("/api/admin/dashboard", headers=admin_h).json()
assert dash["present_today"] >= 1 and dash["total_students"] >= 1
report = client.get("/api/admin/reports/summary", headers=admin_h).json()
assert any(s["student_id"] == sid and s["present_days"] >= 1 for s in report["students"]), report
export = client.get("/api/admin/attendance/export", headers=admin_h)
assert export.status_code == 200 and sid in export.text
sessions = client.get("/api/admin/qr-sessions", headers=admin_h).json()
assert any(x["id"] == qr["session_id"] and x["attendance_count"] == 1 for x in sessions)
assert client.post(f"/api/admin/qr-sessions/{qr['session_id']}/deactivate", headers=admin_h).status_code == 200
assert submit(OBAMA).status_code in (403, 409)
assert client.post(f"/api/admin/students/{sid}/deactivate", headers=admin_h).status_code == 200
assert client.post("/api/auth/login", json={"username": student["username"], "password": student["password"]}).status_code == 401
print("POSTGRES_API_FLOW_OK")
"""


def test_full_api_flow_on_postgresql(postgres_uri):
    env = dict(os.environ)
    env["TEST_PG_URI"] = postgres_uri
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(CHILD_SCRIPT), str(ROOT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert result.returncode == 0, f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    assert "POSTGRES_API_FLOW_OK" in result.stdout
