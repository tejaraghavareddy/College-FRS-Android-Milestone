# The native Android project is already included in android\student_frs\android.
# This script only checks Flutter and downloads the Dart packages.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\student_frs")
if (-not (Get-Command flutter -ErrorAction SilentlyContinue)) {
  throw "Flutter SDK not found. Install Flutter 3.24+ and the Android SDK first."
}
flutter --version
flutter pub get
Write-Host "Android project is ready. See ANDROID_BUILD_GUIDE.md for build and run commands."
