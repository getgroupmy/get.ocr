import 'dart:typed_data';

import 'kinds.dart';
import 'quality.dart';

enum CaptureSource { camera, gallery }

/// A photo of a paper, ready to send: JPEG, upright, cropped to the frame
/// (a picture from the gallery is not cropped).
class OcrCapture {
  const OcrCapture({
    required this.jpeg,
    required this.width,
    required this.height,
    required this.source,
    required this.expect,
    this.frame,
    this.notes = const [],
    this.measure,
  });

  final Uint8List jpeg;
  final int width, height;
  final CaptureSource source;

  /// The get.ocr kind the paper was asked for; [GetOcrClient.analyse] sends it
  /// as `expect` unless told otherwise.
  final String expect;

  /// The frame the user photographed into; null for a gallery picture.
  final FrameShape? frame;

  /// What the checks found wrong, most pressing first; empty when nothing.
  /// From the camera: the last frame checked before the shot (a photo taken
  /// with the shutter may have notes). From the gallery: the picture itself,
  /// checked once; never a reason by itself to refuse it.
  final List<QualityNote> notes;

  /// The measures behind [notes].
  final QualityMeasure? measure;

  /// The name the file is sent under (only a label for get.ocr).
  String get filename => '$expect.jpg';
}
