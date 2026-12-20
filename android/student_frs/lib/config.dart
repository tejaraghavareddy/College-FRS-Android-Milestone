/// App-wide configuration.
///
/// The backend URL is fixed at build/run time:
///   flutter run --dart-define=FRS_API=http://10.0.2.2:8000   (emulator)
///   flutter run --dart-define=FRS_API=http://192.168.1.20:8000 (phone on LAN)
const String apiBase = String.fromEnvironment(
  'FRS_API',
  defaultValue: 'http://10.0.2.2:8000',
);

const Duration apiTimeout = Duration(seconds: 45);
const Duration uploadTimeout = Duration(seconds: 90);

/// Client-side GPS accuracy limit. The server enforces the same default.
const double maxGpsAccuracyMetres = 50;
