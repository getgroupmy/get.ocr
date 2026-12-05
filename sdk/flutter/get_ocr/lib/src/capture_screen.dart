import 'dart:async';
import 'dart:io';
import 'dart:isolate';

import 'package:camera/camera.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:image_picker/image_picker.dart';

import 'capture.dart';
import 'gate.dart';
import 'geometry.dart';
import 'kinds.dart';
import 'process.dart';
import 'quality.dart';
import 'strings.dart';

/// Off the UI thread: only the arguments travel to the helper isolate.
Future<PreparedImage> _prepareOff(Uint8List bytes, NormRect? frame, bool measureIt, QualityThresholds t) =>
    Isolate.run(() => prepareImage(bytes, frame: frame, measureIt: measureIt, thresholds: t));

/// The camera's stream format: BGRA on iOS (its YUV is video range, 16..235,
/// so glare and the light checks would read wrong), YUV 4:2:0 elsewhere.
@visibleForTesting
ImageFormatGroup streamFormatFor(TargetPlatform p) => p == TargetPlatform.iOS ? ImageFormatGroup.bgra8888 : ImageFormatGroup.yuv420;

/// The camera's preset: 4K, so an A4 page is about 2100 x 3000 px before the
/// 2400 px cap (1080p would give it about 128 dpi, too little for small
/// print). The plugins give preview, stream and photo the same resolution.
const cameraPreset = ResolutionPreset.ultraHigh;

/// The gallery picture is re-encoded by the picker (JPEG, or PNG for a PNG),
/// so a HEIC/HEIF photo from an Android phone can be read.
const galleryImageQuality = 95;
const galleryMaxSide = 4000.0;

/// A stream frame's brightness, whatever form the phone gives it in.
LumaSource lumaSourceOf(CameraImage image, {required bool iOS}) {
  final p0 = image.planes.first;
  if (image.format.group == ImageFormatGroup.bgra8888) return BgraPlane(p0.bytes, image.width, image.height, p0.bytesPerRow);
  final y = LumaPlane(p0.bytes, image.width, image.height, p0.bytesPerRow);
  // iOS gives YUV as video range (16..235): stretched to 0..255 as on Android.
  return iOS && image.format.group == ImageFormatGroup.yuv420 ? VideoRangeLuma(y) : y;
}

/// The camera plugins' codes for "this app may not use the camera": refused
/// by the user (Android and iOS), or restricted by parental controls or a
/// device manager (iOS).
const cameraDeniedCodes = {'CameraAccessDenied', 'CameraAccessDeniedWithoutPrompt', 'CameraAccessRestricted'};

@visibleForTesting
bool isCameraDenied(CameraException e) => cameraDeniedCodes.contains(e.code) || e.code.contains('Denied');

/// A short code for an unexpected failure, shown to the user in place of the
/// plugin's own text: enough to quote to support, nothing of its internals.
@visibleForTesting
String shortErrorCode(Object e) => switch (e) {
      CameraException(:final code) => code,
      PlatformException(:final code) => code,
      FileSystemException() => 'file',
      TimeoutException() => 'timeout',
      _ => 'unexpected',
    };

/// Whether the app is in front, so the camera may run (unknown counts as in
/// front: the binding may not have heard yet).
bool _inFront() {
  final s = WidgetsBinding.instance.lifecycleState;
  return s == null || s == AppLifecycleState.resumed;
}

/// The capture screen. Push it as a full-screen route (or use
/// `GetOcr.capture`); it pops an [OcrCapture], or null when cancelled.
/// Kept thin: the measuring, the timing and the image work are the pure
/// functions of this package.
class OcrCaptureScreen extends StatefulWidget {
  const OcrCaptureScreen({
    super.key,
    required this.expect,
    this.language = 'en',
    this.thresholds = const QualityThresholds(),
    this.allowGallery = true,
    this.everyNthFrame = 4,
  });

  /// The get.ocr kind asked for, e.g. `driving_licence`.
  final String expect;
  final String language;
  final QualityThresholds thresholds;
  final bool allowGallery;

