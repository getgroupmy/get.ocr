/// The photo as it is sent: cropped to the frame, upright, at most 2400 px on
/// its long side, JPEG quality 88, with no EXIF (no place, no phone model).
library;

import 'dart:math' as math;
import 'dart:typed_data';

import 'package:image/image.dart' as img;

import 'geometry.dart';
import 'quality.dart';

class PreparedImage {
  const PreparedImage(this.jpeg, this.width, this.height, {this.measure});
  final Uint8List jpeg;
  final int width, height;

  /// The quality measured on the result, when asked for.
  final QualityMeasure? measure;
}

/// Brightness of every pixel of [image], as a [LumaPlane] (any bit depth).
LumaPlane lumaOf(img.Image image) {
  final w = image.width, h = image.height;
  final out = Uint8List(w * h);
  var i = 0;
  for (final p in image) {
    out[i++] = ((p.rNormalized * 77 + p.gNormalized * 150 + p.bNormalized * 29) * 255 / 256).round().clamp(0, 255);
  }
  return LumaPlane(out, w, h, w);
}

/// Decodes [encoded] (JPEG, PNG, WebP and the other formats package `image`
/// reads; not HEIC), turns it upright from its EXIF orientation, crops it to [frame]
/// grown by [margin] (left out: the whole picture), scales its long side to at
/// most [maxSide] and encodes it as JPEG [quality]. With [measureIt] the
/// quality of the result is measured too (a picture from the gallery).
PreparedImage prepareImage(
  Uint8List encoded, {
  NormRect? frame,
  double margin = 0.06,
  int maxSide = 2400,
  int quality = 88,
  bool measureIt = false,
  QualityThresholds thresholds = const QualityThresholds(),
}) {
  final decoded = img.decodeImage(encoded);
  if (decoded == null) throw const FormatException('not a picture this package can read');
  var out = img.bakeOrientation(decoded);
  if (frame != null) {
    final r = frame.inflate(margin).toPixels(out.width, out.height);
    out = img.copyCrop(out, x: r.x, y: r.y, width: r.width, height: r.height);
  }
  final long = math.max(out.width, out.height);
  if (long > maxSide) {
    out = out.width >= out.height
        ? img.copyResize(out, width: maxSide, interpolation: img.Interpolation.average)
        : img.copyResize(out, height: maxSide, interpolation: img.Interpolation.average);
  }
  out.exif = img.ExifData();
  QualityMeasure? m;
  if (measureIt) {
    // As the live checks do: sharpness on the picture's own pixels, the rest
    // on a grid of at most 256 a side.
    m = measureRegion(lumaOf(out), NormRect.full, t: thresholds).measure;
  }
  return PreparedImage(img.encodeJpg(out, quality: quality), out.width, out.height, measure: m);
}
