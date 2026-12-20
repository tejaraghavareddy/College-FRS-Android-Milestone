import 'dart:io';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';

import '../api_client.dart';
import '../models.dart';

/// Result returned from [FaceCaptureScreen] to the home screen.
class AttendanceOutcome {
  final AttendanceSuccess? success;
  final String? errorMessage;
  final bool unauthorized;

  const AttendanceOutcome.success(this.success)
      : errorMessage = null,
        unauthorized = false;
  const AttendanceOutcome.error(this.errorMessage)
      : success = null,
        unauthorized = false;
  const AttendanceOutcome.unauthorized()
      : success = null,
        errorMessage = null,
        unauthorized = true;
}

/// Live front-camera preview with a face guide. Captures a real photo and sends
/// it with the QR token and GPS position to the backend, where the existing
/// OpenCV YuNet + SFace models verify the student's face.
class FaceCaptureScreen extends StatefulWidget {
  const FaceCaptureScreen({
    super.key,
    required this.api,
    required this.qrToken,
    required this.latitude,
    required this.longitude,
    required this.accuracyMetres,
  });

  final ApiClient api;
  final String qrToken;
  final double latitude;
  final double longitude;
  final double accuracyMetres;

  @override
  State<FaceCaptureScreen> createState() => _FaceCaptureScreenState();
}

class _FaceCaptureScreenState extends State<FaceCaptureScreen> {
  CameraController? _controller;
  bool _initializing = true;
  String? _cameraError;
  XFile? _photo;
  bool _submitting = false;
  String? _submitError;

  @override
  void initState() {
    super.initState();
    _initCamera();
  }

  Future<void> _initCamera() async {
    setState(() {
      _initializing = true;
      _cameraError = null;
    });
    CameraController? controller;
    try {
      final cameras = await availableCameras();
      if (cameras.isEmpty) {
        throw CameraException('no_camera', 'No camera was found on this device.');
      }
      CameraDescription chosen = cameras.first;
      for (final camera in cameras) {
        if (camera.lensDirection == CameraLensDirection.front) {
          chosen = camera;
          break;
        }
      }
      controller = CameraController(
        chosen,
        ResolutionPreset.high,
        enableAudio: false,
        imageFormatGroup: ImageFormatGroup.jpeg,
      );
      await controller.initialize();
      if (!mounted) {
        await controller.dispose();
        return;
      }
      setState(() {
        _controller = controller;
        _initializing = false;
      });
    } on CameraException catch (e) {
      await controller?.dispose();
      if (!mounted) return;
      setState(() {
        _initializing = false;
        _cameraError = _cameraMessage(e);
      });
    } catch (_) {
      await controller?.dispose();
      if (!mounted) return;
      setState(() {
        _initializing = false;
        _cameraError = 'Could not start the camera. Tap Retry.';
      });
    }
  }

  String _cameraMessage(CameraException e) {
    final code = e.code.toLowerCase();
    if (code.contains('accessdenied') || code.contains('permission')) {
      return 'Camera permission is denied. Allow camera access for Student FRS in phone settings, then tap Retry.';
    }
    if (code.contains('inuse')) {
      return 'The camera is busy in another app. Close that app and tap Retry.';
    }
    if (code.contains('no_camera')) {
      return 'No camera was found on this device.';
    }
    return 'Camera error. Tap Retry.';
  }

  @override
  void dispose() {
    _controller?.dispose();
    super.dispose();
  }

  Future<void> _takePicture() async {
    final controller = _controller;
    if (controller == null || !controller.value.isInitialized || _submitting) return;
    try {
      final file = await controller.takePicture();
      if (!mounted) return;
      setState(() {
        _photo = file;
        _submitError = null;
      });
    } on CameraException catch (e) {
      if (!mounted) return;
      setState(() => _submitError = _cameraMessage(e));
    } catch (_) {
      if (!mounted) return;
      setState(() => _submitError = 'Could not capture the photo. Try again.');
    }
  }

  void _retake() {
    if (_submitting) return;
    setState(() {
      _photo = null;
      _submitError = null;
    });
  }

  Future<void> _submit() async {
    final photo = _photo;
    if (photo == null || _submitting) return;
    setState(() {
      _submitting = true;
      _submitError = null;
    });
    try {
      final result = await widget.api.submitQrAttendance(
        qrToken: widget.qrToken,
        latitude: widget.latitude,
        longitude: widget.longitude,
        accuracyMetres: widget.accuracyMetres,
        faceImagePath: photo.path,
      );
      if (!mounted) return;
      Navigator.of(context).pop(AttendanceOutcome.success(result));
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.isUnauthorized) {
        Navigator.of(context).pop(const AttendanceOutcome.unauthorized());
        return;
      }
      setState(() => _submitError = e.message);
    } catch (_) {
      if (!mounted) return;
      setState(() => _submitError = 'Attendance could not be submitted. Try again.');
    } finally {
      if (mounted) setState(() => _submitting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Live face verification')),
      body: SafeArea(child: _buildBody(context)),
    );
  }

