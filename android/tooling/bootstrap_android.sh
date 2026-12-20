#!/usr/bin/env bash
# The native Android project is already included in android/student_frs/android.
# This script only checks Flutter and downloads the Dart packages.
set -euo pipefail
cd "$(dirname "$0")/../student_frs"
command -v flutter >/dev/null 2>&1 || { echo "Flutter SDK not found. Install Flutter 3.24+ and the Android SDK first."; exit 1; }
flutter --version
flutter pub get
echo "Android project is ready. See ANDROID_BUILD_GUIDE.md for build and run commands."
