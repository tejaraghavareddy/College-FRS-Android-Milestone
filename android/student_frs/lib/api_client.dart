import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'config.dart';
import 'models.dart';

/// Error with a user-readable message. [statusCode] is null for network errors.
class ApiException implements Exception {
  final String message;
  final int? statusCode;

  const ApiException(this.message, {this.statusCode});

  bool get isUnauthorized => statusCode == 401;

  @override
  String toString() => message;
}

/// Talks to the FastAPI backend. Stores the session token in encrypted
/// Android Keystore storage through flutter_secure_storage.
class ApiClient {
  ApiClient({String? baseUrl}) : baseUrl = (baseUrl ?? apiBase).replaceAll(RegExp(r'/+$'), '') {
    _http = http.Client();
  }

  static const String _tokenKey = 'frs_token';
  static const FlutterSecureStorage _secureStorage = FlutterSecureStorage();
  final String baseUrl;
  late http.Client _http;
  String? token;

  Map<String, String> get _authHeaders {
    final t = token;
    if (t == null || t.isEmpty) return const {};
    return {'Authorization': 'Bearer $t'};
  }

  Future<void> restore() async {
    try {
      token = await _secureStorage.read(key: _tokenKey);
      if (token != null && token!.isNotEmpty) return;
      // One-time migration from the old plain SharedPreferences copy.
      final prefs = await SharedPreferences.getInstance();
      final legacy = prefs.getString(_tokenKey);
      if (legacy != null && legacy.isNotEmpty) {
        await _secureStorage.write(key: _tokenKey, value: legacy);
        await prefs.remove(_tokenKey);
        token = legacy;
      }
    } catch (_) {
      // Treat an unreadable Keystore entry as signed out.
      token = null;
    }
  }

