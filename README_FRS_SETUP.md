# College FRS Attendance System — Setup and Deployment

This project is an attendance system for a college. It has three parts:

| Part | Folder | What it does |
|---|---|---|
| Backend API | `backend/` + `idverify/` + `models/` | Student/admin login, student records, OCR card enrollment, OpenCV face verification, dynamic QR sessions, GPS geofence, attendance records and reports. |
| Web admin dashboard | `web-admin/` | Administrators manage students, face enrollment, QR sessions, attendance records and reports. |
| Android student app | `android/student_frs/` | Students sign in, scan the classroom QR with the phone camera, confirm GPS, capture a live face photo and view attendance history. |

The existing desktop OCR/face application (`main.py`, `idverify/`) is kept and still works.
The backend reuses its OCR card reader and its vendored OpenCV models
(`models/face_detection_yunet_2023mar.onnx` and `models/face_recognition_sface_2021dec.onnx`).

Full step-by-step installation, PostgreSQL setup, server deployment and APK install
instructions are in [DEPLOYMENT.md](DEPLOYMENT.md).

## Quick start (development)

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -r backend/requirements.txt

cp .env.example .env                 # edit secrets and values

# PostgreSQL (recommended): set FRS_DATABASE_URL in .env
# SQLite (quick local test): leave FRS_DATABASE_URL empty

uvicorn backend.app:app --host 0.0.0.0 --port 8000
```

Open the admin dashboard in another terminal:

```bash
python -m http.server 8080 --directory web-admin
```

Then open `http://localhost:8080` and sign in with the admin account from `.env`.

## Tests

```bash
python -m pytest tests -q
```

- `tests/test_frs_api.py` — full API flow with real OCR and real face models (QR, GPS, face, duplicates, reports, accounts).
- `tests/test_frs_postgres.py` — the same flow against a real PostgreSQL server (uses `pgserver`; skipped if it is not installed).
- `tests/test_qr_attendance_api.py`, `tests/test_idverify.py`, `tests/test_qr.py`, `tests/test_attend.py` — existing OCR, face, QR and attendance tests.

Install optional test helpers with `pip install pgserver httpx pytest`.

## Security notes

- Set `FRS_JWT_SECRET` and `FRS_QR_SECRET` to different random values of at least 32 characters.
- Change `FRS_ADMIN_PASSWORD` before deployment.
- Use HTTPS in production and restrict `FRS_CORS_ORIGINS` to the dashboard origin.
- The student app keeps its token in Keystore-backed secure storage and refuses GPS fixes
  that Android marks as mock locations.
- Liveness detection is still not implemented: face matching is not proof of a live person.
  See `DEPLOYMENT.md` section 12 for the full security checklist and remaining limitations.
