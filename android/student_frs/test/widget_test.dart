import 'package:flutter_test/flutter_test.dart';
import 'package:student_frs/models.dart';

void main() {
  test('StudentProfile parses API response with summary', () {
    final profile = StudentProfile.fromJson({
      'username': 's_ravi',
      'student_id': 'CS2024001',
      'full_name': 'Ravi Kumar',
      'enrolled': true,
      'summary': {'present_days': 12, 'last_present_at': '2026-12-20T09:00:00+00:00'},
    });
    expect(profile.studentId, 'CS2024001');
    expect(profile.fullName, 'Ravi Kumar');
    expect(profile.enrolled, isTrue);
    expect(profile.presentDays, 12);
    expect(profile.lastPresentAt, '2026-12-20T09:00:00+00:00');
  });

  test('StudentProfile tolerates missing optional fields', () {
    final profile = StudentProfile.fromJson({'username': 'u1', 'student_id': 'S1'});
    expect(profile.enrolled, isFalse);
    expect(profile.presentDays, 0);
    expect(profile.fullName, isNull);
  });

  test('AttendanceRecord parses history row', () {
    final record = AttendanceRecord.fromJson({
      'id': 7,
      'created_at': '2026-12-20T09:15:00+00:00',
      'result': 'VERIFIED',
      'live_vs_enrolled': 0.812,
      'verification_method': 'qr+face+gps',
      'session_label': 'Math 101',
      'gps_distance_m': 12.5,
    });
    expect(record.id, 7);
    expect(record.result, 'VERIFIED');
    expect(record.similarity, closeTo(0.812, 0.0001));
    expect(record.method, 'qr+face+gps');
    expect(record.sessionLabel, 'Math 101');
    expect(record.gpsDistanceM, 12.5);
  });

  test('AttendanceSuccess parses verification response', () {
    final success = AttendanceSuccess.fromJson({
      'student_id': 'S1',
      'full_name': 'Asha Rao',
      'recorded_at': '2026-12-20T09:15:00+00:00',
      'similarity': 0.77,
      'session_label': 'Physics',
      'gps_distance_m': 8.2,
    });
    expect(success.sessionLabel, 'Physics');
    expect(success.similarity, closeTo(0.77, 0.0001));
    expect(success.gpsDistanceM, 8.2);
  });

  test('LoginResult parses login response', () {
    final login = LoginResult.fromJson({
      'access_token': 'abc.def.ghi',
      'username': 's_ravi',
      'role': 'student',
      'student_id': 'CS2024001',
    });
    expect(login.token, 'abc.def.ghi');
    expect(login.role, 'student');
    expect(login.studentId, 'CS2024001');
  });
}
