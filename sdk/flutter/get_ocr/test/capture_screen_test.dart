import 'dart:async';
import 'dart:io';

import 'package:camera/camera.dart';
import 'package:camera_platform_interface/camera_platform_interface.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:get_ocr/get_ocr.dart';
import 'package:get_ocr/src/capture_screen.dart' show cameraPreset, isCameraDenied, lumaSourceOf, shortErrorCode, streamFormatFor;
import 'package:image_picker_platform_interface/image_picker_platform_interface.dart';

/// A camera with no device behind it: it records what it was asked for.
class FakeCamera extends CameraPlatform {
  int created = 0, disposed = 0;
  MediaSettings? settings;
  ImageFormatGroup? format;
  Completer<XFile>? picture;
  PlatformException? initError;

  @override
  Future<List<CameraDescription>> availableCameras() async =>
      const [CameraDescription(name: 'back', lensDirection: CameraLensDirection.back, sensorOrientation: 90)];

  @override
  Future<int> createCameraWithSettings(CameraDescription d, MediaSettings s) async {
    settings = s;
    return ++created;
  }

  @override
  Future<void> initializeCamera(int id, {ImageFormatGroup imageFormatGroup = ImageFormatGroup.unknown}) async {
    if (initError != null) throw initError!;
    format = imageFormatGroup;
  }

  @override
  Stream<CameraInitializedEvent> onCameraInitialized(int id) =>
      Stream.value(CameraInitializedEvent(id, 1920, 1080, ExposureMode.auto, true, FocusMode.auto, true));

  @override
  Stream<CameraErrorEvent> onCameraError(int id) => StreamController<CameraErrorEvent>().stream;

  @override
  Stream<DeviceOrientationChangedEvent> onDeviceOrientationChanged() => const Stream.empty();

  @override
  Future<void> setFlashMode(int id, FlashMode mode) async {}

  @override
  Future<void> lockCaptureOrientation(int id, DeviceOrientation o) async {}

  @override
  bool supportsImageStreaming() => true;

  @override
  Stream<CameraImageData> onStreamedFrameAvailable(int id, {CameraImageStreamOptions? options}) =>
      StreamController<CameraImageData>().stream;

  @override
  Widget buildPreview(int id) => const SizedBox.expand();

  @override
  Future<XFile> takePicture(int id) => picture!.future;

  @override
  Future<void> dispose(int id) async => disposed++;
}

/// A gallery that records the options it was asked with.
class FakePicker extends ImagePickerPlatform {
  ImagePickerOptions? options;
  Completer<XFile?> result = Completer()..complete(null);

  @override
  Future<XFile?> getImageFromSource({required ImageSource source, ImagePickerOptions options = const ImagePickerOptions()}) {
    this.options = options;
    return result.future;
  }
}

