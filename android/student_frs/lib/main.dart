import 'package:flutter/material.dart';

import 'api_client.dart';
import 'models.dart';
import 'screens/home_screen.dart';
import 'screens/login_screen.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final api = ApiClient();
  await api.restore();
  runApp(StudentFrsApp(api: api));
}

class StudentFrsApp extends StatelessWidget {
  const StudentFrsApp({super.key, required this.api});

  final ApiClient api;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Student FRS',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF2453C7)),
        useMaterial3: true,
      ),
      home: AuthGate(api: api),
    );
  }
}

/// Decides between login, session validation and the signed-in home screen.
class AuthGate extends StatefulWidget {
  const AuthGate({super.key, required this.api});

  final ApiClient api;

  @override
  State<AuthGate> createState() => _AuthGateState();
}

class _AuthGateState extends State<AuthGate> {
  StudentProfile? _profile;
  bool _checking = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _restoreSession();
  }

  Future<void> _restoreSession() async {
    if (widget.api.token == null || widget.api.token!.isEmpty) {
      setState(() {
        _checking = false;
        _profile = null;
        _error = null;
      });
      return;
    }
    setState(() {
      _checking = true;
      _error = null;
    });
    try {
      final profile = await widget.api.fetchMe();
      if (!mounted) return;
      setState(() {
        _profile = profile;
        _checking = false;
      });
    } on ApiException catch (e) {
      if (e.isUnauthorized) {
        await widget.api.clearSession();
        if (!mounted) return;
        setState(() {
          _profile = null;
          _checking = false;
          _error = null;
        });
      } else {
        if (!mounted) return;
        setState(() {
          _error = e.message;
          _checking = false;
        });
      }
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _error = 'Could not check your saved session.';
        _checking = false;
      });
    }
  }

  Future<void> _signOut() async {
    await widget.api.clearSession();
    if (!mounted) return;
    setState(() {
      _profile = null;
      _error = null;
      _checking = false;
    });
  }

  @override
  Widget build(BuildContext context) {
    if (_checking) {
      return const Scaffold(
        body: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              CircularProgressIndicator(),
              SizedBox(height: 16),
              Text('Checking your session…'),
            ],
          ),
        ),
      );
    }
    if (_profile != null) {
      return HomeScreen(
        api: widget.api,
        initialProfile: _profile!,
        onSignOut: _signOut,
      );
    }
    if (_error != null) {
      return Scaffold(
        body: Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.cloud_off, size: 56, color: Theme.of(context).colorScheme.error),
                const SizedBox(height: 16),
                Text(_error!, textAlign: TextAlign.center),
                const SizedBox(height: 20),
                FilledButton(onPressed: _restoreSession, child: const Text('Retry')),
                TextButton(onPressed: _signOut, child: const Text('Sign out')),
              ],
            ),
          ),
        ),
      );
    }
    return LoginScreen(
      api: widget.api,
      onSignedIn: _restoreSession,
    );
  }
}
