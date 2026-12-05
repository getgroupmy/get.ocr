/// Is the paper in the frame worth sending? Measured on the brightness (luma)
/// of the pixels inside the frame only. Pure functions over bytes.
library;

import 'dart:math' as math;
import 'dart:typed_data';

import 'geometry.dart';

/// Brightness (0..255) of every pixel of a picture, [width] x [height].
abstract class LumaSource {
  int get width;
  int get height;

  /// Brightness of the pixel at ([x], [y]).
  int lumaAt(int x, int y);
}

/// One brightness value per pixel, as a camera's Y plane gives it: [rowStride]
/// bytes from one row to the next (it may be more than [width]).
class LumaPlane implements LumaSource {
  LumaPlane(this.bytes, this.width, this.height, this.rowStride) {
    if (width <= 0 || height <= 0 || rowStride < width || bytes.length < rowStride * (height - 1) + width) {
      throw ArgumentError('a luma plane of ${width}x$height (stride $rowStride) needs more than ${bytes.length} bytes');
    }
  }

  final Uint8List bytes;
  @override
  final int width, height;
  final int rowStride;

  @override
  int lumaAt(int x, int y) => bytes[y * rowStride + x];
}

/// A BGRA picture (iOS streams), [rowStride] bytes from one row to the next,
/// its brightness worked out as luma is (0.30 R + 0.59 G + 0.11 B).
class BgraPlane implements LumaSource {
  BgraPlane(this.bytes, this.width, this.height, this.rowStride) {
    if (width <= 0 || height <= 0 || rowStride < width * 4 || bytes.length < rowStride * (height - 1) + width * 4) {
      throw ArgumentError('too few bytes for a ${width}x$height BGRA picture');
    }
  }

  final Uint8List bytes;
  @override
  final int width, height;
  final int rowStride;

  @override
  int lumaAt(int x, int y) {
    final o = y * rowStride + x * 4;
    return (bytes[o] * 29 + bytes[o + 1] * 150 + bytes[o + 2] * 77) >> 8;
  }
}

/// A luma plane in video range (16..235, as iOS gives YUV), stretched to
/// 0..255 so the light and glare checks read it as any other.
class VideoRangeLuma implements LumaSource {
  VideoRangeLuma(this.plane);
  final LumaSource plane;
  @override
  int get width => plane.width;
  @override
  int get height => plane.height;
  @override
  int lumaAt(int x, int y) => (((plane.lumaAt(x, y) - 16) * 255 + 109) ~/ 219).clamp(0, 255);
}

/// A small copy of a region, row after row, [width] x [height]. Brightness,
/// glare and steadiness run on this, so they cost the same on any camera.
/// (Sharpness reads every pixel it averages: see [sharpnessOf].)
class LumaGrid {
  LumaGrid(this.values, this.width, this.height) : assert(values.length == width * height);
  final Uint8List values;
  final int width, height;
  int at(int x, int y) => values[y * width + x];
}

/// The step between sampled pixels so the region's longer side gives at most
/// [maxSide] samples.
int _step(int w, int h, int maxSide) => math.max(1, ((math.max(w, h)) / maxSide).ceil());

/// [region] of [source], every n-th pixel so that its longer side gives at
/// most [maxSide] samples.
LumaGrid sampleRegion(LumaSource source, NormRect region, {int maxSide = 256}) {
  final r = region.toPixels(source.width, source.height);
  final s = _step(r.width, r.height, maxSide);
  final gw = math.max(1, r.width ~/ s), gh = math.max(1, r.height ~/ s);
  final out = Uint8List(gw * gh);
  for (var j = 0; j < gh; j++) {
    final y = r.y + j * s;
    for (var i = 0; i < gw; i++) {
      out[j * gw + i] = source.lumaAt(r.x + i * s, y);
    }
  }
  return LumaGrid(out, gw, gh);
}

/// [region] of a luma plane, sampled to at most [maxSide] a side.
LumaGrid sampleLuma(LumaPlane plane, NormRect region, {int maxSide = 256}) => sampleRegion(plane, region, maxSide: maxSide);

/// [region] of a BGRA picture (iOS streams), sampled to at most [maxSide] a
/// side, as luma.
LumaGrid sampleBgra(Uint8List bytes, int width, int height, int rowStride, NormRect region, {int maxSide = 256}) =>
    sampleRegion(BgraPlane(bytes, width, height, rowStride), region, maxSide: maxSide);

/// The longer side, in pixels, that [sharpnessOf] brings a region down to.
/// A region bigger than this is area-averaged by a whole factor first, so a
/// page holds about as many pixels per stroke on a 4K stream as on a 1080p
/// one, and one threshold means much the same on every phone.
const sharpnessScale = 1100;

