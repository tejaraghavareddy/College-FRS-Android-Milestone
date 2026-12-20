# QR + Face + GPS attendance setup

## What is implemented

- Admin-only QR session creation in the web dashboard.
- Signed QR tokens bound to a server-side session, with a configurable expiry (1–120 minutes).
- Admin-defined venue latitude/longitude and geofence radius (20–2,000 metres).
- Student Android QR scanning (`mobile_scanner`), foreground GPS capture (`geolocator`),
  live front-camera face capture (`camera`), and multipart submission.
- Backend checks token signature/type/expiry, server-side session status, GPS accuracy (default
  maximum 50 m), geofence distance, enrolled face similarity, and duplicate attendance per
  student per QR session.
- Attendance rows record QR session ID, verification method, GPS distance, reported GPS accuracy,
  and coordinates.
- Admin QR-session listing and manual deactivation; attendance report includes verification
  method and GPS distance.
- The backend stores data in PostgreSQL when `FRS_DATABASE_URL` (or `DATABASE_URL`) is set,
  and in SQLite otherwise. Tables are created automatically on first start.

## Backend setup

From the project root:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
pip install -r backend/requirements.txt
```

Create `.env` from `.env.example`. Set strong, unique secrets before use:

```env
FRS_DATABASE_URL=postgresql://frs_user:strong-db-password@localhost:5432/college_frs
FRS_ADMIN_USERNAME=admin
FRS_ADMIN_PASSWORD=use-a-long-unique-password
FRS_JWT_SECRET=at-least-32-random-characters-for-user-sessions
FRS_QR_SECRET=a-different-at-least-32-random-character-secret
FRS_QR_MAX_GPS_ACCURACY_M=50
FRS_TIMEZONE=Asia/Kolkata
FRS_DATA_HOME=./data
FRS_CORS_ORIGINS=http://localhost:8080,http://127.0.0.1:8080
```

Run:

```bash
uvicorn backend.app:app --host 0.0.0.0 --port 8000
```

Check `http://127.0.0.1:8000/api/health`. It shows `"database":"postgresql"` or `"sqlite"`.
Full PostgreSQL and server steps are in `DEPLOYMENT.md`.

## Web admin

In another terminal:

```bash
python -m http.server 8080 --directory web-admin
```

Open `http://localhost:8080`, enter the API URL (for example `http://localhost:8000`), and
sign in as admin. Use the **Students**, **QR Sessions**, **Attendance**, and **Reports** tabs.
The **Use this device's location** button can fill coordinates when the browser has location
permission. Confirm that the device is physically at the intended attendance venue before
generating the QR. Display the QR to students and deactivate it when the class check-in ends.

Browsers generally require HTTPS for geolocation except on localhost. Use HTTPS when the admin
panel is accessed from another device/network.

## Android build

The native Android project is included in `android/student_frs/android/`. Do not run
`flutter create`. See `android/student_frs/ANDROID_BUILD_GUIDE.md`.

```bash
cd android/student_frs
flutter pub get
flutter run --dart-define=FRS_API=http://10.0.2.2:8000          # emulator
flutter run --dart-define=FRS_API=http://192.168.1.20:8000      # phone on same Wi-Fi
```

Replace the example address with the server's actual LAN IP. Allow inbound port 8000 on the
development firewall. Debug builds allow HTTP; release builds allow HTTPS only.

## Important security and deployment limitations

- A signed QR prevents edits to its session data, but a photographed QR can be shared while it
  remains valid. Use short expiry, manual deactivation, and a visible in-room display.
- Android GPS can be mocked on rooted/developer-configured devices. The Android app now
  refuses positions that Android flags as mock (`Position.isMocked`), and the server checks
  reported coordinates and accuracy. This is still not cryptographic proof of location.
  Add device attestation (for example Play Integrity) for high-assurance deployment.
- Face similarity is not liveness detection. The existing engine compares an image to the
  enrolled face; it does not prove the image came from a live person. Add an active liveness
  challenge / presentation-attack detection before high-stakes production use.
- The student app stores its session token in encrypted Android Keystore storage
  (`flutter_secure_storage`). Older plain copies are migrated and removed.
- Biometric images/templates and precise location are sensitive personal data. Obtain informed
  consent, restrict admin access, define retention/deletion periods, use HTTPS, back up securely,
  and avoid exposing GPS coordinates to ordinary student accounts.
