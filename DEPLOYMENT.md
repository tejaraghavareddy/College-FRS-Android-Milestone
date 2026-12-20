# Deployment and installation guide

This guide gives exact commands for a college server (Linux) and the Android
phone. Commands assume the project folder is `College-FRS-Android-Milestone`.

## 1. Server requirements

- Python 3.10 or newer (3.12 tested)
- PostgreSQL 14 or newer
- 2 GB RAM or more (the face models use about 300–500 MB when loaded)
- HTTPS certificate for production (for example Let's Encrypt, or a reverse proxy such as Nginx/Caddy)

## 2. PostgreSQL setup

On the server, run as a PostgreSQL administrator:

```bash
sudo -u postgres psql <<'SQL'
CREATE USER frs_user WITH PASSWORD 'replace-with-a-strong-password';
CREATE DATABASE college_frs OWNER frs_user;
GRANT ALL PRIVILEGES ON DATABASE college_frs TO frs_user;
SQL
```

Test the connection:

```bash
psql "postgresql://frs_user:replace-with-a-strong-password@localhost:5432/college_frs" -c "SELECT 1;"
```

The backend creates its tables on first start: `app_users`, `persons`,
`verifications`, `attendances`, `qr_sessions`, `attendance_daily_guard` and
`qr_attendance_guard`. No manual table creation is needed.

## 3. Backend setup

```bash
cd College-FRS-Android-Milestone
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -r backend/requirements.txt
cp .env.example .env
```

Edit `.env` and set at least:

```env
FRS_DATABASE_URL=postgresql://frs_user:replace-with-a-strong-password@localhost:5432/college_frs
FRS_JWT_SECRET=<output of: python -c "import secrets; print(secrets.token_urlsafe(48))">
FRS_QR_SECRET=<a different output of the same command>
FRS_ADMIN_USERNAME=admin
FRS_ADMIN_PASSWORD=<a long unique password>
FRS_TIMEZONE=Asia/Kolkata
FRS_CORS_ORIGINS=https://attendance.yourcollege.edu
FRS_ENV=production
```

- `FRS_JWT_SECRET` and `FRS_QR_SECRET` must be different and at least 32 characters.
- `FRS_ENV=production` makes the server stop if `FRS_JWT_SECRET` is missing, or if
  `FRS_ADMIN_PASSWORD` is missing, shorter than 12 characters, or still the default.
- `FRS_QR_MAX_GPS_ACCURACY_M` (default 50) sets the largest GPS error accepted from a phone.

Start the API:

```bash
uvicorn backend.app:app --host 0.0.0.0 --port 8000
```

Check:

```bash
curl http://127.0.0.1:8000/api/health
```

The reply must show `"status":"ok"` and `"database":"postgresql"`.
The models are found automatically in `models/`. To use another folder, set
`IDVERIFY_MODELS=/path/to/models` or `FRS_IMAGE_DIR` for saved images
(`FRS_DATA_HOME/images` is the default image folder).

### Run the backend as a service (systemd example)

```ini
# /etc/systemd/system/college-frs.service
[Unit]
Description=College FRS Attendance API
After=network.target postgresql.service

[Service]
User=www-data
WorkingDirectory=/opt/College-FRS-Android-Milestone
EnvironmentFile=/opt/College-FRS-Android-Milestone/.env
ExecStart=/opt/College-FRS-Android-Milestone/.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now college-frs
```

Put Nginx or Caddy in front of port 8000 and use HTTPS. The Android release
build does not allow plain HTTP.

## 4. Admin dashboard deployment

The dashboard is static HTML/CSS/JavaScript. Host `web-admin/` with any web server and HTTPS.

Nginx example:

```nginx
server {
    listen 443 ssl;
    server_name attendance.yourcollege.edu;
    # ssl_certificate ...;

    root /opt/College-FRS-Android-Milestone/web-admin;
    index index.html;

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        client_max_body_size 25m;
    }
}
```

Add `https://attendance.yourcollege.edu` to `FRS_CORS_ORIGINS` in `.env` and restart the backend.

On the sign-in screen, enter the API URL:
- Same domain as the dashboard (Nginx proxy above): `https://attendance.yourcollege.edu`
- Separate API host: `https://api.yourcollege.edu:8000`

For local testing only:

```bash
python -m http.server 8080 --directory web-admin
```

Open `http://localhost:8080`, API URL `http://localhost:8000`.

## 5. Add students and QR sessions (admin workflow)

1. Sign in to the dashboard.
2. **Students → Create student login**: student ID, full name, username, temporary password.
3. **Students → Enroll student face**: upload a clear photo of the student ID card and a
   front-facing photo of the student. The server reads the card with OCR, compares the live
   photo to the printed portrait with the OpenCV SFace model and stores the face embedding.
   A card ID that does not match the student ID is refused. If the student already has a
   face, enrollment replaces it after the same checks.
4. **QR Sessions**: enter the class name, validity in minutes, venue latitude/longitude,
   and geofence radius (20–2000 m). "Use this device's location" fills coordinates when the
   browser has location permission. Tap **Create QR session** and show the QR to students.
5. Deactivate the QR when the class check-in ends. Expired and deactivated QR codes are
   refused by the server.
6. **Attendance** and **Reports** show records, filters, daily summaries, per-student totals
   and CSV export.

## 6. Android app build

Requirements: Flutter 3.24 or newer (tested with 3.27.4), Android SDK platform 36, JDK 17.
The Gradle project uses Android Gradle Plugin 8.7.3, Gradle 8.9 and Kotlin 2.0.21.

The native Android project is included in `android/student_frs/android/`. You do not need
to run `flutter create` again.

```bash
cd android/student_frs
flutter pub get

# Debug APK for the Android emulator or a phone on the same LAN:
flutter build apk --debug --dart-define=FRS_API=http://YOUR-SERVER-IP:8000
```

Output: `build/app/outputs/flutter-apk/app-debug.apk`

Use the server's LAN IP for a phone on the same Wi-Fi (for example
`http://192.168.1.20:8000`). Debug builds allow HTTP; the server firewall must allow
inbound TCP port 8000 from the college Wi-Fi.