/// Variance of the 4-neighbour Laplacian over [region] of [source], measured
/// near a fixed scale: a region whose longer side is over [scale] pixels is
/// first area-averaged in k x k boxes, k = ceil(longer side / [scale]) (every
/// pixel of a box counted, none skipped), so its longer side ends between
/// [scale] / 2 and [scale]; a smaller one is read at its own resolution. Each
/// Laplacian then reads its real neighbours at that scale, so blur of a
/// pixel or two shows and no edges are made up by skipping pixels. To keep
/// the cost bounded, only bands of rows are measured, spread evenly down the
/// region, so that about [budget] measured pixels are used in all (each one
/// reads the k x k source pixels it averages).
double sharpnessOf(LumaSource source, NormRect region, {int budget = 100000, int scale = sharpnessScale}) {
  final r = region.toPixels(source.width, source.height);
  final k = math.max(1, (math.max(r.width, r.height) / scale).ceil());
  final w = r.width ~/ k, h = r.height ~/ k;
  if (w < 3 || h < 3) return 0;
  final cache = <int, Float64List>{};
  // Measured row [j]: the mean of each k x k box along it.
  Float64List row(int j) => cache.putIfAbsent(j, () {
        final out = Float64List(w);
        final y0 = r.y + j * k;
        for (var i = 0; i < w; i++) {
          final x0 = r.x + i * k;
          var s = 0;
          for (var y = y0; y < y0 + k; y++) {
            for (var x = x0; x < x0 + k; x++) {
              s += source.lumaAt(x, y);
            }
          }
          out[i] = s / (k * k);
        }
        return out;
      });
  final innerW = w - 2, innerH = h - 2;
  // Bands of 32 rows or more one after the other, spread evenly down the
  // region. A band spans a line of print or more, so the bands do not all
  // land on the gaps between lines (single rows a fixed step apart can).
  final rows = math.min(innerH, math.max(1, budget ~/ innerW));
  final bands = math.max(1, rows ~/ 32);
  final band = rows ~/ bands;
  final gap = bands > 1 ? (innerH - bands * band) / (bands - 1) : 0.0;
  final top0 = bands > 1 ? 0 : (innerH - band) ~/ 2;
  var sum = 0.0, sq = 0.0;
  var n = 0;
  for (var k = 0; k < bands * band; k++) {
    final b = k ~/ band;
    final y = 1 + top0 + (b * (band + gap)).floor() + k % band;
    cache.removeWhere((j, _) => j < y - 1);
    final up = row(y - 1), mid = row(y), down = row(y + 1);
    for (var x = 1; x < w - 1; x++) {
      final l = 4 * mid[x] - mid[x - 1] - mid[x + 1] - up[x] - down[x];
      sum += l;
      sq += l * l;
      n++;
    }
  }
  final mean = sum / n;
  return sq / n - mean * mean;
}

/// What is wrong with a picture, most pressing first: the screen shows the
/// first one only.
enum QualityNote { tooDark, tooBright, moving, glare, blurry }

/// Where a picture stops being good enough. The defaults are a first guess:
/// the owner tunes them on phones.
class QualityThresholds {
  const QualityThresholds({
    this.minSharpness = 250,
    this.minBrightness = 60,
    this.maxBrightness = 220,
    this.saturated = 250,
    this.minGlareBlob = 0.002,
    this.maxGlareShare = 0.01,
    this.maxMotion = 10,
  });

  /// Variance of the Laplacian with the region scaled to a longer side of
  /// [sharpnessScale] (see [sharpnessOf]); below it the text is soft.
  final double minSharpness;

  /// Mean brightness (0..255) below or above which the paper is too dark or
  /// too bright.
  final double minBrightness, maxBrightness;

  /// A pixel this bright or brighter has no detail left.
  final int saturated;

  /// A patch of saturated pixels counts as glare from this share of the grid
  /// (and at least 6 pixels); single bright specks do not.
  final double minGlareBlob;

  /// Glare when this share of the grid or more is in such patches.
  final double maxGlareShare;

  /// Mean difference (0..255) to the frame before; above it the phone or the
  /// paper is moving.
  final double maxMotion;
}

/// The measures of one picture.
class QualityMeasure {
  const QualityMeasure({required this.sharpness, required this.brightness, required this.glare, this.motion});

  /// Variance of the 4-neighbour Laplacian: high where edges are crisp.
  final double sharpness;

  /// Mean brightness, 0..255.
  final double brightness;

  /// Share (0..1) of the grid in patches of saturated pixels.
  final double glare;

  /// Mean absolute difference to the previous sampled frame; null for a
  /// single picture.
  final double? motion;

