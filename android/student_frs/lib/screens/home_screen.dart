import 'package:flutter/material.dart';
import 'package:geolocator/geolocator.dart';
import 'package:intl/intl.dart';

import '../api_client.dart';
import '../config.dart';
import '../models.dart';
import '../services/location_service.dart';
import 'face_capture_screen.dart';
import 'qr_scanner_screen.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({
    super.key,
    required this.api,
    required this.initialProfile,
    required this.onSignOut,
  });

  final ApiClient api;
  final StudentProfile initialProfile;
  final Future<void> Function() onSignOut;

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  late StudentProfile _profile;
  List<AttendanceRecord> _history = [];
  bool _loading = true;
  bool _busy = false;
  String? _loadError;
  String? _actionError;
  AttendanceSuccess? _lastSuccess;

  @override
  void initState() {
    super.initState();
    _profile = widget.initialProfile;
    _load();
  }

  Future<void> _load() async {
    try {
      final results = await Future.wait([
        widget.api.fetchMe(),
        widget.api.fetchHistory(),
      ]);
      if (!mounted) return;
      setState(() {
        _profile = results[0] as StudentProfile;
        _history = results[1] as List<AttendanceRecord>;
        _loadError = null;
        _loading = false;
      });
    } on ApiException catch (e) {
      if (e.isUnauthorized) {
        await widget.onSignOut();
        return;
      }
      if (mounted) {
        setState(() {
          _loadError = e.message;
          _loading = false;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _loadError = 'Could not load your attendance. Pull down to try again.';
          _loading = false;
        });
      }
    }
  }

  String _formatTime(String? iso) {
    if (iso == null || iso.isEmpty) return '—';
    final parsed = DateTime.tryParse(iso);
    if (parsed == null) return iso;
    return DateFormat('EEE, d MMM yyyy · h:mm a').format(parsed.toLocal());
  }

  Future<bool?> _confirm(String title, String message, {String action = 'Try again'}) {
    return showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(title),
        content: Text(message),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: Text(action),
          ),
        ],
      ),
    );
  }

  Future<void> _showSuccessDialog(AttendanceSuccess success) {
    return showDialog<void>(
      context: context,
      builder: (context) => AlertDialog(
        icon: const Icon(Icons.verified, color: Colors.green, size: 48),
        title: const Text('Attendance recorded'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Session: ${success.sessionLabel}'),
            const SizedBox(height: 6),
            Text('Time: ${_formatTime(success.recordedAt)}'),
            const SizedBox(height: 6),
            Text('Face match score: ${success.similarity.toStringAsFixed(3)}'),
            const SizedBox(height: 6),
            Text('Distance from venue: ${success.gpsDistanceM.toStringAsFixed(1)} m'),
          ],
        ),
        actions: [
          FilledButton(
            onPressed: () => Navigator.of(context).pop(),
            child: const Text('Done'),
          ),
        ],
      ),
    );
  }

  Future<void> _startAttendance() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _actionError = null;
      _lastSuccess = null;
    });
    try {
      if (!_profile.enrolled) {
        throw const ApiException(
          'Your face is not enrolled yet. Contact your college administrator.',
        );
      }
      final qr = await Navigator.of(context).push<String>(
        MaterialPageRoute(builder: (_) => const QrScannerScreen()),
      );
      if (!mounted) return;
      if (qr == null || qr.trim().isEmpty) return;

      // GPS verification: require a reasonably accurate fix inside the app limit.
      Position? position;
      while (mounted) {
        try {
          final fix = await LocationService.currentPosition();
          if (fix.accuracy > maxGpsAccuracyMetres) {
            final retry = await _confirm(
              'Weak GPS signal',
              'GPS accuracy is ±${fix.accuracy.toStringAsFixed(0)} m. '
                  'Attendance needs ±${maxGpsAccuracyMetres.toStringAsFixed(0)} m or better. '
                  'Move to an open area near the venue and try again.',
            );
            if (retry != true || !mounted) return;
            continue;
          }
          position = fix;
          break;
        } on LocationException catch (e) {
          if (!mounted) return;
          await showDialog<void>(
            context: context,
            builder: (context) => AlertDialog(
              title: const Text('Location check failed'),
              content: Text(e.message),
              actions: [
                FilledButton(
                  onPressed: () => Navigator.of(context).pop(),
                  child: const Text('OK'),
                ),
              ],
            ),
          );
          return;
        }
      }
      if (position == null || !mounted) return;

      final outcome = await Navigator.of(context).push<AttendanceOutcome>(
        MaterialPageRoute(
          builder: (_) => FaceCaptureScreen(
            api: widget.api,
            qrToken: qr.trim(),
            latitude: position!.latitude,
            longitude: position.longitude,
            accuracyMetres: position.accuracy,
          ),
        ),
      );
      if (!mounted) return;
      if (outcome == null) return;
      if (outcome.unauthorized) {
        await widget.onSignOut();
        return;
      }
      if (outcome.success != null) {
        setState(() => _lastSuccess = outcome.success);
        await _load();
        if (mounted) await _showSuccessDialog(outcome.success!);
      } else if (outcome.errorMessage != null) {
        setState(() => _actionError = outcome.errorMessage);
      }
    } on ApiException catch (e) {
      if (e.isUnauthorized) {
        await widget.onSignOut();
        return;
      }
      if (mounted) setState(() => _actionError = e.message);
    } catch (_) {
      if (mounted) setState(() => _actionError = 'Could not complete attendance. Please try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _changePassword() async {
    final changed = await showDialog<bool>(
      context: context,
      builder: (_) => _ChangePasswordDialog(api: widget.api),
    );
    if (changed == true && mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Password updated.')),
      );
    }
  }

  Future<void> _signOut() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Sign out?'),
        content: const Text('You will need your username and password to sign in again.'),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('Sign out'),
          ),
        ],
      ),
    );
    if (confirmed == true) await widget.onSignOut();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final name = (_profile.fullName?.trim().isNotEmpty ?? false)
        ? _profile.fullName!.trim()
        : _profile.username;
    final initial = name.isNotEmpty ? name.substring(0, 1).toUpperCase() : 'S';
    return Scaffold(
      appBar: AppBar(
        title: const Text('Student FRS Attendance'),
        actions: [
          IconButton(
            tooltip: 'Refresh',
            onPressed: _busy ? null : _load,
            icon: const Icon(Icons.refresh),
          ),
          PopupMenuButton<String>(
            onSelected: (value) {
              if (value == 'password') _changePassword();
              if (value == 'signout') _signOut();
            },
            itemBuilder: (context) => const [
              PopupMenuItem(
                value: 'password',
                child: ListTile(
                  leading: Icon(Icons.lock_reset),
                  title: Text('Change password'),
                  contentPadding: EdgeInsets.zero,
                ),
              ),
              PopupMenuItem(
                value: 'signout',
                child: ListTile(
                  leading: Icon(Icons.logout),
                  title: Text('Sign out'),
                  contentPadding: EdgeInsets.zero,
                ),
              ),
            ],
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.all(16),
          children: [
            Card(
              elevation: 0,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(16),
                side: BorderSide(color: theme.colorScheme.outlineVariant),
              ),
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Row(
                  children: [
                    CircleAvatar(
                      radius: 26,
                      child: Text(initial, style: const TextStyle(fontSize: 20)),
                    ),
                    const SizedBox(width: 14),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(name,
                              style: theme.textTheme.titleMedium
                                  ?.copyWith(fontWeight: FontWeight.bold)),
                          const SizedBox(height: 2),
                          Text('Student ID: ${_profile.studentId.isEmpty ? '—' : _profile.studentId}',
                              style: theme.textTheme.bodyMedium),
                        ],
                      ),
                    ),
                    Chip(
                      avatar: Icon(
                        _profile.enrolled ? Icons.verified_user : Icons.warning_amber,
                        size: 18,
                        color: _profile.enrolled ? Colors.green.shade700 : Colors.orange.shade800,
                      ),
                      label: Text(_profile.enrolled ? 'Face enrolled' : 'Not enrolled'),
                      visualDensity: VisualDensity.compact,
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: _StatCard(
                    label: 'Present days',
                    value: '${_profile.presentDays}',
                    icon: Icons.event_available,
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: _StatCard(
                    label: 'Last attendance',
                    value: _profile.lastPresentAt == null
                        ? '—'
                        : DateFormat('d MMM yyyy').format(
                            DateTime.tryParse(_profile.lastPresentAt!)?.toLocal() ??
                                DateTime.now()),
                    icon: Icons.history,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 16),
            Card(
              elevation: 0,
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(16),
                side: BorderSide(color: theme.colorScheme.outlineVariant),
              ),
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text('Mark attendance',
                        style: theme.textTheme.titleMedium
                            ?.copyWith(fontWeight: FontWeight.bold)),
                    const SizedBox(height: 8),
                    const Text('1. Scan the classroom QR code\n'
                        '2. Confirm your GPS location (stay inside the venue radius)\n'
                        '3. Capture your face with the front camera for live verification'),
                    const SizedBox(height: 14),
                    FilledButton.icon(
                      onPressed: _busy ? null : _startAttendance,
                      style: FilledButton.styleFrom(
                        minimumSize: const Size.fromHeight(52),
                      ),
                      icon: _busy
                          ? const SizedBox(
                              width: 20,
                              height: 20,
                              child: CircularProgressIndicator(strokeWidth: 2.5),
                            )
                          : const Icon(Icons.qr_code_scanner),
                      label: Text(_busy ? 'Verifying attendance…' : 'Scan QR & mark attendance'),
                    ),
                    if (_actionError != null) ...[
                      const SizedBox(height: 12),
                      _Banner(
                        color: theme.colorScheme.errorContainer,
                        textColor: theme.colorScheme.onErrorContainer,
                        icon: Icons.error_outline,
                        text: _actionError!,
                      ),
                    ],
                    if (_lastSuccess != null) ...[
                      const SizedBox(height: 12),
                      _Banner(
                        color: Colors.green.shade50,
                        textColor: Colors.green.shade900,
                        icon: Icons.check_circle_outline,
                        text: 'Attendance verified for "${_lastSuccess!.sessionLabel}" '
                            'at ${_formatTime(_lastSuccess!.recordedAt)}.',
                      ),
                    ],
                  ],
                ),
              ),
            ),
            const SizedBox(height: 20),
            Row(
              children: [
                Expanded(
                  child: Text('Attendance history',
                      style: theme.textTheme.titleMedium
                          ?.copyWith(fontWeight: FontWeight.bold)),
                ),
                if (_loading) const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)),
              ],
            ),
            if (_loadError != null) ...[
              const SizedBox(height: 10),
              _Banner(
                color: theme.colorScheme.errorContainer,
                textColor: theme.colorScheme.onErrorContainer,
                icon: Icons.cloud_off,
                text: _loadError!,
              ),
            ],
            const SizedBox(height: 8),
            if (!_loading && _history.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 28),
                child: Column(
                  children: [
                    Icon(Icons.event_note, size: 44, color: theme.colorScheme.outline),
                    const SizedBox(height: 8),
                    const Text('No attendance records yet.'),
                    const SizedBox(height: 4),
                    Text('Your verified attendance will appear here.',
                        style: theme.textTheme.bodySmall),
                  ],
                ),
              )
            else
              ..._history.map((record) => Card(
                    elevation: 0,
                    margin: const EdgeInsets.only(bottom: 8),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(12),
                      side: BorderSide(color: theme.colorScheme.outlineVariant),
                    ),
                    child: ListTile(
                      leading: Icon(
                        record.result == 'VERIFIED'
                            ? Icons.check_circle
                            : Icons.cancel_outlined,
                        color: record.result == 'VERIFIED' ? Colors.green : Colors.red,
                      ),
                      title: Text(
                        record.sessionLabel?.isNotEmpty == true
                            ? record.sessionLabel!
                            : 'Attendance',
                        style: const TextStyle(fontWeight: FontWeight.w600),
                      ),
                      subtitle: Text(
                        '${_formatTime(record.createdAt)} · ${record.method}'
                        '${record.similarity != null ? ' · similarity ${record.similarity!.toStringAsFixed(3)}' : ''}'
                        '${record.gpsDistanceM != null ? ' · ${record.gpsDistanceM!.toStringAsFixed(1)} m from venue' : ''}',
                      ),
                      trailing: Text(record.result, style: theme.textTheme.labelSmall),
                    ),
                  )),
            const SizedBox(height: 16),
            Text('Server: $apiBase', textAlign: TextAlign.center, style: theme.textTheme.bodySmall),
          ],
        ),
      ),
    );
  }
}

