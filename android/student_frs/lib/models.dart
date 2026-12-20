// Data models returned by the College FRS API.

int _asInt(dynamic value, [int fallback = 0]) {
  if (value is int) return value;
  if (value is num) return value.toInt();
  if (value is String) return int.tryParse(value) ?? fallback;
  return fallback;
}

double? _asDouble(dynamic value) {
  if (value == null) return null;
  if (value is num) return value.toDouble();
  if (value is String) return double.tryParse(value);
  return null;
}

class StudentProfile {
  final String username;
  final String studentId;
  final String? fullName;
  final bool enrolled;
  final int presentDays;
  final String? lastPresentAt;

  const StudentProfile({
    required this.username,
    required this.studentId,
    this.fullName,
    required this.enrolled,
    required this.presentDays,
    this.lastPresentAt,
  });

  factory StudentProfile.fromJson(Map<String, dynamic> json) {
    final summary = json['summary'];
    final map = summary is Map ? Map<String, dynamic>.from(summary) : <String, dynamic>{};
    return StudentProfile(
      username: (json['username'] ?? '').toString(),
      studentId: (json['student_id'] ?? '').toString(),
      fullName: json['full_name']?.toString(),
      enrolled: json['enrolled'] == true,
      presentDays: _asInt(map['present_days']),
      lastPresentAt: map['last_present_at']?.toString(),
    );
  }
}

class AttendanceRecord {
  final int id;
  final String createdAt;
  final String result;
  final double? similarity;
  final String method;
  final String? sessionLabel;
  final double? gpsDistanceM;

  const AttendanceRecord({
    required this.id,
    required this.createdAt,
    required this.result,
    this.similarity,
    required this.method,
    this.sessionLabel,
    this.gpsDistanceM,
  });

  factory AttendanceRecord.fromJson(Map<String, dynamic> json) {
    return AttendanceRecord(
      id: _asInt(json['id']),
      createdAt: (json['created_at'] ?? '').toString(),
      result: (json['result'] ?? '').toString(),
      similarity: _asDouble(json['live_vs_enrolled']),
      method: (json['verification_method'] ?? 'face').toString(),
      sessionLabel: json['session_label']?.toString(),
      gpsDistanceM: _asDouble(json['gps_distance_m']),
    );
  }

  DateTime? get createdAtLocal {
    final parsed = DateTime.tryParse(createdAt);
    return parsed?.toLocal();
  }
}

class AttendanceSuccess {
  final String studentId;
  final String fullName;
  final String recordedAt;
  final double similarity;
  final String sessionLabel;
  final double gpsDistanceM;

  const AttendanceSuccess({
    required this.studentId,
    required this.fullName,
    required this.recordedAt,
    required this.similarity,
    required this.sessionLabel,
    required this.gpsDistanceM,
  });

  factory AttendanceSuccess.fromJson(Map<String, dynamic> json) {
    return AttendanceSuccess(
      studentId: (json['student_id'] ?? '').toString(),
      fullName: (json['full_name'] ?? '').toString(),
      recordedAt: (json['recorded_at'] ?? '').toString(),
      similarity: _asDouble(json['similarity']) ?? 0,
      sessionLabel: (json['session_label'] ?? '').toString(),
      gpsDistanceM: _asDouble(json['gps_distance_m']) ?? 0,
    );
  }
}

class LoginResult {
  final String token;
  final String username;
  final String role;
  final String? studentId;

  const LoginResult({
    required this.token,
    required this.username,
    required this.role,
    this.studentId,
  });

  factory LoginResult.fromJson(Map<String, dynamic> json) {
    return LoginResult(
      token: (json['access_token'] ?? '').toString(),
      username: (json['username'] ?? '').toString(),
      role: (json['role'] ?? '').toString(),
      studentId: json['student_id']?.toString(),
    );
  }
}