  /// What is wrong with it, most pressing first; empty when it is good.
  List<QualityNote> notes([QualityThresholds t = const QualityThresholds()]) => [
        if (brightness < t.minBrightness) QualityNote.tooDark,
        if (brightness > t.maxBrightness) QualityNote.tooBright,
        if (motion != null && motion! > t.maxMotion) QualityNote.moving,
        if (glare >= t.maxGlareShare) QualityNote.glare,
        if (sharpness < t.minSharpness) QualityNote.blurry,
      ];

  @override
  String toString() => 'QualityMeasure(sharpness: ${sharpness.toStringAsFixed(1)}, brightness: ${brightness.toStringAsFixed(1)}, '
      'glare: ${glare.toStringAsFixed(4)}, motion: ${motion?.toStringAsFixed(1)})';
}

/// Variance of the Laplacian (4c - up - down - left - right) over the inside
/// of the grid. On a sampled grid this misses blur narrower than the step
/// and counts the skipped pixels as edges: the checks use [sharpnessOf].
double laplacianVariance(LumaGrid g) {
  if (g.width < 3 || g.height < 3) return 0;
  final v = g.values, w = g.width;
  var sum = 0.0, sq = 0.0;
  var n = 0;
  for (var y = 1; y < g.height - 1; y++) {
    for (var x = 1; x < w - 1; x++) {
      final i = y * w + x;
      final l = 4 * v[i] - v[i - 1] - v[i + 1] - v[i - w] - v[i + w];
      sum += l;
      sq += l * l;
      n++;
    }
  }
  final mean = sum / n;
  return sq / n - mean * mean;
}

double meanBrightness(LumaGrid g) {
  var s = 0;
  for (final b in g.values) {
    s += b;
  }
  return s / g.values.length;
}

/// Share of the grid in 4-connected patches of pixels at [saturated] or
/// above, counting only patches of at least [minBlob] of the grid (and 6
/// pixels): glare from a glossy card or a lamp, not a white speck.
double glareShare(LumaGrid g, {int saturated = 250, double minBlob = 0.002}) {
  final n = g.values.length;
  final minSize = math.max(6, (n * minBlob).ceil());
  final seen = Uint8List(n);
  final stack = <int>[];
  var inBlobs = 0;
  for (var start = 0; start < n; start++) {
    if (seen[start] == 1 || g.values[start] < saturated) continue;
    seen[start] = 1;
    stack.add(start);
    var size = 0;
    while (stack.isNotEmpty) {
      final i = stack.removeLast();
      size++;
      final x = i % g.width, y = i ~/ g.width;
      void visit(int j) {
        if (seen[j] == 0 && g.values[j] >= saturated) {
          seen[j] = 1;
          stack.add(j);
        }
      }

      if (x > 0) visit(i - 1);
      if (x < g.width - 1) visit(i + 1);
      if (y > 0) visit(i - g.width);
      if (y < g.height - 1) visit(i + g.width);
    }
    if (size >= minSize) inBlobs += size;
  }
  return inBlobs / n;
}

/// Mean absolute difference between two grids of the same size; null when
/// they differ in size (the frame changed: nothing to compare).
double? motionBetween(LumaGrid a, LumaGrid b) {
  if (a.width != b.width || a.height != b.height) return null;
  var s = 0;
  for (var i = 0; i < a.values.length; i++) {
    s += (a.values[i] - b.values[i]).abs();
  }
  return s / a.values.length;
}

/// All the measures of [g], and its motion against [previous] when given.
/// [sharpness], when given, is the one measured on the full picture (see
/// [sharpnessOf]); left out, it is the Laplacian of [g] itself, right only
/// when [g] holds every pixel.
QualityMeasure measure(LumaGrid g, {LumaGrid? previous, QualityThresholds t = const QualityThresholds(), double? sharpness}) =>
    QualityMeasure(
      sharpness: sharpness ?? laplacianVariance(g),
      brightness: meanBrightness(g),
      glare: glareShare(g, saturated: t.saturated, minBlob: t.minGlareBlob),
      motion: previous == null ? null : motionBetween(g, previous),
    );

/// One check of a picture: its measures, and the sampled grid to compare the
/// next frame with.
class RegionCheck {
  const RegionCheck(this.measure, this.grid);
  final QualityMeasure measure;
  final LumaGrid grid;
}

/// Every measure of [region] of [source]: sharpness at a fixed scale (see
/// [sharpnessOf]), the rest on a grid of at most [maxSide] a side (compared with
/// [previous] for steadiness).
RegionCheck measureRegion(LumaSource source, NormRect region,
    {LumaGrid? previous, QualityThresholds t = const QualityThresholds(), int maxSide = 256}) {
  final g = sampleRegion(source, region, maxSide: maxSide);
  return RegionCheck(measure(g, previous: previous, t: t, sharpness: sharpnessOf(source, region)), g);
}
