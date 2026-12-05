import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:get_ocr/get_ocr.dart';

/// A made-up page: paper at [paper] with dark "letters" (short bars) at [ink],
/// [w] x [h], rows [stride] bytes apart, the bars shifted [dx] pixels.
LumaPlane page(int w, int h, {int paper = 200, int ink = 40, int stride = 0, int dx = 0}) {
  final s = stride == 0 ? w : stride;
  final b = Uint8List(s * h)..fillRange(0, s * h, 7); // padding bytes stay 7
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      final xx = x - dx;
      final letter = (y % 24) < 14 && (y % 24) > 2 && (xx % 12) < 7 && (xx % 12) > 1 && ((xx ~/ 12 + y ~/ 24) % 5 != 0);
      final stroke = letter && ((xx % 12) == 2 || (xx % 12) == 6 || (y % 24) == 3 || (y % 24) == 8);
      b[y * s + x] = stroke ? ink : paper;
    }
  }
  return LumaPlane(b, w, h, s);
}

/// A box blur of radius [r] over a whole plane (stride = width).
LumaPlane blur(LumaPlane p, int r) {
  final out = Uint8List(p.width * p.height);
  for (var y = 0; y < p.height; y++) {
    for (var x = 0; x < p.width; x++) {
      var s = 0, n = 0;
      for (var j = math.max(0, y - r); j <= math.min(p.height - 1, y + r); j++) {
        for (var i = math.max(0, x - r); i <= math.min(p.width - 1, x + r); i++) {
          s += p.bytes[j * p.rowStride + i];
          n++;
        }
      }
      out[y * p.width + x] = s ~/ n;
    }
  }
  return LumaPlane(out, p.width, p.height, p.width);
}

/// [p] enlarged [k] times, each pixel a k x k block: the same page seen by a
/// camera with k times the pixels.
LumaPlane enlarge(LumaPlane p, int k) {
  final w = p.width * k, h = p.height * k;
  final out = Uint8List(w * h);
  for (var y = 0; y < h; y++) {
    for (var x = 0; x < w; x++) {
      out[y * w + x] = p.bytes[(y ~/ k) * p.rowStride + x ~/ k];
    }
  }
  return LumaPlane(out, w, h, w);
}

LumaPlane flat(int w, int h, int v) => LumaPlane(Uint8List(w * h)..fillRange(0, w * h, v), w, h, w);