  Future<void> _saveToken(String value) async {
    token = value;
    await _secureStorage.write(key: _tokenKey, value: value);
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_tokenKey);
  }

  Future<void> clearSession() async {
    token = null;
    try {
      await _secureStorage.delete(key: _tokenKey);
    } catch (_) {
      // The token is already cleared in memory.
    }
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_tokenKey);
  }

  String _extractDetail(http.Response response) {
    try {
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is Map) {
        final detail = decoded['detail'];
        if (detail is String && detail.isNotEmpty) return detail;
        if (detail is List) {
          return detail
              .map((item) {
                if (item is Map) {
                  final loc = item['loc'];
                  final msg = item['msg']?.toString() ?? 'Invalid value';
                  if (loc is List && loc.isNotEmpty) {
                    final field = loc.last.toString();
                    return '$field: $msg';
                  }
                  return msg;
                }
                return item.toString();
              })
              .join('; ');
        }
      }
    } catch (_) {
      // Fall through to the generic message.
    }
    if (response.statusCode == 401) return 'Sign in required. Your session may have expired.';
    if (response.statusCode == 403) return 'The server refused this request.';
    if (response.statusCode >= 500) return 'The server had a problem. Please try again.';
    return 'Request failed (${response.statusCode}).';
  }

  Never _throwNetwork(Object error) {
    if (error is TimeoutException) {
      throw const ApiException('The server did not respond in time. Check your connection and try again.');
    }
    if (error is SocketException || error is http.ClientException) {
      throw ApiException('Cannot reach the server at $baseUrl. Check Wi-Fi/mobile data and the server address.');
    }
    if (error is FormatException) {
      throw const ApiException('The server sent an invalid response.');
    }
    throw const ApiException('Network error. Check your connection and try again.');
  }

  Map<String, dynamic> _decodeObject(http.Response response) {
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw ApiException(_extractDetail(response), statusCode: response.statusCode);
    }
    try {
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is Map<String, dynamic>) return decoded;
      throw const ApiException('The server sent an unexpected response.');
    } on ApiException {
      rethrow;
    } catch (_) {
      throw const ApiException('The server sent an invalid response.');
    }
  }

  Future<Map<String, dynamic>> _request(
    String method,
    String path, {
    Map<String, dynamic>? body,
    bool authenticated = true,
  }) async {
    final uri = Uri.parse('$baseUrl$path');
    final headers = <String, String>{
      'Accept': 'application/json',
      if (body != null) 'Content-Type': 'application/json',
      if (authenticated) ..._authHeaders,
    };
    try {
      late http.Response response;
      final encoded = body == null ? null : jsonEncode(body);
      switch (method) {
        case 'POST':
          response = await _http.post(uri, headers: headers, body: encoded).timeout(apiTimeout);
          break;
        case 'GET':
        default:
          response = await _http.get(uri, headers: headers).timeout(apiTimeout);
      }
      return _decodeObject(response);
    } catch (error) {
      if (error is ApiException) rethrow;
      _throwNetwork(error);
    }
  }

  Future<LoginResult> login(String username, String password) async {
    final data = await _request(
      'POST',
      '/api/auth/login',
      body: {'username': username.trim(), 'password': password},
      authenticated: false,
    );
    final result = LoginResult.fromJson(data);
    if (result.role != 'student') {
      throw const ApiException('Use a student account in this app. Administrator accounts use the web dashboard.');
    }
    if (result.token.isEmpty) {
      throw const ApiException('The server did not return a session token.');
    }
    await _saveToken(result.token);
    return result;
  }

  Future<StudentProfile> fetchMe() async {
    final data = await _request('GET', '/api/student/me');
    return StudentProfile.fromJson(data);
  }

  Future<List<AttendanceRecord>> fetchHistory() async {
    final response = await _getList('/api/student/attendance');
    return response.map(AttendanceRecord.fromJson).toList();
  }

  Future<List<Map<String, dynamic>>> _getList(String path) async {
    final uri = Uri.parse('$baseUrl$path');
    try {
      final response = await _http
          .get(uri, headers: {'Accept': 'application/json', ..._authHeaders})
          .timeout(apiTimeout);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw ApiException(_extractDetail(response), statusCode: response.statusCode);
      }
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is List) {
        return decoded.whereType<Map>().map(Map<String, dynamic>.from).toList();
      }
      throw const ApiException('The server sent an unexpected response.');
    } catch (error) {
      if (error is ApiException) rethrow;
      _throwNetwork(error);
    }
  }

  Future<void> changePassword(String currentPassword, String newPassword) async {
    await _request(
      'POST',
      '/api/auth/change-password',
      body: {'current_password': currentPassword, 'new_password': newPassword},
    );
  }

  /// Submits the scanned QR token, GPS position and live face photo together.
  /// The backend checks QR signature/session, geofence, duplicate attendance
  /// and face similarity against the enrolled OpenCV embedding.
  Future<AttendanceSuccess> submitQrAttendance({
    required String qrToken,
    required double latitude,
    required double longitude,
    required double accuracyMetres,
    required String faceImagePath,
  }) async {
    final uri = Uri.parse('$baseUrl/api/student/attendance/qr');
    final faceFile = File(faceImagePath);
    if (!await faceFile.exists()) {
      throw const ApiException('Face photo is missing. Capture your face again.');
    }
    try {
      final request = http.MultipartRequest('POST', uri)
        ..headers.addAll(_authHeaders)
        ..fields['qr_token'] = qrToken
        ..fields['latitude'] = latitude.toStringAsFixed(7)
        ..fields['longitude'] = longitude.toStringAsFixed(7)
        ..fields['accuracy_m'] = accuracyMetres.toStringAsFixed(1)
        ..files.add(await http.MultipartFile.fromPath(
          'live_face',
          faceImagePath,
          filename: 'live_face.jpg',
        ));
      final streamed = await request.send().timeout(uploadTimeout);
      final response = await http.Response.fromStream(streamed);
      final data = _decodeObject(response);
      return AttendanceSuccess.fromJson(data);
    } catch (error) {
      if (error is ApiException) rethrow;
      _throwNetwork(error);
    }
  }

  void dispose() {
    _http.close();
  }
}
