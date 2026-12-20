import 'dart:async';

import 'package:geolocator/geolocator.dart';

class LocationException implements Exception {
  final String message;
  const LocationException(this.message);
  @override
  String toString() => message;
}

/// Foreground location capture with clear permission handling.
class LocationService {
  static Future<Position> currentPosition() async {
    final serviceOn = await Geolocator.isLocationServiceEnabled();
    if (!serviceOn) {
      throw const LocationException(
        'GPS is turned off. Turn on location in your device settings and try again.',
      );
    }
    var permission = await Geolocator.checkPermission();
    if (permission == LocationPermission.denied) {
      permission = await Geolocator.requestPermission();
    }
    if (permission == LocationPermission.denied) {
      throw const LocationException(
        'Location permission is required to confirm that you are at the class venue.',
      );
    }
    if (permission == LocationPermission.deniedForever) {
      throw const LocationException(
        'Location permission is blocked. Open Settings > Apps > Student FRS > Permissions and allow location, then try again.',
      );
    }
    try {
      final fix = await Geolocator.getCurrentPosition(
        locationSettings: const LocationSettings(
          accuracy: LocationAccuracy.high,
          timeLimit: Duration(seconds: 25),
        ),
      );
      if (fix.isMocked) {
        throw const LocationException(
          'This phone reports a mock location. Turn off mock-location apps and developer options, then try again.',
        );
      }
      return fix;
    } on LocationException {
      rethrow;
    } on TimeoutException {
      throw const LocationException(
        'Could not get a GPS fix in time. Move near a window or outdoors and try again.',
      );
    } on LocationServiceDisabledException {
      throw const LocationException(
        'GPS is turned off. Turn on location in your device settings and try again.',
      );
    } catch (_) {
      throw const LocationException(
        'Could not read your location. Check GPS settings and try again.',
      );
    }
  }
}
