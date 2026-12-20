# Android milestone handoff

The Flutter student app is complete and lives in `android/student_frs`. The native Android
project is included under `android/student_frs/android/`, so you do not need to run
`flutter create` again.

- Package ID: `edu.college.student_frs`
- App label: Student FRS
- Permissions: Internet, Camera, fine and coarse location
- Debug builds allow HTTP for local-network testing. Release builds keep HTTPS only.

The app supports student login, change password, dynamic QR scanning, foreground GPS capture
with accuracy check, front-camera live face capture, attendance submission, and attendance history.

Build and install steps are in `DEPLOYMENT.md` (section 6 and 7) and
`android/student_frs/ANDROID_BUILD_GUIDE.md`. The helper scripts in `android/tooling/` only run
`flutter pub get`.

Physical-device acceptance testing (camera, GPS, permissions, geofence, network) is still required.