  Widget _buildBody(BuildContext context) {
    final theme = Theme.of(context);
    if (_initializing) {
      return const Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            CircularProgressIndicator(),
            SizedBox(height: 16),
            Text('Starting front camera…'),
          ],
        ),
      );
    }
    if (_cameraError != null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.no_photography_outlined,
                  size: 56, color: theme.colorScheme.error),
              const SizedBox(height: 16),
              Text(_cameraError!, textAlign: TextAlign.center),
              const SizedBox(height: 20),
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  OutlinedButton(onPressed: _initCamera, child: const Text('Retry')),
                  const SizedBox(width: 12),
                  FilledButton(
                    onPressed: () => Navigator.of(context).pop(),
                    child: const Text('Go back'),
                  ),
                ],
              ),
            ],
          ),
        ),
      );
    }

    final photo = _photo;
    return Column(
      children: [
        Container(
          width: double.infinity,
          color: theme.colorScheme.surfaceContainerHighest,
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
          child: Text(
            'Location accuracy ±${widget.accuracyMetres.toStringAsFixed(0)} m · '
            'Keep your face inside the oval in good light.',
            textAlign: TextAlign.center,
            style: theme.textTheme.bodySmall,
          ),
        ),
        Expanded(
          child: photo == null ? _buildLivePreview() : _buildPhotoPreview(photo),
        ),
        if (_submitError != null)
          Container(
            width: double.infinity,
            margin: const EdgeInsets.fromLTRB(16, 0, 16, 8),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: theme.colorScheme.errorContainer,
              borderRadius: BorderRadius.circular(10),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(Icons.error_outline, color: theme.colorScheme.onErrorContainer),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    _submitError!,
                    style: TextStyle(color: theme.colorScheme.onErrorContainer),
                  ),
                ),
              ],
            ),
          ),
        Padding(
          padding: const EdgeInsets.all(16),
          child: photo == null
              ? Column(
                  children: [
                    Text(
                      'Capture your face for verification',
                      style: theme.textTheme.titleMedium,
                    ),
                    const SizedBox(height: 12),
                    Semantics(
                      button: true,
                      label: 'Capture face photo',
                      child: InkWell(
                        onTap: _takePicture,
                        customBorder: const CircleBorder(),
                        child: Container(
                          width: 76,
                          height: 76,
                          decoration: BoxDecoration(
                            shape: BoxShape.circle,
                            color: theme.colorScheme.primary,
                            border: Border.all(
                              color: theme.colorScheme.onPrimary,
                              width: 4,
                            ),
                          ),
                          child: Icon(Icons.camera_alt,
                              size: 34, color: theme.colorScheme.onPrimary),
                        ),
                      ),
                    ),
                  ],
                )
              : Row(
                  children: [
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: _submitting ? null : _retake,
                        icon: const Icon(Icons.refresh),
                        label: const Text('Retake'),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      flex: 2,
                      child: FilledButton.icon(
                        onPressed: _submitting ? null : _submit,
                        icon: _submitting
                            ? const SizedBox(
                                width: 18,
                                height: 18,
                                child: CircularProgressIndicator(strokeWidth: 2.5),
                              )
                            : const Icon(Icons.verified_user),
                        label: Text(_submitting ? 'Verifying…' : 'Submit attendance'),
                      ),
                    ),
                  ],
                ),
        ),
      ],
    );
  }

  Widget _buildLivePreview() {
    final controller = _controller;
    if (controller == null) {
      return const Center(child: Text('Camera is not ready.'));
    }
    return Stack(
      fit: StackFit.expand,
      children: [
        Center(child: CameraPreview(controller)),
        IgnorePointer(
          child: CustomPaint(painter: _FaceGuidePainter()),
        ),
      ],
    );
  }

  Widget _buildPhotoPreview(XFile photo) {
    return Stack(
      fit: StackFit.expand,
      children: [
        Image.file(File(photo.path), fit: BoxFit.cover),
        Positioned(
          left: 16,
          right: 16,
          bottom: 12,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: Colors.black.withValues(alpha: 0.65),
              borderRadius: BorderRadius.circular(10),
            ),
            child: const Text(
              'Check that your face is clear and fully visible before you submit.',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white, fontSize: 13),
            ),
          ),
        ),
      ],
    );
  }
}

class _FaceGuidePainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final ovalWidth = size.width * 0.68;
    final ovalHeight = ovalWidth * 1.3;
    final rect = Rect.fromCenter(center: center, width: ovalWidth, height: ovalHeight);
    final paint = Paint()
      ..color = Colors.white
      ..style = PaintingStyle.stroke
      ..strokeWidth = 4;
    canvas.drawOval(rect, paint);
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}