class _StatCard extends StatelessWidget {
  const _StatCard({required this.label, required this.value, required this.icon});
  final String label;
  final String value;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: theme.colorScheme.outlineVariant),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(icon, size: 20, color: theme.colorScheme.primary),
            const SizedBox(height: 8),
            Text(value, style: theme.textTheme.titleLarge?.copyWith(fontWeight: FontWeight.bold)),
            Text(label, style: theme.textTheme.bodySmall),
          ],
        ),
      ),
    );
  }
}

class _Banner extends StatelessWidget {
  const _Banner({
    required this.color,
    required this.textColor,
    required this.icon,
    required this.text,
  });
  final Color color;
  final Color textColor;
  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(10)),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, color: textColor, size: 20),
          const SizedBox(width: 8),
          Expanded(child: Text(text, style: TextStyle(color: textColor))),
        ],
      ),
    );
  }
}

class _ChangePasswordDialog extends StatefulWidget {
  const _ChangePasswordDialog({required this.api});
  final ApiClient api;

  @override
  State<_ChangePasswordDialog> createState() => _ChangePasswordDialogState();
}

class _ChangePasswordDialogState extends State<_ChangePasswordDialog> {
  final _formKey = GlobalKey<FormState>();
  final _current = TextEditingController();
  final _new = TextEditingController();
  final _confirm = TextEditingController();
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _current.dispose();
    _new.dispose();
    _confirm.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_busy) return;
    if (!(_formKey.currentState?.validate() ?? false)) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.api.changePassword(_current.text, _new.text);
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } catch (_) {
      if (mounted) setState(() => _error = 'Password could not be changed. Try again.');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AlertDialog(
      title: const Text('Change password'),
      content: Form(
        key: _formKey,
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextFormField(
                controller: _current,
                obscureText: true,
                enabled: !_busy,
                decoration: const InputDecoration(labelText: 'Current password'),
                validator: (v) => (v == null || v.isEmpty) ? 'Enter your current password' : null,
              ),
              TextFormField(
                controller: _new,
                obscureText: true,
                enabled: !_busy,
                decoration: const InputDecoration(
                  labelText: 'New password',
                  helperText: 'At least 8 characters, with a letter and a number',
                ),
                validator: (v) {
                  final value = v ?? '';
                  if (value.length < 8) return 'Use at least 8 characters';
                  if (!RegExp(r'[A-Za-z]').hasMatch(value) || !RegExp(r'\d').hasMatch(value)) {
                    return 'Use at least one letter and one number';
                  }
                  if (value == _current.text) return 'Choose a different password';
                  return null;
                },
              ),
              TextFormField(
                controller: _confirm,
                obscureText: true,
                enabled: !_busy,
                decoration: const InputDecoration(labelText: 'Confirm new password'),
                validator: (v) => v != _new.text ? 'Passwords do not match' : null,
              ),
              if (_error != null) ...[
                const SizedBox(height: 10),
                Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
              ],
            ],
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _busy ? null : () => Navigator.of(context).pop(false),
          child: const Text('Cancel'),
        ),
        FilledButton(
          onPressed: _busy ? null : _save,
          child: _busy
              ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2.5))
              : const Text('Update password'),
        ),
      ],
    );
  }
}
