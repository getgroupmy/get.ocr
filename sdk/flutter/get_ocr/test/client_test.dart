import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:get_ocr/get_ocr.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

final endpoint = Uri.parse('https://app.example.my/functions/v1/ocr-analyse');

/// A made-up answer shaped like get.ocr's `/v1/analyse`.
Map<String, dynamic> answer({
  bool? matches = true,
  String? type = 'driving_licence',
  String? label = 'Driving licence',
  String? reason,
  Map<String, dynamic>? extract,
}) =>
    {
      'want': ['identify', 'extract'],
      'identify': {
        'type': type, 'label': label, 'layout': null, 'layout_label': null,
        'named_by': type == null ? null : 'form', 'page': type == null ? null : 1, 'reason': reason,
        'expected': ['driving_licence'], 'matches_expected': matches,
        'also': [
          {'page': 2, 'type': 'mykad', 'label': 'MyKad'},
        ],
        'new_key': 'kept',
      },
      'extract': extract ??
          {
            'status': 'done', 'read_as': 'driving_licence', 'read_by': 'positions', 'model_calls': 0,
            'fields': {'licence_number': 'D 1234567', 'holder_name': 'AMINAH BINTI ABU'},
            'checks': [
              {'name': 'validity', 'passed': true, 'detail': 'from before until'},
              {'name': 'other', 'passed': null, 'detail': 'nothing to check by'},
            ],
            'checks_passed': true, 'not_found_in_text': ['class'], 'evidence': {'licence_number': 'high'},
          },
      'engine': 'pp-ocr', 'kind': 'image', 'page_count': 1, 'pages_read': 1, 'pages': [], 'codes': [],
      'duplicate_file_first_seen': null, 'duration_ms': 812, 'einvoice': null,
      'timings': {'picture_ms': 640, 'fields_ms': 150, 'model_ms': 0, 'total_ms': 812},
    };

AnalyseResult parsed(Map<String, dynamic> j) => AnalyseResult.fromJson(jsonDecode(jsonEncode(j)) as Map<String, dynamic>);

const failedBusy = {'status': 'failed', 'error': 'extraction_unavailable', 'message': 'model busy', 'retryable': true};
const failedNoText = {'status': 'failed', 'error': 'no_text', 'message': 'nothing to read', 'retryable': false};

