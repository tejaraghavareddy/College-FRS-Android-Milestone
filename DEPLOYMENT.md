# Deployment and installation guide

This guide gives exact commands for a college server (Linux) and the Android
phone. Commands assume the project folder is `College-FRS-Android-Milestone`.

## 1. Server requirements

- Python 3.10 or newer (3.12 tested)
- PostgreSQL 14 or newer
- 2 GB RAM or more (the face models use about 300–500 MB when loaded)
- HTTPS certificate for production (for example Let's Encrypt, or Caddy with automatic HTTPS)
- Reverse proxy (Nginx or Caddy) in front of the API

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

Keep PostgreSQL listening on localhost only (`listen_addresses = 'localhost'`
in `postgresql.conf`) and do not open port 5432 in the firewall.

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
FRS_DATA_HOME=/opt/College-FRS-Android-Milestone/data
```

- `FRS_JWT_SECRET` and `FRS_QR_SECRET` must be different and at least 32 characters.
- `FRS_ENV=production` makes the server stop if `FRS_JWT_SECRET` is missing, or if
  `FRS_ADMIN_PASSWORD` is missing, shorter than 12 characters, or still the default.
- `FRS_QR_MAX_GPS_ACCURACY_M` (default 50) sets the largest GPS error accepted from a phone.
- Keep `.env` readable only by the service user: `chmod 600 .env`.

Start the API for a quick test:

```bash
uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

To use another folder for the models, set `IDVERIFY_MODELS=/path/to/models`.

### Run the backend as a service (systemd example)

```ini
# /etc/systemd/system/college-frs.service
[Unit]
Description=College FRS Attendance API
After=network.target postgresql.service

[Service]
User=www-data
Group=www-data
WorkingDirectory=/opt/College-FRS-Android-Milestone
EnvironmentFile=/opt/College-FRS-Android-Milestone/.env
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/College-FRS-Android-Milestone/.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips=127.0.0.1
Restart=on-failure
RestartSec=3
UMask=0077

[Install]
WantedBy=multi-user.target
```

```bash
sudo chown -R www-data:www-data /opt/College-FRS-Android-Milestone/data
sudo chmod 600 /opt/College-FRS-Android-Milestone/.env
sudo chown root:www-data /opt/College-FRS-Android-Milestone/.env
sudo systemctl daemon-reload
sudo systemctl enable --now college-frs
sudo journalctl -u college-frs -f
```

Notes:
- Keep one Uvicorn worker (the default). Login rate limiting and the face model
  cache are in process memory. More workers weaken the login limit.
- The service listens on `127.0.0.1:8000` only. The reverse proxy publishes HTTPS.
- After a code or `.env` change: `sudo systemctl restart college-frs`.

Check through the proxy:

```bash
curl https://attendance.yourcollege.edu/api/health
```

The reply must show `"status":"ok"` and `"database":"postgresql"`.

## 4. HTTPS reverse proxy and admin dashboard

The dashboard is static HTML/CSS/JavaScript in `web-admin/`. Serve it and the API
from the same HTTPS domain. Point `attendance.yourcollege.edu` DNS to the server first.

### Option A — Nginx + Let's Encrypt

Install Nginx and Certbot:

```bash
sudo apt update
sudo apt install -y nginx certbot python3-certbot-nginx
```

Create `/etc/nginx/sites-available/college-frs` (HTTP first, so Certbot can verify the domain):

```nginx
limit_req_zone $binary_remote_addr zone=frs_login:10m rate=10r/m;

server {
    listen 80;
    server_name attendance.yourcollege.edu;

    root /opt/College-FRS-Android-Milestone/web-admin;
    index index.html;

    client_max_body_size 25m;

    location = /api/auth/login {
        limit_req zone=frs_login burst=10 nodelay;
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
        proxy_send_timeout 120s;
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/college-frs /etc/nginx/sites-enabled/college-frs
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d attendance.yourcollege.edu
sudo certbot renew --dry-run
```

Certbot adds the TLS certificate, the 443 server block and the HTTP-to-HTTPS
redirect. Then add security headers inside the 443 `server` block and reload:

```nginx
    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-Frame-Options "DENY" always;
    add_header Referrer-Policy "no-referrer" always;
```

### Option B — Caddy (automatic HTTPS)

Create `/etc/caddy/Caddyfile`:

```
attendance.yourcollege.edu {
    root * /opt/College-FRS-Android-Milestone/web-admin
    file_server
    request_body {
        max_size 25MB
    }
    handle /api/* {
        reverse_proxy 127.0.0.1:8000
    }
}
```

```bash
sudo systemctl reload caddy
```

Add `https://attendance.yourcollege.edu` to `FRS_CORS_ORIGINS` in `.env` and
restart the backend.

On the sign-in screen, enter the API URL:
- Same domain as the dashboard (proxy above): `https://attendance.yourcollege.edu`
- Separate API host: `https://api.yourcollege.edu`

For local testing only:

```bash
python -m http.server 8080 --directory web-admin
```

Open `http://localhost:8080`, API URL `http://localhost:8000`.

## 5. Firewall

Allow only SSH, HTTP and HTTPS from outside. Do not expose port 8000 or 5432.

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'      # or: sudo ufw allow 80,443/tcp
sudo ufw enable
sudo ufw status
```

## 6. Backups and restore

Back up the database and the saved images (face enrollment images and card photos).
`FRS_DATA_HOME` in `.env` is `/opt/College-FRS-Android-Milestone/data` in this guide.

```bash
sudo install -d -m 700 /var/backups/college-frs
sudo -u postgres pg_dump -Fc college_frs | sudo tee /var/backups/college-frs/db-$(date +%F).dump >/dev/null
sudo tar czf /var/backups/college-frs/images-$(date +%F).tar.gz \
  -C /opt/College-FRS-Android-Milestone/data images
```

Daily cron (keep 14 days) in `sudo crontab -e`:

```cron
15 2 * * * sudo -u postgres pg_dump -Fc college_frs > /var/backups/college-frs/db-$(date +\%F).dump && sudo tar czf /var/backups/college-frs/images-$(date +\%F).tar.gz -C /opt/College-FRS-Android-Milestone/data images && find /var/backups/college-frs -type f -mtime +14 -delete
```

Copy backups to another machine or encrypted storage. They contain personal data.

Restore test (use a new database name so live data stays safe):

```bash
sudo -u postgres createdb -O frs_user college_frs_restore
sudo -u postgres pg_restore -d college_frs_restore --no-owner --role=frs_user \
  /var/backups/college-frs/db-YYYY-MM-DD.dump
sudo tar xzf /var/backups/college-frs/images-YYYY-MM-DD.tar.gz -C /tmp/frs-restore-check
```

## 7. Add students and QR sessions (admin workflow)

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

## 8. Android app build and release signing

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

### Create the upload keystore (once, keep it safe)

Run from the project root:

```bash
keytool -genkeypair -v \
  -keystore android/student_frs/android/upload-keystore.jks \
  -keyalg RSA -keysize 2048 -validity 10000 -alias upload
cp android/student_frs/android/key.properties.example android/student_frs/android/key.properties
```

Edit `android/student_frs/android/key.properties` (all four values are required):

```properties
storePassword=<keystore password>
keyPassword=<key password>
keyAlias=upload
storeFile=upload-keystore.jks
```

Debug builds do not need the keystore. Only release builds need it.
`upload-keystore.jks` and `key.properties` are ignored by Git. Store both, and their
passwords, in two safe places. If the keystore is lost, you cannot update the app on
Google Play with the same identity.

### Build the release APK or app bundle (HTTPS API only)

```bash
cd android/student_frs
flutter build apk --release --dart-define=FRS_API=https://attendance.yourcollege.edu
# or for Google Play:
flutter build appbundle --release --dart-define=FRS_API=https://attendance.yourcollege.edu
```

The release build requires the upload keystore. If `android/key.properties` is
missing, a store file is missing, or a value in the file is empty, Gradle stops the
build with an error that names the problem. No release APK is signed with the debug key.

Check the signature:

```bash
"$ANDROID_HOME/build-tools/35.0.0/apksigner" verify --print-certs \
  build/app/outputs/flutter-apk/app-release.apk
```

Output:
- APK: `build/app/outputs/flutter-apk/app-release.apk`
- AAB: `build/app/outputs/bundle/release/app-release.aab`

Android app behavior in production:
- The session token is stored in encrypted Android Keystore storage
  (`flutter_secure_storage`). A token saved by an older version in plain
  SharedPreferences is migrated once and the plain copy is removed.
- The app refuses a GPS fix that Android marks as a mock location.
- Release builds allow HTTPS only.

## 9. Install the APK on a phone

Option A — USB cable with developer mode:

```bash
adb install -r android/student_frs/build/app/outputs/flutter-apk/app-debug.apk
```

Option B — no cable:
1. Copy the APK to the phone (for example by email, USB storage or a file share).
2. Open the file on the phone and allow "Install unknown apps" for the file app when asked.
3. Tap **Install**.

Use the release APK for students. Debug builds are for development only.

## 10. Phone test checklist

Complete this checklist on a real Android phone before go-live:

1. Open **Student FRS** and sign in with a student account created by the admin.
2. Allow camera and location permissions when asked. Turn on precise location.
3. Close and reopen the app: the session stays signed in (token restored from Keystore).
4. The admin creates a QR session at the real venue coordinates.
5. Tap **Scan QR & mark attendance** and scan the active QR.
6. Stay inside the venue radius and wait for a GPS fix of ±50 m or better.
7. Capture the face with the front camera; tap **Submit attendance**.
8. Confirm the success message, the history entry and the admin attendance record.
9. Test failure cases: expired/deactivated QR, outside radius, poor GPS accuracy, wrong face,
   duplicate scan, no face enrolled, camera/location permission denied.
10. If developer options are available, set a mock-location app and confirm the app refuses
    the fake position.

## 11. Troubleshooting

- **"Cannot reach the server"**: check the phone and server share a network, the API listens on
  `0.0.0.0:8000` (LAN test) or the proxy is up (production), the firewall allows the port, and
  `FRS_API` is the correct IP/https URL.
- **"GPS accuracy must be within 50 metres"**: move outdoors or near a window. The server
  allows the configured radius plus up to 25 m GPS tolerance.
- **"This phone reports a mock location"**: turn off mock-location apps and developer
  options in Android settings, then try again.
- **Release build stops with "the upload keystore is not configured"**: create the upload
  keystore and `android/key.properties` as shown in section 8, then build again.
- **"Face verification failed"**: use good light, remove glasses/hat, keep one face in frame,
  and re-enroll if the photo is old.
- **"Face is not enrolled"**: the admin must enroll the student face first.
- **PostgreSQL connection error**: confirm `FRS_DATABASE_URL`, that PostgreSQL listens on the
  expected host/port, and `psycopg[binary]` is installed.
- **502 Bad Gateway from the proxy**: check `systemctl status college-frs` and
  `journalctl -u college-frs -n 100`.
- **The server stops at start with a password or secret error**: set `FRS_ENV=production`
  secrets as described in section 3.

## 12. Security checklist and remaining limitations

Checks built into this version:
- HTTPS is required for production (release Android build is HTTPS-only).
- `FRS_JWT_SECRET`, `FRS_QR_SECRET` and `FRS_ADMIN_PASSWORD` are validated in production.
- `FRS_CORS_ORIGINS` limits browser origins to the dashboard.
- Students cannot read other students' records. Admin endpoints require an admin token.
- Login failures are rate-limited per account and client address in process memory;
  Nginx `limit_req` adds a second limit on `/api/auth/login`.
- QR codes are signed, bound to a server-side session and expire after 1–120 minutes.
- A face-only attendance endpoint does not exist. Attendance requires a valid QR code, a GPS
  fix inside the venue radius and a matching enrolled face.
- Duplicate attendance is blocked by a database guard table: once per student per QR session.
- The Android app stores its token in Keystore-backed secure storage and rejects mock locations
  flagged by Android.
- Release builds require `android/key.properties` and the upload keystore. If either is
  missing, the build stops with an error. The debug key is never used for a release build.
- CSV exports neutralize formula-leading cells.

Remaining limitations to accept or address before high-stakes use:
- **Liveness / anti-spoofing is not implemented.** Face similarity compares a photo with the
  enrolled face; it does not prove a live person is in front of the camera. Add a real
  presentation-attack detection model or SDK before using this for high-stakes decisions.
- **Mock-location checks can be bypassed on rooted or modified phones.** Add Play Integrity
  or device attestation, and spot-check records, for higher assurance.
- **Single-process limits.** Login rate limiting and the face model cache live in one Uvicorn
  process. For several workers or servers, move limits to Redis and the Nginx edge.
- **Personal data.** Face images/embeddings and GPS coordinates are sensitive personal data.
  Get informed consent, restrict admin and database access, set retention/deletion rules,
  delete data on request, and protect backups.
- **Phone and proxy checks.** The real-phone checklist in section 10 and a real HTTPS proxy
  run must be completed on the deployment network; they cannot be verified on a build machine.
