# Build and verification status

Checked in the build workspace on 2026-12-20.

## Verified here

| Check | Result |
|---|---|
| Python test suite (`python -m pytest tests -q`) | 83 passed |
| Existing OCR/face/QR tests (`test_attend.py`, `test_idverify.py`, `test_qr.py`, `test_qr_attendance_api.py`) | 66 passed |
| New API tests (`tests/test_frs_api.py`) | 16 passed. Real OCR, real OpenCV face models, QR + GPS + face, duplicates, expiry, deactivate, accounts, reports, CSV. |
| PostgreSQL test (`tests/test_frs_postgres.py`) | 1 passed (full API flow on a real PostgreSQL server) |
| Flutter static analysis (`flutter analyze`) | No issues |
| Flutter unit tests (`flutter test`) | 5 passed |
| Web admin JavaScript syntax (`node --check web-admin/app.js`) | Passed |
| Web admin browser test (headless Chromium, Playwright) | Passed. Login, create student, deactivate/activate, create QR, QR image + countdown + download link, deactivate QR, attendance tab, reports tab, reset-password dialog, sign-out. No console errors. |
| Debug APK build (`flutter build apk --debug`) | Built: `android/student_frs/build/app/outputs/flutter-apk/app-debug.apk` (package `edu.college.student_frs`) |

Notes:
- The browser test found and fixed one bug: the dashboard sent JSON bodies without
  `Content-Type: application/json`, so the server refused them with HTTP 422.
- The APK build reported an NDK version warning (plugins ask for NDK 27.0.12077973,
  project uses Flutter's default 26.1.10909125). The APK still built correctly.

## Not verified here

- Install and run of the APK on a physical Android phone or emulator.
- Camera, QR scanning, GPS, permissions, geofence and network behavior on a real device.
- Production HTTPS deployment behind Nginx/Caddy and systemd.
- Active liveness / anti-spoofing: not implemented. Face similarity is not liveness detection.
- Mock-location detection on rooted or modified phones: not implemented.

Do not treat the system as production-ready until the phone test checklist in
`DEPLOYMENT.md` and the security checklist are completed.