void main() {
  late FakeCamera camera;
  late FakePicker picker;
  final en = OcrStrings('en');

  setUp(() {
    camera = FakeCamera();
    picker = FakePicker();
    CameraPlatform.instance = camera;
    ImagePickerPlatform.instance = picker;
  });

  // Not pumpAndSettle: the spinner shown while the camera is closed never settles.
  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 10; i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 2)));
      await tester.pump(const Duration(milliseconds: 50));
    }
  }

  Future<void> open(WidgetTester tester) async {
    await tester.pumpWidget(const MaterialApp(home: OcrCaptureScreen(expect: 'driving_licence')));
    await settle(tester);
  }

  Future<void> lifecycle(WidgetTester tester, AppLifecycleState s) async {
    tester.binding.handleAppLifecycleStateChanged(s);
    await settle(tester);
  }

  group('camera settings', () {
    test('BGRA on iOS (its YUV is video range), YUV 4:2:0 on Android, at 4K', () {
      expect(streamFormatFor(TargetPlatform.iOS), ImageFormatGroup.bgra8888);
      expect(streamFormatFor(TargetPlatform.android), ImageFormatGroup.yuv420);
      expect(cameraPreset, ResolutionPreset.ultraHigh);
    });

    testWidgets('the screen asks the camera for 4K and BGRA on iOS', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      try {
        await open(tester);
        expect(camera.settings!.resolutionPreset, ResolutionPreset.ultraHigh);
        expect(camera.format, ImageFormatGroup.bgra8888);
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }
    });

    testWidgets('and for 4K and YUV on Android', (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      try {
        await open(tester);
        expect(camera.settings!.resolutionPreset, ResolutionPreset.ultraHigh);
        expect(camera.format, ImageFormatGroup.yuv420);
      } finally {
        debugDefaultTargetPlatformOverride = null;
      }
    });

    test('a stream frame is read as luma: BGRA, YUV, and iOS video-range YUV stretched', () {
      CameraImage frame(ImageFormatGroup g, List<int> bytes, int bytesPerRow) => CameraImage.fromPlatformInterface(CameraImageData(
            format: CameraImageFormat(g, raw: 0),
            planes: [CameraImagePlane(bytes: Uint8List.fromList(bytes), bytesPerRow: bytesPerRow)],
            width: 2,
            height: 1,
          ));
      final bgra = lumaSourceOf(frame(ImageFormatGroup.bgra8888, [255, 255, 255, 255, 0, 0, 0, 255], 8), iOS: true);
      expect([bgra.lumaAt(0, 0), bgra.lumaAt(1, 0)], [255, 0]);
      final android = lumaSourceOf(frame(ImageFormatGroup.yuv420, [235, 16], 2), iOS: false);
      expect([android.lumaAt(0, 0), android.lumaAt(1, 0)], [235, 16]);
      final ios = lumaSourceOf(frame(ImageFormatGroup.yuv420, [235, 16], 2), iOS: true);
      expect([ios.lumaAt(0, 0), ios.lumaAt(1, 0)], [255, 0]);
    });
  });

  group('gallery', () {
    testWidgets('asks the picker to re-encode, so a HEIC photo arrives as JPEG', (tester) async {
      await open(tester);
      await tester.tap(find.text(en('gallery')));
      await settle(tester);
      final o = picker.options!;
      expect(o.imageQuality, 95);
      expect((o.maxWidth, o.maxHeight), (4000.0, 4000.0));
      expect(o.requestFullMetadata, isFalse);
    });
  });

  group('the picker\'s copy', () {
    for (final (name, bytes) in [
      ('a picture that opens', _tinyPng),
      ('a picture that does not', [1, 2, 3, 4]),
    ]) {
      testWidgets('is deleted once read: $name', (tester) async {
        final dir = (await tester.runAsync(() => Directory.systemTemp.createTemp('get_ocr_picker')))!;
        try {
          final copy = File('${dir.path}/scaled_licence.jpg');
          await tester.runAsync(() => copy.writeAsBytes(bytes));
          await open(tester);
          picker.result = Completer()..complete(XFile(copy.path));
          await tester.tap(find.text(en('gallery')));
          await settle(tester);
          var gone = false;
          for (var i = 0; i < 50 && !gone; i++) {
            gone = !(await tester.runAsync(() async {
              await Future<void>.delayed(const Duration(milliseconds: 10));
              return copy.exists();
            }))!;
          }
          expect(gone, isTrue);
        } finally {
          await tester.runAsync(() => dir.delete(recursive: true));
        }
      });
    }
  });

  group('camera refused', () {
    test('every plugin code for "not allowed" counts as refused', () {
      for (final code in ['CameraAccessDenied', 'CameraAccessDeniedWithoutPrompt', 'CameraAccessRestricted', 'cameraPermissionDenied']) {
        expect(isCameraDenied(CameraException(code, 'x')), isTrue, reason: code);
      }
      expect(isCameraDenied(CameraException('IOError', 'x')), isFalse);
    });

    testWidgets('restricted on iOS (parental controls, a device manager): the Settings and gallery message', (tester) async {
      camera.initError = PlatformException(code: 'CameraAccessRestricted', message: 'Camera access is restricted.');
      await open(tester);
      expect(find.text(en('camDenied')), findsOneWidget);
      expect(find.textContaining('restricted.'), findsNothing);
    });

    testWidgets('any other failure shows a short code, never the plugin\'s text', (tester) async {
      camera.initError = PlatformException(code: 'IOError', message: 'AVCaptureSession internal error -11800 at 0x1234');
      await open(tester);
      expect(find.text(en('error', {'e': 'IOError'})), findsOneWidget);
      expect(find.textContaining('AVCapture'), findsNothing);
      expect(shortErrorCode(StateError('secret path /data/user/0')), 'unexpected');
    });
  });

  group('the app leaving the front', () {
    testWidgets('closes the camera and builds no preview on it; it comes back with the app', (tester) async {
      await open(tester);
      expect(find.byType(CameraPreview), findsOneWidget);
      await lifecycle(tester, AppLifecycleState.inactive);
      expect(camera.disposed, 1);
      expect(find.byType(CameraPreview), findsNothing);
      expect(tester.takeException(), isNull);
      await lifecycle(tester, AppLifecycleState.hidden);
      await lifecycle(tester, AppLifecycleState.paused);
      await lifecycle(tester, AppLifecycleState.hidden);
      await lifecycle(tester, AppLifecycleState.inactive);
      expect(camera.created, 1);
      await lifecycle(tester, AppLifecycleState.resumed);
      await settle(tester);
      expect(camera.created, 2);
      expect(find.byType(CameraPreview), findsOneWidget);
    });

    testWidgets('a shot in flight when it leaves: no error, no camera until it comes back', (tester) async {
      await open(tester);
      camera.picture = Completer();
      await tester.tap(find.text(en('takeMyself')));
      await tester.pump();
      await tester.tap(find.text(en('shutter')));
      await settle(tester); // the shot is now waiting on the camera
      await lifecycle(tester, AppLifecycleState.inactive);
      expect(camera.disposed, 1);
      camera.picture!.completeError(PlatformException(code: 'Disposed CameraController'));
      await settle(tester);
      expect(tester.takeException(), isNull);
      expect(find.textContaining('Disposed'), findsNothing);
      expect(camera.created, 1); // not restarted in the background
      await lifecycle(tester, AppLifecycleState.resumed);
      await settle(tester);
      expect(camera.created, 2);
      expect(find.byType(CameraPreview), findsOneWidget);
    });

    testWidgets('the iOS gallery sheet: the camera starts once, after the picker answers', (tester) async {
      await open(tester);
      picker.result = Completer();
      await tester.tap(find.text(en('gallery')));
      await tester.pump();
      await lifecycle(tester, AppLifecycleState.inactive);
      await lifecycle(tester, AppLifecycleState.resumed); // the sheet closes before the answer arrives
      await settle(tester);
      expect(camera.created, 1);
      picker.result.complete(null); // cancelled
      await settle(tester);
      expect(camera.created, 2);
      expect(find.byType(CameraPreview), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  });
}

/// A 1 x 1 PNG.
const _tinyPng = [
  0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d, 0x49, 0x48, 0x44, 0x52, //
  0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x08, 0x06, 0x00, 0x00, 0x00, 0x1f, 0x15, 0xc4, //
  0x89, 0x00, 0x00, 0x00, 0x0d, 0x49, 0x44, 0x41, 0x54, 0x78, 0x9c, 0x63, 0xf8, 0xcf, 0xc0, 0xf0, //
  0x1f, 0x00, 0x05, 0x00, 0x01, 0xff, 0x89, 0x99, 0x3d, 0x1d, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45, //
  0x4e, 0x44, 0xae, 0x42, 0x60, 0x82,
];