For a production build with HTTPS:

```bash
flutter build apk --release --dart-define=FRS_API=https://attendance.yourcollege.edu
```

Configure your own upload keystore in `android/app/build.gradle` before publishing. Release
builds keep Android's default HTTPS-only network policy.

## 7. Install the APK on a phone

Option A — USB cable with developer mode:

```bash
adb install -r android/student_frs/build/app/outputs/flutter-apk/app-debug.apk
```

Option B — no cable:
1. Copy the APK to the phone (for example by email, USB storage or a file share).
2. Open the file on the phone and allow "Install unknown apps" for the file app when asked.
3. Tap **Install**.

For development only (`debug` APK). Release keys belong to the college and must not be shared.

## 8. Phone test checklist

1. Open **Student FRS** and sign in with a student account created by the admin.
2. Allow camera and location permissions when asked. Turn on precise location.
3. The admin creates a QR session at the real venue coordinates.
4. Tap **Scan QR & mark attendance** and scan the active QR.
5. Stay inside the venue radius and wait for a GPS fix of ±50 m or better.
6. Capture the face with the front camera; tap **Submit attendance**.
7. Confirm the success message, the history entry and the admin attendance record.
8. Test failure cases: expired/deactivated QR, outside radius, poor GPS accuracy, wrong face,
   duplicate scan, no face enrolled, camera/location permission denied.

## 9. Troubleshooting

- **"Cannot reach the server"**: check the phone and server share a network, the API listens on
  `0.0.0.0:8000`, the firewall allows port 8000, and `FRS_API` is the correct IP/https URL.
- **"GPS accuracy must be within 50 metres"**: move outdoors or near a window. The server
  allows the configured radius plus up to 25 m GPS tolerance.
- **"Face verification failed"**: use good light, remove glasses/hat, keep one face in frame,
  and re-enroll if the photo is old.
- **"Face is not enrolled"**: the admin must enroll the student face first.
- **PostgreSQL connection error**: confirm `FRS_DATABASE_URL`, that PostgreSQL listens on the
  expected host/port, and `psycopg[binary]` is installed.

## 10. Security checklist

- Use HTTPS for the API and dashboard in production.
- Use long random values for `FRS_JWT_SECRET`, `FRS_QR_SECRET` and `FRS_ADMIN_PASSWORD`.
- Keep `FRS_CORS_ORIGINS` to the exact dashboard origin(s).
- Limit database access to the backend host; back up PostgreSQL and the `data/images` folder.
- Students have no access to other students' records. Admin endpoints require an admin token.
- Login failures are rate-limited per account and client address (in memory, per process).
- QR codes are signed, bound to a server-side session and expire after 1–120 minutes.
- Attendance requires a valid QR code, a GPS fix inside the venue radius and a matching face.
  Duplicate attendance is blocked by a database guard table: once per student per QR session.
- Android GPS can be mocked on modified devices and a face photo is not strong liveness proof.
  Add device attestation, mock-location checks and an active liveness step before high-stakes use.
- Face images/embeddings and location data are personal data. Get consent, restrict admin
  access, set retention/deletion rules and delete student data when requested.