  /// The checks run on one camera frame in this many.
  final int everyNthFrame;

  @override
  State<OcrCaptureScreen> createState() => _OcrCaptureScreenState();
}

class _OcrCaptureScreenState extends State<OcrCaptureScreen> with WidgetsBindingObserver {
  late final OcrStrings t = OcrStrings(widget.language);
  late final KindSpec spec = specFor(widget.expect);
  late FrameShape frame = spec.frames.first;
  final gate = CaptureGate();

  CameraController? cam;
  String? problem;
  bool starting = false, taking = false, preparing = false, checking = false;
  int frames = 0;
  LumaGrid? previous;
  GateState state = const GateState();
  bool sampled = false;
  List<QualityNote> lastNotes = const [];
  QualityMeasure? lastMeasure;
  OcrCapture? shot;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _startCamera();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    cam?.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.inactive || s == AppLifecycleState.paused) {
      final c = cam;
      if (c == null) return;
      // Nothing may build a preview on a disposed controller.
      if (mounted) {
        setState(() => cam = null);
      } else {
        cam = null;
      }
      c.dispose();
    } else if (s == AppLifecycleState.resumed && shot == null && !preparing && !taking) {
      _startCamera();
    }
  }

  Future<void> _startCamera() async {
    if (cam != null || starting) return;
    starting = true;
    try {
      final cams = await availableCameras();
      if (cams.isEmpty) {
        if (mounted) setState(() => problem = t('noCamera'));
        return;
      }
      final back = cams.firstWhere((c) => c.lensDirection == CameraLensDirection.back, orElse: () => cams.first);
      final c = CameraController(back, cameraPreset, enableAudio: false, imageFormatGroup: streamFormatFor(defaultTargetPlatform));
      await c.initialize();
      await c.setFlashMode(FlashMode.off).catchError((_) {});
      await c.lockCaptureOrientation(DeviceOrientation.portraitUp).catchError((_) {});
      if (!mounted || !_inFront() || shot != null || taking) {
        await c.dispose();
        return;
      }
      setState(() {
        cam = c;
        problem = null;
      });
      _resetChecks();
      await c.startImageStream(_onFrame);
    } on CameraException catch (e) {
      if (mounted) setState(() => problem = isCameraDenied(e) ? t('camDenied') : t('error', {'e': shortErrorCode(e)}));
    } finally {
      starting = false;
    }
  }

  void _resetChecks() {
    gate.reset();
    previous = null;
    sampled = false;
    state = const GateState();
  }

  /// The frame on the preview, in fractions of it.
  NormRect _frameRect(CameraController c) {
    final p = c.value.previewSize!; // landscape: width is the long side
    return frameFor(p.height, p.width, frame.aspect);
  }

  void _onFrame(CameraImage image) {
    final c = cam;
    if (c == null || checking || taking || shot != null || !mounted) return;
    if (++frames % widget.everyNthFrame != 0) return;
    checking = true;
    try {
      final turns = streamQuarterTurns(
        rawWidth: image.width,
        rawHeight: image.height,
        previewPortrait: true,
        sensorOrientation: c.description.sensorOrientation,
      );
      final region = toRaw(_frameRect(c), turns);
      final check = measureRegion(lumaSourceOf(image, iOS: defaultTargetPlatform == TargetPlatform.iOS), region,
          previous: previous, t: widget.thresholds);
      final m = check.measure;
      previous = check.grid;
      lastMeasure = m;
      lastNotes = m.notes(widget.thresholds);
      final st = gate.feed(lastNotes, DateTime.now());
      setState(() {
        sampled = true;
        state = st;
      });
      if (st.capture) _take();
    } catch (_) {
      // A frame in a form this phone does not give the checks: the shutter appears after 6 s.
    } finally {
      checking = false;
    }
  }

  Future<void> _stopStream() async {
    final c = cam;
    if (c != null && c.value.isStreamingImages) await c.stopImageStream().catchError((_) {});
  }

  Future<void> _take() async {
    final c = cam;
    if (c == null || taking) return;
    setState(() => taking = true);
    try {
      await _stopStream();
      if (!mounted) return;
      if (!identical(cam, c)) {
        // Closed while the stream stopped (the app went to the background).
        setState(() => taking = false);
        return;
      }
      final rect = _frameRect(c);
      final f = await c.takePicture();
      final bytes = await f.readAsBytes();
      unawaited(File(f.path).delete().catchError((_) => File(f.path))); // nothing of the photo stays on the phone
      if (!mounted) return;
      setState(() => preparing = true);
      final out = await _prepareOff(bytes, rect, false, widget.thresholds);
      if (!mounted) return;
      setState(() {
        shot = OcrCapture(
          jpeg: out.jpeg,
          width: out.width,
          height: out.height,
          source: CaptureSource.camera,
          expect: widget.expect,
          frame: frame,
          notes: lastNotes,
          measure: lastMeasure,
        );
        preparing = false;
      });
    } catch (e) {
      if (!mounted) return;
      // The app went to the background and the controller was closed under
      // the shot: no error to show, the camera comes back with the app.
      final gone = !identical(cam, c);
      setState(() {
        if (!gone) problem = t('error', {'e': shortErrorCode(e)});
        preparing = false;
        taking = false;
      });
      _retake();
    }
  }

  Future<void> _gallery() async {
    await _stopStream();
    if (!mounted) return;
    setState(() => taking = true);
    try {
      final f = await ImagePicker().pickImage(
        source: ImageSource.gallery,
        requestFullMetadata: false,
        imageQuality: galleryImageQuality,
        maxWidth: galleryMaxSide,
        maxHeight: galleryMaxSide,
      );
      if (f == null) return _retake();
      final bytes = await f.readAsBytes();
      // Both pickers hand back the app's own copy (Android's cache, iOS's
      // tmp), never the user's original: nothing of it stays on the phone.
      unawaited(File(f.path).delete().catchError((_) => File(f.path)));
      if (!mounted) return;
      setState(() => preparing = true);
      final out = await _prepareOff(bytes, null, true, widget.thresholds);
      if (!mounted) return;
      setState(() {
        shot = OcrCapture(
          jpeg: out.jpeg,
          width: out.width,
          height: out.height,
          source: CaptureSource.gallery,
          expect: widget.expect,
          notes: out.measure?.notes(widget.thresholds) ?? const [],
          measure: out.measure,
        );
        preparing = false;
        problem = null;
      });
    } on FormatException {
      if (!mounted) return;
      setState(() {
        problem = t('unreadable');
        preparing = false;
      });
      _retake();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        problem = t('error', {'e': shortErrorCode(e)});
        preparing = false;
      });
      _retake();
    }
  }

  void _retake() {
    if (!mounted) return;
    setState(() {
      shot = null;
      taking = false;
      _resetChecks();
    });
    if (!_inFront()) return; // the camera starts again when the app comes back
    final c = cam;
    if (c == null) {
      _startCamera();
    } else if (!c.value.isStreamingImages) {
      c.startImageStream(_onFrame).catchError((_) {});
    }
  }

  void _setFrame(FrameShape f) => setState(() {
        frame = f;
        _resetChecks();
      });

  @override
  Widget build(BuildContext context) {
    final s = shot;
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        foregroundColor: Colors.white,
        leading: IconButton(icon: const Icon(Icons.close), tooltip: t('cancel'), onPressed: () => Navigator.of(context).pop()),
        title: Text(spec.promptIn(t.language)),
      ),
      body: SafeArea(child: s != null ? _review(s) : _camera()),
    );
  }

  Widget _camera() {
    final c = cam;
    final hint = !sampled ? t('fit') : (state.hint == null ? t('good') : t.hint(state.hint!));
    final good = sampled && state.hint == null;
    return Column(
      children: [
        if (spec.frames.length > 1)
          Padding(
            padding: const EdgeInsets.all(8),
            child: Wrap(spacing: 8, children: [
              for (final f in spec.frames)
                ChoiceChip(label: Text(t.frame(f)), selected: f == frame, onSelected: (_) => _setFrame(f)),
            ]),
          ),
        Expanded(
          child: Center(
            child: c != null && c.value.isInitialized
                ? AspectRatio(
                    aspectRatio: 1 / c.value.aspectRatio,
                    child: Stack(fit: StackFit.expand, children: [
                      CameraPreview(c),
                      CustomPaint(painter: _FramePainter(_frameRect(c), frame, good)),
                    ]),
                  )
                : Padding(
                    padding: const EdgeInsets.all(24),
                    child: problem != null
                        ? Text(problem!, style: const TextStyle(color: Colors.white), textAlign: TextAlign.center)
                        : const CircularProgressIndicator(),
                  ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
          child: Text(
            preparing ? t('preparing') : (c == null ? '' : hint),
            style: TextStyle(color: good ? Colors.greenAccent : Colors.white, fontSize: 18, fontWeight: FontWeight.w600),
            textAlign: TextAlign.center,
          ),
        ),
        if (frame == FrameShape.screen)
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: Text(t('screenTip'), style: const TextStyle(color: Colors.white70), textAlign: TextAlign.center),
          ),
        Padding(
          padding: const EdgeInsets.all(16),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.spaceEvenly,
            children: [
              if (widget.allowGallery)
                TextButton.icon(
                  onPressed: taking ? null : _gallery,
                  icon: const Icon(Icons.photo_library_outlined),
                  label: Text(t('gallery')),
                ),
              if (c != null && state.manual)
                FilledButton.icon(onPressed: taking ? null : _take, icon: const Icon(Icons.camera_alt), label: Text(t('shutter')))
              else if (c != null)
                TextButton(
                  onPressed: taking
                      ? null
                      : () => setState(() {
                            gate.showManual();
                            state = GateState(hint: state.hint, manual: true);
                          }),
                  child: Text(t('takeMyself')),
                ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _review(OcrCapture s) {
    final notes = s.source == CaptureSource.gallery && s.notes.isNotEmpty ? t('galleryNotes', {'n': s.notes.map(t.hint).join('; ')}) : null;
    return Column(
      children: [
        Expanded(child: Center(child: Image.memory(s.jpeg, fit: BoxFit.contain))),
        if (notes != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 0),
            child: Text(notes, style: const TextStyle(color: Colors.amberAccent), textAlign: TextAlign.center),
          ),
        Padding(
          padding: const EdgeInsets.all(16),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.spaceEvenly,
            children: [
              OutlinedButton(
                onPressed: _retake,
                style: OutlinedButton.styleFrom(foregroundColor: Colors.white),
                child: Text(t('retake')),
              ),
              FilledButton(onPressed: () => Navigator.of(context).pop(s), child: Text(t('usePhoto'))),
            ],
          ),
        ),
      ],
    );
  }
}

/// Dims everything outside the frame and outlines it: a rounded rectangle,
/// or a circle for the road tax disc.
class _FramePainter extends CustomPainter {
  _FramePainter(this.rect, this.shape, this.good);
  final NormRect rect;
  final FrameShape shape;
  final bool good;

  @override
  void paint(Canvas canvas, Size size) {
    final r = Rect.fromLTWH(rect.left * size.width, rect.top * size.height, rect.width * size.width, rect.height * size.height);
    final hole = Path();
    if (shape == FrameShape.disc) {
      hole.addOval(r);
    } else {
      hole.addRRect(RRect.fromRectAndRadius(r, Radius.circular(shape == FrameShape.card ? 14 : 6)));
    }
    final dim = Path.combine(PathOperation.difference, Path()..addRect(Offset.zero & size), hole);
    canvas.drawPath(dim, Paint()..color = Colors.black54);
    canvas.drawPath(
      hole,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 3
        ..color = good ? Colors.greenAccent : Colors.white,
    );
  }

  @override
  bool shouldRepaint(_FramePainter old) => old.rect != rect || old.shape != shape || old.good != good;
}