void main() {
  group('request', () {
    test('multipart with file, expect and want; the app\'s headers, no get.ocr key', () async {
      final req = buildAnalyseRequest(endpoint, [1, 2, 3],
          filename: 'grant.jpg', expect: ['vehicle_registration', 'road_tax'], want: ['identify', 'extract'], headers: {'Authorization': 'Bearer user-session'});
      expect(req.method, 'POST');
      expect(req.url, endpoint);
      expect(req.fields, {'expect': 'vehicle_registration,road_tax', 'want': 'identify,extract'});
      expect(req.files.single.field, 'file');
      expect(req.files.single.filename, 'grant.jpg');
      expect(req.headers['Authorization'], 'Bearer user-session');
      expect(req.headers.keys.map((k) => k.toLowerCase()), isNot(contains('x-api-key')));
    });

    test('model sent when given', () {
      final req = buildAnalyseRequest(endpoint, [1], filename: 'a.jpg', expect: ['mykad'], model: 'never');
      expect(req.fields, {'expect': 'mykad', 'model': 'never'});
    });

    test('expect and want left out when not given', () {
      final req = buildAnalyseRequest(endpoint, [1], filename: 'a.jpg');
      expect(req.fields, isEmpty);
    });
  });

  group('client', () {
    test('sends a capture with its kind and parses the answer', () async {
      late String body;
      late Map<String, String> headers;
      final client = GetOcrClient(endpoint, headers: {'Authorization': 'Bearer s'}, client: MockClient((req) async {
        body = latin1.decode(req.bodyBytes);
        headers = req.headers;
        expect(req.url, endpoint);
        return http.Response(jsonEncode(answer()), 200, headers: {'content-type': 'application/json'});
      }));
      final shot = OcrCapture(
        jpeg: Uint8List.fromList([0xff, 0xd8, 0xff, 0xd9]),
        width: 10,
        height: 6,
        source: CaptureSource.camera,
        expect: 'driving_licence',
      );
      final r = await client.analyse(shot);
      expect(body, contains('name="file"; filename="driving_licence.jpg"'));
      expect(body, contains('name="expect"\r\n\r\ndriving_licence\r\n'));
      expect(body, isNot(contains('name="want"')));
      expect(headers['authorization'] ?? headers['Authorization'], 'Bearer s');
      expect(r.identify.label, 'Driving licence');
      expect(verdict(r), OcrVerdict.accept);
    });

    test('bytes need a filename; something else is refused', () async {
      final client = GetOcrClient(endpoint, client: MockClient((req) async {
        expect(latin1.decode(req.bodyBytes), contains('name="want"\r\n\r\nidentify\r\n'));
        expect(latin1.decode(req.bodyBytes), contains('name="model"\r\n\r\nnever\r\n'));
        return http.Response(jsonEncode(answer(extract: null)..remove('extract')), 200);
      }));
      final r = await client.analyseBytes(Uint8List.fromList([1, 2]), filename: 'x.pdf', want: ['identify'], model: 'never');
      expect(r.extract, isNull);
      expect(() => client.analyse([1, 2]), throwsArgumentError);
      expect(() => client.analyse('a path'), throwsArgumentError);
    });

    test('errors carry get.ocr\'s code and say whether to try again', () async {
      Future<GetOcrException> fail(http.Response res) async {
        final c = GetOcrClient(endpoint, client: MockClient((_) async => res));
        try {
          await c.analyseBytes(Uint8List(1), filename: 'a.jpg');
        } on GetOcrException catch (e) {
          return e;
        }
        throw StateError('no error');
      }

      final tooLarge = await fail(http.Response(jsonEncode({'error': 'too_large', 'message': 'over 25 MB'}), 413));
      expect((tooLarge.status, tooLarge.code, tooLarge.message, tooLarge.retryable), (413, 'too_large', 'over 25 MB', false));
      final busy = await fail(http.Response(jsonEncode({'error': 'queue_full', 'message': 'busy'}), 429));
      expect(busy.retryable, isTrue);
      final proxy = await fail(http.Response('<html>Bad gateway</html>', 502));
      expect((proxy.code, proxy.retryable), ('http_502', true));
      expect(proxy.message, contains('Bad gateway'));
      final detail = await fail(http.Response(jsonEncode({'detail': 'not signed in'}), 401));
      expect((detail.code, detail.message, detail.retryable), ('http_401', 'not signed in', false));
      final notJson = await fail(http.Response('ok', 200));
      expect(notJson.code, 'bad_answer');
      final notAnalyse = await fail(http.Response(jsonEncode({'text': 'hello'}), 200));
      expect(notAnalyse.code, 'bad_answer');
    });

    test('no network and no answer in time', () async {
      final offline = GetOcrClient(endpoint, client: MockClient((_) async => throw http.ClientException('no route')));
      await expectLater(
        offline.analyseBytes(Uint8List(1), filename: 'a.jpg'),
        throwsA(isA<GetOcrException>().having((e) => e.code, 'code', 'network').having((e) => e.retryable, 'retryable', true)),
      );
      final never = Completer<http.Response>();
      final slow = GetOcrClient(endpoint, timeout: const Duration(milliseconds: 20), client: MockClient((_) => never.future));
      await expectLater(
        slow.analyseBytes(Uint8List(1), filename: 'a.jpg'),
        throwsA(isA<GetOcrException>().having((e) => e.code, 'code', 'timeout').having((e) => e.status, 'status', 504)),
      );
    });
  });

  group('result', () {
    test('every part of the answer, and unknown keys kept', () {
      final r = parsed(answer());
      expect(r.identify.type, 'driving_licence');
      expect(r.identify.namedBy, 'form');
      expect(r.identify.page, 1);
      expect(r.identify.expected, ['driving_licence']);
      expect(r.identify.matchesExpected, isTrue);
      expect(r.identify.also.single.label, 'MyKad');
      expect(r.identify.raw['new_key'], 'kept');
      expect(r.raw['einvoice'], isNull);
      expect(r.raw.containsKey('einvoice'), isTrue);
      expect((r.pageCount, r.pagesRead, r.durationMs), (1, 1, 812));
      final t = r.timings!;
      expect((t.pictureMs, t.fieldsMs, t.modelMs, t.totalMs), (640, 150, 0, 812));
      expect(parsed(answer()..remove('timings')).timings, isNull);
      final x = r.extract as ExtractDone;
      expect(x.readAs, 'driving_licence');
      expect(x.readBy, 'positions');
      expect(x.fields['holder_name'], 'AMINAH BINTI ABU');
      expect(x.checks.map((c) => c.passed), [true, null]);
      expect(x.checksPassed, isTrue);
      expect(x.notFoundInText, ['class']);
      expect(x.evidence, {'licence_number': 'high'});
      expect(x.modelCalls, 0);
    });

    test('skipped, failed, a status not known yet, and read', () {
      expect((parsed(answer(extract: {'status': 'skipped', 'reason': 'not_expected'})).extract as ExtractSkipped).reason, 'not_expected');
      final f = parsed(answer(extract: failedBusy)).extract as ExtractFailed;
      expect((f.error, f.message, f.retryable), ('extraction_unavailable', 'model busy', true));
      final never = parsed(answer(extract: {'status': 'failed', 'error': 'needs_model', 'message': 'm', 'retryable': false}));
      expect(((never.extract as ExtractFailed).error, verdict(never)), ('needs_model', OcrVerdict.notConfirmed));
      final u = parsed(answer(extract: {'status': 'later', 'x': 1})).extract;
      expect(u, isA<ExtractUnknown>());
      expect(u!.raw['x'], 1);
      final withRead = parsed(answer()..['read'] = {'text': 'LESEN MEMANDU', 'pages': []});
      expect(withRead.read!.text, 'LESEN MEMANDU');
    });
  });

  group('verdict', () {
    test('the five answers', () {
      expect(verdict(parsed(answer())), OcrVerdict.accept);
      expect(
        verdict(parsed(answer(matches: false, type: 'mykad', label: 'MyKad', extract: {'status': 'skipped', 'reason': 'not_expected'}))),
        OcrVerdict.wrongPaper,
      );
      expect(verdict(parsed(answer(matches: null, type: null, label: null, reason: 'not_recognised'))), OcrVerdict.notConfirmed);
      expect(verdict(parsed(answer(matches: null, type: null, label: null, reason: 'no_text', extract: failedNoText))), OcrVerdict.retake);
      expect(verdict(parsed(answer(matches: true, extract: failedNoText))), OcrVerdict.retake);
      expect(verdict(parsed(answer(matches: true, extract: failedBusy))), OcrVerdict.tryLater);
      expect(verdict(parsed(answer(matches: null, extract: failedBusy))), OcrVerdict.tryLater);
    });

    test('the edges', () {
      // Confirmed but the fields could not be had for good: a person looks.
      expect(verdict(parsed(answer(extract: {'status': 'failed', 'error': 'extraction_failed', 'message': '', 'retryable': false}))),
          OcrVerdict.notConfirmed);
      // Several kinds expected and nothing shows which.
      expect(verdict(parsed(answer(matches: null, extract: {'status': 'skipped', 'reason': 'cannot_tell_which'}))), OcrVerdict.notConfirmed);
      // Only the name was asked for.
      expect(verdict(parsed(answer()..remove('extract'))), OcrVerdict.accept);
      expect(verdict(parsed(answer(matches: null)..remove('extract'))), OcrVerdict.notConfirmed);
    });

    test('what to tell the user, in both languages', () {
      final wrong = parsed(answer(matches: false, type: 'mykad', label: 'MyKad'));
      expect(OcrStrings('en').verdictMessage(OcrVerdict.wrongPaper, wrong), contains('MyKad'));
      expect(OcrStrings('ms').verdictMessage(OcrVerdict.wrongPaper, wrong), contains('MyKad'));
      for (final v in OcrVerdict.values) {
        expect(OcrStrings('ms').verdictMessage(v, wrong), isNot(OcrStrings('en').verdictMessage(v, wrong)));
      }
    });
  });

  group('strings', () {
    test('every hint and button in en and ms', () {
      final en = OcrStrings('en'), ms = OcrStrings('ms');
      final used = {
        ...OcrStrings.keys,
        for (final n in QualityNote.values) n.name,
        for (final f in FrameShape.values) 'frame_${f.name}',
        for (final v in OcrVerdict.values) if (v != OcrVerdict.wrongPaper) 'verdict_${v.name}',
      };
      for (final k in used) {
        expect(en.defines(k), isTrue, reason: 'en $k');
        expect(ms.defines(k), isTrue, reason: 'ms $k');
      }
      expect(ms.hint(QualityNote.moving), 'Jangan bergerak');
      expect(en.hint(QualityNote.glare), 'Glare: tilt the paper');
      expect(OcrStrings('fr').language, 'en');
    });
  });
}
