/// Photograph a paper well and have get.ocr read it (iOS and Android).
///
/// ```dart
/// final shot = await GetOcr.capture(context, expect: 'driving_licence', language: 'ms');
/// if (shot == null) return; // cancelled
/// final ocr = GetOcrClient(Uri.parse('https://<project>.supabase.co/functions/v1/ocr-analyse'),
///     headers: {'Authorization': 'Bearer ${session.accessToken}'});
/// final r = await ocr.analyse(shot); // expect defaults to the capture's kind
/// switch (verdict(r)) { ... }
/// ```
///
/// The app never holds a get.ocr key: [GetOcrClient] posts to the app's own
/// server, which adds the key, forwards to get.ocr's `/v1/analyse` and
/// returns the answer unchanged.
library;

import 'package:flutter/material.dart';

import 'src/capture.dart';
import 'src/capture_screen.dart';
import 'src/quality.dart';

export 'src/capture.dart';
export 'src/capture_screen.dart' show OcrCaptureScreen;
export 'src/client.dart';
export 'src/gate.dart';
export 'src/geometry.dart';
export 'src/kinds.dart';
export 'src/process.dart';
export 'src/quality.dart';
export 'src/result.dart';
export 'src/strings.dart';

class GetOcr {
  GetOcr._();

  /// Opens the capture screen for a paper of kind [expect] (as get.ocr's
  /// `GET /v1/types` names it) and returns the photo, or null when the user
  /// cancelled. [language]: 'en' or 'ms'.
  static Future<OcrCapture?> capture(
    BuildContext context, {
    required String expect,
    String language = 'en',
    QualityThresholds thresholds = const QualityThresholds(),
    bool allowGallery = true,
  }) =>
      Navigator.of(context).push<OcrCapture>(
        MaterialPageRoute(
          fullscreenDialog: true,
          builder: (_) => OcrCaptureScreen(expect: expect, language: language, thresholds: thresholds, allowGallery: allowGallery),
        ),
      );
}
