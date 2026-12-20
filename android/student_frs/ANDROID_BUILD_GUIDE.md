# Android build and real-device test guide

## Requirements
- Flutter SDK 3.24 or newer (stable channel), tested with 3.27.4
- Android SDK with platform 36 and build-tools 35 (Gradle downloads what it needs)
- JDK 17
- The project uses Android Gradle Plugin 8.7.3, Gradle 8.9 and Kotlin 2.0.21 (set in the Gradle files).
- Android phone with developer options + USB debugging, or an Android emulator
- Python backend reachable over the same network

## Project files

The native Android project is already included in `android/student_frs/android/`.
Do not run `flutter create` again. The package ID is `edu.college.student_frs`.

Check Flutter and download packages:
```bash
cd android/student_frs
flutter --version
flutter pub get
```

The helper scripts in `android/tooling/` run the same two commands.

## Start the backend

From the repository root:
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pip install -r backend/requirements.txt
cp .env.example .env
uvicorn backend.app:app --host 0.0.0.0 --port 8000
```

Set strong unique values in `.env` before use. See `DEPLOYMENT.md` for PostgreSQL.
Do not use default admin credentials outside local testing.

## Connect Android to the backend

- Android emulator: `http://10.0.2.2:8000`
- Physical phone: use the computer's LAN IPv4 address, e.g. `http://192.168.1.20:8000`
- Both phone and computer must be on the same Wi-Fi; allow inbound TCP port 8000 in the computer firewall.

Run on emulator:
```bash
cd android/student_frs
flutter run --dart-define=FRS_API=http://10.0.2.2:8000
```

Run on a physical phone (replace the example IP):
```bash
flutter run --dart-define=FRS_API=http://192.168.1.20:8000
```

Cleartext HTTP is enabled only in `android/app/src/debug/AndroidManifest.xml` (debug builds).
Release builds use Android's default HTTPS-only policy. Deploy the API behind HTTPS for release.

For production, restrict `FRS_CORS_ORIGINS` to the actual admin web origin.

## Build an APK

Debug APK (emulator or phone on the same LAN):
```bash
cd android/student_frs
flutter build apk --debug --dart-define=FRS_API=http://192.168.1.20:8000
```
Output: `build/app/outputs/flutter-apk/app-debug.apk`

Install with a USB cable:
```bash
adb install -r build/app/outputs/flutter-apk/app-debug.apk
```

Release APK (HTTPS API only):
```bash
flutter build apk --release --dart-define=FRS_API=https://attendance.yourcollege.edu
```
Create `android/key.properties` from `android/key.properties.example` and set your keystore
(see `DEPLOYMENT.md` section 8) before you run the release build. If the file or the keystore
is missing, Gradle stops with an error and gives the steps to fix it. A release APK is never
signed with the debug key. Debug builds do not need the keystore.

## Real-device test checklist

1. Sign in with a student account created by the admin.
2. Grant camera and location permissions; turn on precise location.
3. Admin creates a QR session at the actual venue coordinates.
4. Scan the currently active QR code from the phone.
5. Wait for a GPS fix of ±50 m or better; stay inside the venue radius.
6. Capture the student's enrolled face using the front camera and submit.
7. Confirm attendance appears in the student's history and admin report.
8. Test rejection with an expired/deactivated QR, GPS outside the radius, poor GPS accuracy, an unregistered face, a wrong face, and a duplicate scan.
9. Verify that denying location or camera permission prevents submission.

## Release and production caveats

The keystore is not included. Follow the signing steps in `DEPLOYMENT.md` section 8 and
create a private upload keystore and keep the passwords out of Git.
The app stores the session token in Keystore-backed secure storage (`flutter_secure_storage`)
and rejects GPS fixes that Android marks as mock locations. Mock locations can still be hidden
on rooted/modified devices. A camera still-image match is not equivalent to robust liveness
detection. Use HTTPS, a production liveness mechanism, device attestation, privacy
notice/consent, and a biometric retention/deletion policy before live use.
