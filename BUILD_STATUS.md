# Build and verification status

Checked in the build workspace on 2026-12-20.

## Verified here

- Python test suite: 83 tests passed. Backend code did not change after that run.
- Existing OCR, face, QR and attendance tests: 66 passed.
- API tests (`tests/test_frs_api.py`): 16 passed, using the real OCR engine and real OpenCV face models.
- PostgreSQL test (`tests/test_frs_postgres.py`): 1 passed on a real PostgreSQL server.
- Flutter static analysis (`flutter analyze`): no issues.
- Flutter unit tests (`flutter test`): 5 passed.
- Web admin JavaScript syntax check (`node --check web-admin/app.js`): passed.
- Web admin browser test (headless Chromium): passed before the last small dashboard edit. It was not rerun after that edit.
- Debug APK: built at `android/student_frs/build/app/outputs/flutter-apk/app-debug.apk`.
- Release APK: built at `android/student_frs/build/app/outputs/flutter-apk/app-release.apk` (77.3 MB) with the HTTPS API URL. No `key.properties` file was present, so Gradle used the debug signing key and printed a warning.

Notes:
- An earlier browser test found and fixed a dashboard bug: JSON requests had no
  `Content-Type` header and the server refused them with HTTP 422.
- The APK builds print an NDK version warning (plugins ask for NDK 27.0.12077973 and the
  project uses Flutter's default 26.1.10909125; no NDK is installed here). Both APKs build.

## Added in the final deployment pass

- The Android app stores its session token in encrypted Keystore storage
  (`flutter_secure_storage`). The old plain SharedPreferences copy is migrated once and removed.
- The Android app refuses GPS fixes that Android marks as a mock location (`Position.isMocked`).
- Release signing reads `android/key.properties`. If the file is missing, Gradle warns and
  falls back to the debug key. Example file: `android/key.properties.example`.
- `DEPLOYMENT.md` now covers systemd settings, the single-worker note, Nginx and Caddy HTTPS
  setups, Certbot, security headers, firewall, backup and restore, release signing, and the
  updated security checklist.

## Not verified here

- Install and run of the APK on a physical Android phone or emulator.
- Camera, QR scanning, GPS, mock-location rejection, permissions, geofence and network
  behavior on a real device.
- Production HTTPS deployment behind Nginx or Caddy, systemd, and backup/restore on the real server.
- Release APK signing with the college upload keystore (no keystore exists here).
- Active liveness and anti-spoofing: not implemented. Face similarity is not liveness detection.
- Mock-location detection can be bypassed on rooted or modified phones. Device attestation
  such as Play Integrity is not implemented.

Do not treat the system as production-ready until the phone test checklist in
`DEPLOYMENT.md` section 10 and the security checklist in section 12 are completed.
