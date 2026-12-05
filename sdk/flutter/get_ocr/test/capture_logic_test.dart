import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:get_ocr/get_ocr.dart';
import 'package:image/image.dart' as img;

import 'quality_test.dart' show blur, page;

void main() {
  group('kinds', () {
    test('cards, A4, the road tax choice and the grant switch', () {
      for (final k in ['driving_licence', 'vocational_licence', 'driver_card', 'mykad']) {
        expect(kindSpecs[k]!.frames, [FrameShape.card], reason: k);
      }
      expect(kindSpecs['road_tax']!.frames, [FrameShape.disc, FrameShape.screen]);
      expect(kindSpecs['vehicle_registration']!.frames, [FrameShape.card, FrameShape.a4Portrait]);
      for (final k in ['motor_insurance', 'driver_permit', 'vehicle_inspection', 'ssm_certificate', 'authorisation_letter', 'certificate']) {
        expect(kindSpecs[k]!.frames, [FrameShape.a4Portrait], reason: k);
      }
      expect(specFor('payslip').frames, [FrameShape.a4Portrait]);
      expect(specFor('payslip').promptIn('ms'), 'Dokumen anda');
      expect(FrameShape.card.aspect, closeTo(1.585, 0.001));
    });

    test('every kind has a prompt in en and ms, keyed by its own name', () {
      kindSpecs.forEach((k, s) {
        expect(s.kind, k);
        expect(s.prompt.keys, containsAll(['en', 'ms']), reason: k);
        expect(s.promptIn('ms'), isNot(s.promptIn('en')), reason: k);
      });
    });
  });

  group('frame geometry', () {
    test('a card is as wide as the fill allows and centred', () {
      final r = frameFor(1080, 1920, FrameShape.card.aspect);
      expect(r.width, closeTo(0.86, 1e-9));
      expect(r.left, closeTo(0.07, 1e-9));
      expect(r.height * 1920, closeTo(0.86 * 1080 / FrameShape.card.aspect, 1e-6));
      expect(r.top + r.height / 2, closeTo(0.5, 1e-9));
    });

    test('A4 and the phone screen are held to the height limit', () {
      final a4 = frameFor(1080, 1440, FrameShape.a4Portrait.aspect); // a 4:3 preview
      expect(a4.height, closeTo(0.78, 1e-9));
      expect(a4.width * 1080 / (a4.height * 1440), closeTo(210 / 297, 1e-9));
      final screen = frameFor(1080, 1920, FrameShape.screen.aspect);
      expect(screen.height, closeTo(0.78, 1e-9));
    });

    test('inflate grows by a share of the frame and stays inside', () {
      const r = NormRect(0.1, 0.2, 0.8, 0.5);
      final m = r.inflate(0.05);
      expect(m, const NormRect(0.06, 0.175, 0.88, 0.55));
      expect(const NormRect(0.01, 0.01, 0.98, 0.98).inflate(0.1), NormRect.full);
    });

    test('to pixels, at least one pixel, inside the picture', () {
      expect(const NormRect(0.1, 0.2, 0.5, 0.5).toPixels(1000, 500), const PixelRect(100, 100, 500, 250));
      expect(const NormRect(0.999, 0.999, 0, 0).toPixels(100, 100), const PixelRect(99, 99, 1, 1));
    });

    test('an upright rectangle on a raw frame turned a quarter', () {
      const r = NormRect(0.1, 0.2, 0.3, 0.4); // u 0.1..0.4, v 0.2..0.6
      expect(toRaw(r, 0), r);
      expect(toRaw(r, 1), const NormRect(0.2, 0.6, 0.4, 0.3));
      expect(toRaw(r, 2), const NormRect(0.6, 0.4, 0.3, 0.4));
      expect(toRaw(r, 3), const NormRect(0.4, 0.1, 0.4, 0.3));
      // A centred frame lands on the same place whichever way the sensor turns.
      final c = frameFor(1080, 1920, FrameShape.card.aspect);
      expect(toRaw(c, 1), toRaw(c, 3));
    });

    test('which way a stream frame turns', () {
      expect(streamQuarterTurns(rawWidth: 1920, rawHeight: 1080, previewPortrait: true, sensorOrientation: 90), 1);
      expect(streamQuarterTurns(rawWidth: 1920, rawHeight: 1080, previewPortrait: true, sensorOrientation: 270), 3);
      expect(streamQuarterTurns(rawWidth: 1080, rawHeight: 1920, previewPortrait: true, sensorOrientation: 90), 0);
    });
  });

  group('capture gate', () {
    final t0 = DateTime(2026);
    DateTime at(int ms) => t0.add(Duration(milliseconds: ms));

    test('takes the photo once every check has passed for 0.7 s', () {
      final g = CaptureGate();
      expect(g.feed([QualityNote.moving], at(0)).hint, QualityNote.moving);
      expect(g.feed([], at(100)).capture, isFalse);
      expect(g.feed([], at(500)).capture, isFalse);
      expect(g.feed([QualityNote.glare, QualityNote.blurry], at(600)).hint, QualityNote.glare); // restarts the hold
      expect(g.feed([], at(700)).capture, isFalse);
      expect(g.feed([], at(1300)).capture, isFalse);
      final s = g.feed([], at(1400));
      expect(s.capture, isTrue);
      expect(s.hint, isNull);
      expect(g.feed([], at(1500)).capture, isFalse); // only once
      g.reset();
      expect(g.feed([], at(2000)).capture, isFalse);
      expect(g.feed([], at(2700)).capture, isTrue);
    });

    test('the shutter appears after 6 s, or at once when asked', () {
      final g = CaptureGate();
      expect(g.feed([QualityNote.tooDark], at(0)).manual, isFalse);
      expect(g.feed([QualityNote.tooDark], at(5900)).manual, isFalse);
      expect(g.feed([QualityNote.tooDark], at(6000)).manual, isTrue);
      final h = CaptureGate()..showManual();
      expect(h.feed([QualityNote.blurry], at(0)).manual, isTrue);
    });
  });

  group('preparing the photo', () {
    Uint8List jpegOf(img.Image i, {int? orientation}) {
      if (orientation != null) i.exif.imageIfd.orientation = orientation;
      return img.encodeJpg(i, quality: 95);
    }

    test('crops to the frame with its margin and keeps the size when small', () {
      final i = img.Image(width: 1000, height: 800);
      img.fill(i, color: img.ColorRgb8(255, 255, 255));
      final out = prepareImage(jpegOf(i), frame: const NormRect(0.1, 0.25, 0.8, 0.5), margin: 0.05);
      expect(out.width, 880); // 800 + 2 x 40
      expect(out.height, 440); // 400 + 2 x 20
      final back = img.decodeJpg(out.jpeg)!;
      expect(back.width, 880);
    });

    test('scales the long side to 2400 and leaves no EXIF', () {
      final i = img.Image(width: 4000, height: 3000);
      i.exif.imageIfd['Make'] = 'Made-up phone';
      final out = prepareImage(jpegOf(i));
      expect((out.width, out.height), (2400, 1800));
      final back = img.decodeJpg(out.jpeg)!;
      expect(back.exif.imageIfd.hasOrientation, isFalse);
      expect(back.exif.imageIfd['Make'], isNull);
    });

    test('turns upright from EXIF before cropping', () {
      // Stored landscape, EXIF 6: the phone was upright, so the picture is 300 x 600 as seen.
      final i = img.Image(width: 600, height: 300);
      img.fill(i, color: img.ColorRgb8(0, 0, 0));
      img.fillRect(i, x1: 0, y1: 0, x2: 99, y2: 299, color: img.ColorRgb8(255, 255, 255)); // stored left edge = upright top
      final out = prepareImage(jpegOf(i, orientation: 6));
      expect((out.width, out.height), (300, 600));
      final back = img.decodeJpg(out.jpeg)!;
      expect(back.getPixel(150, 20).r, greaterThan(200)); // white at the top
      expect(back.getPixel(150, 580).r, lessThan(50));
      final top = prepareImage(jpegOf(i, orientation: 6), frame: const NormRect(0, 0, 1, 1 / 6), margin: 0);
      expect((top.width, top.height), (300, 100));
    });

    test('a gallery picture is measured once; a PNG screenshot is read too', () {
      final i = img.Image(width: 400, height: 800);
      img.fill(i, color: img.ColorRgb8(30, 30, 30));
      final out = prepareImage(img.encodePng(i), measureIt: true);
      expect(out.measure, isNotNull);
      expect(out.measure!.motion, isNull);
      expect(out.measure!.notes(), [QualityNote.tooDark, QualityNote.blurry]);
      expect(img.decodeJpg(out.jpeg), isNotNull); // always sent as JPEG
    });

    test('a gallery picture is measured on its own pixels: blurred by 3 is soft, sharp is not', () {
      img.Image pic(int r) {
        final p = page(1200, 800);
        final b = r == 0 ? p : blur(p, r);
        final i = img.Image(width: 1200, height: 800);
        for (final px in i) {
          final v = b.bytes[px.y * 1200 + px.x];
          px.setRgb(v, v, v);
        }
        return i;
      }

      final sharp = prepareImage(img.encodePng(pic(0)), measureIt: true);
      expect(sharp.measure!.notes(), isEmpty, reason: '${sharp.measure}');
      final soft = prepareImage(img.encodePng(pic(3)), measureIt: true);
      expect(soft.measure!.notes(), [QualityNote.blurry], reason: '${soft.measure}');
    });

    test('something that is not a picture', () {
      expect(() => prepareImage(Uint8List.fromList([1, 2, 3, 4])), throwsFormatException);
    });
  });
}
