/// Where the frame stands, and how it maps onto a camera frame and a photo.
/// Pure arithmetic: everything here is tested without a device.
library;

import 'dart:math' as math;

/// A rectangle in fractions of a picture's width and height (0..1), so the
/// same frame applies to the preview, a stream frame and the photo.
class NormRect {
  const NormRect(this.left, this.top, this.width, this.height);

  static const full = NormRect(0, 0, 1, 1);

  final double left, top, width, height;
  double get right => left + width;
  double get bottom => top + height;

  /// Grown by [margin] of its own width and height on every side, kept
  /// inside the picture.
  NormRect inflate(double margin) {
    final l = math.max(0.0, left - width * margin);
    final t = math.max(0.0, top - height * margin);
    final r = math.min(1.0, right + width * margin);
    final b = math.min(1.0, bottom + height * margin);
    return NormRect(l, t, r - l, b - t);
  }

  /// In whole pixels of a [w] x [h] picture, at least one pixel each way.
  /// (A hair of rounding is forgiven, so 0.94 x 1000 is 940, not 941.)
  PixelRect toPixels(int w, int h) {
    const e = 1e-6;
    final x = (left * w + e).floor().clamp(0, w - 1);
    final y = (top * h + e).floor().clamp(0, h - 1);
    final r = (right * w - e).ceil().clamp(x + 1, w);
    final b = (bottom * h - e).ceil().clamp(y + 1, h);
    return PixelRect(x, y, r - x, b - y);
  }

  @override
  bool operator ==(Object other) =>
      other is NormRect &&
      (other.left - left).abs() < 1e-9 &&
      (other.top - top).abs() < 1e-9 &&
      (other.width - width).abs() < 1e-9 &&
      (other.height - height).abs() < 1e-9;

  @override
  int get hashCode => Object.hash((left * 1e6).round(), (top * 1e6).round(), (width * 1e6).round(), (height * 1e6).round());

  @override
  String toString() => 'NormRect(${left.toStringAsFixed(3)}, ${top.toStringAsFixed(3)}, '
      '${width.toStringAsFixed(3)}, ${height.toStringAsFixed(3)})';
}

class PixelRect {
  const PixelRect(this.x, this.y, this.width, this.height);
  final int x, y, width, height;

  @override
  bool operator ==(Object other) =>
      other is PixelRect && other.x == x && other.y == y && other.width == width && other.height == height;

  @override
  int get hashCode => Object.hash(x, y, width, height);

  @override
  String toString() => 'PixelRect($x, $y, $width, $height)';
}

/// The frame for a paper of [aspect] (width / height) over a preview of
/// [viewWidth] x [viewHeight]: centred, as wide as [fill] of the preview
/// allows, and no taller than [maxHeight] of it. Centred on purpose: the same
/// frame then covers the same paper however the camera turns its frames.
NormRect frameFor(double viewWidth, double viewHeight, double aspect, {double fill = 0.86, double maxHeight = 0.78}) {
  var w = viewWidth * fill;
  var h = w / aspect;
  if (h > viewHeight * maxHeight) {
    h = viewHeight * maxHeight;
    w = h * aspect;
  }
  final fw = w / viewWidth, fh = h / viewHeight;
  return NormRect((1 - fw) / 2, (1 - fh) / 2, fw, fh);
}

/// [upright] (a rectangle on the picture as the user sees it) on a raw
/// camera frame that must be turned [quarterTurns] x 90 degrees clockwise to
/// stand upright.
NormRect toRaw(NormRect upright, int quarterTurns) {
  final u0 = upright.left, v0 = upright.top, u1 = upright.right, v1 = upright.bottom;
  switch (quarterTurns % 4) {
    case 1: // raw(x, y) = (v, 1 - u)
      return NormRect(v0, 1 - u1, v1 - v0, u1 - u0);
    case 2:
      return NormRect(1 - u1, 1 - v1, u1 - u0, v1 - v0);
    case 3: // raw(x, y) = (1 - v, u)
      return NormRect(1 - v1, u0, v1 - v0, u1 - u0);
    default:
      return upright;
  }
}

/// How far a raw stream frame of [rawWidth] x [rawHeight] must turn clockwise
/// to stand as the preview does ([previewPortrait]). Phones deliver frames in
/// the sensor's own orientation, mostly landscape: [sensorOrientation] (0, 90,
/// 180, 270) says which way.
int streamQuarterTurns({required int rawWidth, required int rawHeight, required bool previewPortrait, required int sensorOrientation}) {
  final rawPortrait = rawHeight > rawWidth;
  if (rawPortrait == previewPortrait) return 0;
  return sensorOrientation == 270 ? 3 : 1;
}