void main() {
  const t = QualityThresholds();

  group('sampling', () {
    test('reads only the frame, honours the row stride, and caps the grid', () {
      // Left half 10, right half 240, with 16 padding bytes per row that must never be read.
      const w = 400, h = 300, stride = 416;
      final b = Uint8List(stride * h)..fillRange(0, stride * h, 99);
      for (var y = 0; y < h; y++) {
        for (var x = 0; x < w; x++) {
          b[y * stride + x] = x < w ~/ 2 ? 10 : 240;
        }
      }
      final plane = LumaPlane(b, w, h, stride);
      final right = sampleLuma(plane, const NormRect(0.5, 0, 0.5, 1), maxSide: 64);
      expect(right.values.every((v) => v == 240), isTrue);
      expect(math.max(right.width, right.height), lessThanOrEqualTo(64));
      final left = sampleLuma(plane, const NormRect(0, 0, 0.5, 1));
      expect(left.values.every((v) => v == 10), isTrue);
      expect(sampleLuma(plane, NormRect.full).values, isNot(contains(99)));
    });

    test('BGRA is read as luma', () {
      const w = 8, h = 4, stride = 40;
      final b = Uint8List(stride * h);
      for (var y = 0; y < h; y++) {
        for (var x = 0; x < w; x++) {
          b.setAll(y * stride + x * 4, [0, 0, 255, 255]); // pure red
        }
      }
      final g = sampleBgra(b, w, h, stride, NormRect.full);
      expect(g.values.every((v) => v == 76), isTrue); // 0.30 x 255
    });

    test('refuses a plane with too few bytes', () {
      expect(() => LumaPlane(Uint8List(10), 4, 4, 4), throwsArgumentError);
    });
  });

  group('measures', () {
    test('sharp text passes; the same text blurred is soft', () {
      final sharp = page(480, 320);
      final m = measure(sampleLuma(sharp, NormRect.full));
      expect(m.sharpness, greaterThan(t.minSharpness));
      expect(m.notes(t), isEmpty);
      final soft = measure(sampleLuma(blur(sharp, 6), NormRect.full));
      expect(soft.sharpness, lessThan(t.minSharpness));
      expect(soft.notes(t), [QualityNote.blurry]);
    });

    test("sharpness is read on the frame's own pixels: a card frame of 930 px blurred by 3 is soft", () {
      // A card frame from a 1080p stream (the point-sampled grid read this
      // blur as sharp: the step skipped it and the skipped pixels looked
      // like edges).
      final sharp = page(930, 586);
      expect(measureRegion(sharp, NormRect.full).measure.notes(t), isEmpty);
      expect(measureRegion(blur(sharp, 1), NormRect.full).measure.notes(t), isEmpty);
      for (final r in [3, 4]) {
        final m = measureRegion(blur(sharp, r), NormRect.full).measure;
        expect(m.notes(t), [QualityNote.blurry], reason: 'radius $r: ${m.sharpness}');
      }
    });

    test('an A4 frame of 1060 x 1500 blurred by 3 is soft too, and the measure means the same at any size', () {
      final a4 = page(1060, 1500);
      expect(measureRegion(blur(a4, 3), NormRect.full).measure.notes(t), [QualityNote.blurry]);
      expect(measureRegion(a4, NormRect.full).measure.notes(t), isEmpty);
      // The same blur on a small and a large frame reads about the same.
      final small = sharpnessOf(blur(page(480, 320), 2), NormRect.full);
      final large = sharpnessOf(blur(page(930, 586), 2), NormRect.full);
      expect((small - large).abs() / large, lessThan(0.1));
    });

    test('the same page on a camera with 2 or 3 times the pixels gets the same note', () {
      // A 4K iPhone stream holds 2 to 3 times the pixels per stroke of a
      // 1080p Android one. Enlarged, with the 1-px optical blur any lens
      // adds, the sharp page must still pass and the soft one still fail.
      for (final base in [page(1000, 600), page(700, 420)]) {
        for (final r in [0, 3]) {
          final p1 = r == 0 ? base : blur(base, r);
          final want = measureRegion(p1, NormRect.full).measure.notes(t);
          expect(want, r == 0 ? isEmpty : [QualityNote.blurry]);
          for (final k in [2, 3]) {
            final pk = blur(enlarge(p1, k), 1);
            final m = measureRegion(pk, NormRect.full).measure;
            expect(m.notes(t), want, reason: '${base.width} px, blur $r, ${k}x: ${m.sharpness}');
          }
        }
      }
    });

    test('a big region is averaged down, not skipped: an enlarged page reads as the page itself', () {
      // Enlarged with no blur, a k x k box average gives back the page exactly.
      final p = blur(page(1000, 600), 1);
      final one = sharpnessOf(p, NormRect.full, budget: 1 << 30);
      for (final k in [2, 3]) {
        expect(sharpnessOf(enlarge(p, k), NormRect.full, budget: 1 << 30), closeTo(one, one * 1e-9));
      }
      // A region at or under the scale is read at its own resolution.
      expect(sharpnessScale, 1100);
    });

    test('sharpness reads only the frame and honours the row stride', () {
      // Left half blurred text, right half sharp text, 16 padding bytes a row.
      const w = 600, h = 300, stride = 616;
      final sharp = page(w, h), soft = blur(sharp, 4);
      final b = Uint8List(stride * h)..fillRange(0, stride * h, 255);
      for (var y = 0; y < h; y++) {
        for (var x = 0; x < w; x++) {
          b[y * stride + x] = x < w ~/ 2 ? soft.bytes[y * w + x] : sharp.bytes[y * w + x];
        }
      }
      final plane = LumaPlane(b, w, h, stride);
      expect(sharpnessOf(plane, const NormRect(0, 0, 0.5, 1)), lessThan(t.minSharpness));
      expect(sharpnessOf(plane, const NormRect(0.5, 0, 0.5, 1)), greaterThan(t.minSharpness));
    });

    test('a big frame reads bands of rows, about the same value and the same verdict', () {
      // 1600 x 1200 is averaged 2 x 2 to 800 x 600: the default budget measures 125 of its rows, in 3 bands.
      final sharp = page(1600, 1200);
      for (final r in [1, 3]) {
        final p = blur(sharp, r);
        final all = sharpnessOf(p, NormRect.full, budget: 1 << 30);
        final some = sharpnessOf(p, NormRect.full);
        expect((all - some).abs() / all, lessThan(0.2), reason: 'radius $r: $all vs $some');
        expect(some < t.minSharpness, all < t.minSharpness, reason: 'radius $r');
        expect(some < t.minSharpness, r == 3);
      }
    });

    test('BGRA and video-range luma read as the same brightness', () {
      final p = page(64, 48);
      final bgra = Uint8List(64 * 4 * 48);
      for (var i = 0; i < p.bytes.length; i++) {
        bgra.setAll(i * 4, [p.bytes[i], p.bytes[i], p.bytes[i], 255]);
      }
      final asBgra = measureRegion(BgraPlane(bgra, 64, 48, 64 * 4), NormRect.full).measure;
      final asLuma = measureRegion(p, NormRect.full).measure;
      expect(asBgra.brightness, closeTo(asLuma.brightness, 1));
      expect(asBgra.sharpness, closeTo(asLuma.sharpness, asLuma.sharpness * 0.05));
      // Video range: 16 is black, 235 is white, a white glare patch at 235 is saturated.
      final video = VideoRangeLuma(LumaPlane(Uint8List.fromList([16, 235, 10, 240, 126]), 5, 1, 5));
      expect([for (var x = 0; x < 5; x++) video.lumaAt(x, 0)], [0, 255, 0, 255, 128]);
    });

    test('too dark and too bright', () {
      final dark = measure(sampleLuma(page(200, 200, paper: 45, ink: 5), NormRect.full));
      expect(dark.notes(t).first, QualityNote.tooDark);
      final bright = measure(sampleLuma(page(200, 200, paper: 245, ink: 200), NormRect.full));
      expect(bright.notes(t).first, QualityNote.tooBright);
    });

    test('glare is a patch of saturated pixels, not scattered specks', () {
      final p = page(300, 300);
      final withPatch = Uint8List.fromList(p.bytes);
      for (var y = 100; y < 140; y++) {
        for (var x = 100; x < 160; x++) {
          withPatch[y * 300 + x] = 255;
        }
      }
      final g = measure(sampleLuma(LumaPlane(withPatch, 300, 300, 300), NormRect.full));
      expect(g.glare, greaterThan(t.maxGlareShare));
      expect(g.notes(t), contains(QualityNote.glare));

      final specks = Uint8List.fromList(p.bytes);
      for (var i = 0; i < specks.length; i += 97) {
        specks[i] = 255; // about 1% of pixels, none touching
      }
      final s = measure(sampleLuma(LumaPlane(specks, 300, 300, 300), NormRect.full));
      expect(s.glare, 0);
      expect(s.notes(t), isNot(contains(QualityNote.glare)));
    });

    test('glare counts only the frame', () {
      final b = Uint8List.fromList(page(300, 300).bytes);
      for (var y = 0; y < 40; y++) {
        for (var x = 0; x < 300; x++) {
          b[y * 300 + x] = 255; // a lamp above the paper
        }
      }
      final plane = LumaPlane(b, 300, 300, 300);
      expect(measure(sampleLuma(plane, NormRect.full)).glare, greaterThan(0.1));
      expect(measure(sampleLuma(plane, const NormRect(0.1, 0.2, 0.8, 0.7))).glare, 0);
    });

    test('steadiness: the same frame is still, a shifted one is moving', () {
      final a = sampleLuma(page(320, 240), NormRect.full);
      final same = sampleLuma(page(320, 240), NormRect.full);
      final moved = sampleLuma(page(320, 240, dx: 5), NormRect.full);
      expect(measure(same, previous: a).motion, 0);
      expect(measure(same, previous: a).notes(t), isEmpty);
      final m = measure(moved, previous: a);
      expect(m.motion, greaterThan(t.maxMotion));
      expect(m.notes(t), contains(QualityNote.moving));
      expect(motionBetween(a, sampleLuma(page(320, 240), const NormRect(0, 0, 0.3, 0.3))), isNull);
      expect(measure(a).motion, isNull); // a single picture has no steadiness
    });

    test('notes come most pressing first', () {
      const m = QualityMeasure(sharpness: 1, brightness: 20, glare: 0.5, motion: 50);
      expect(m.notes(t), [QualityNote.tooDark, QualityNote.moving, QualityNote.glare, QualityNote.blurry]);
    });

    test('a flat grey card has no edges and no glare', () {
      final m = measure(sampleLuma(flat(100, 100, 128), NormRect.full));
      expect(m.sharpness, 0);
      expect(m.brightness, 128);
      expect(m.glare, 0);
    });
  });
}
