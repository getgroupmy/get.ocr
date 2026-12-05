/// get.ocr's answer to `POST /v1/analyse`, as the app's server passes it on
/// unchanged. Keys this version does not know are kept in `raw`.
library;

Map<String, dynamic> _map(Object? v) => v is Map ? v.cast<String, dynamic>() : const {};
String? _str(Object? v) => v is String ? v : null;
int? _int(Object? v) => v is num ? v.toInt() : null;
bool? _bool(Object? v) => v is bool ? v : null;
List<String> _strings(Object? v) => v is List ? v.whereType<String>().toList() : const [];

/// What the document was found to be, from its pages alone.
class Identified {
  const Identified({
    this.type,
    this.label,
    this.layout,
    this.layoutLabel,
    this.namedBy,
    this.page,
    this.reason,
    this.expected,
    this.matchesExpected,
    this.also = const [],
    this.raw = const {},
  });

  factory Identified.fromJson(Map<String, dynamic> j) => Identified(
        type: _str(j['type']),
        label: _str(j['label']),
        layout: _str(j['layout']),
        layoutLabel: _str(j['layout_label']),
        namedBy: _str(j['named_by']),
        page: _int(j['page']),
        reason: _str(j['reason']),
        expected: j['expected'] is List ? _strings(j['expected']) : null,
        matchesExpected: _bool(j['matches_expected']),
        also: [
          for (final a in (j['also'] is List ? j['also'] as List : const []))
            if (a is Map) AlsoPage(_int(a['page']) ?? 0, _str(a['type']) ?? '', _str(a['label']) ?? ''),
        ],
        raw: j,
      );

  /// The kind, as `GET /v1/types` lists it; null when the pages do not say.
  final String? type;

  /// The kind as people say it, e.g. "Driving licence".
  final String? label;
  final String? layout, layoutLabel;

  /// "form", "heading" or "words": how the name is known, strongest first.
  final String? namedBy;
  final int? page;

  /// Without a name: "no_text" (ask for a better picture) or "not_recognised".
  final String? reason;
  final List<String>? expected;

  /// true: one of the kinds expected. false: it says it is another paper
  /// ([label]). null: not confirmed, which is not the same as wrong.
  final bool? matchesExpected;
  final List<AlsoPage> also;
  final Map<String, dynamic> raw;
}

class AlsoPage {
  const AlsoPage(this.page, this.type, this.label);
  final int page;
  final String type, label;
}

class OcrCheck {
  const OcrCheck(this.name, this.passed, this.detail);
  final String name;

  /// true: it adds up; false: it does not; null: nothing to check it by.
  final bool? passed;
  final String detail;
}

/// The fields of the document: read, not read, or not to be had this time.
sealed class ExtractPart {
  const ExtractPart(this.raw);
  final Map<String, dynamic> raw;

  static ExtractPart? fromJson(Object? v) {
    if (v is! Map) return null;
    final j = v.cast<String, dynamic>();
    switch (j['status']) {
      case 'done':
        return ExtractDone(
          readAs: _str(j['read_as']) ?? '',
          readBy: _str(j['read_by']),
          fields: _map(j['fields']),
          checks: [
            for (final c in (j['checks'] is List ? j['checks'] as List : const []))
              if (c is Map) OcrCheck(_str(c['name']) ?? '', _bool(c['passed']), _str(c['detail']) ?? ''),
          ],
          checksPassed: _bool(j['checks_passed']),
          evidence: {for (final e in _map(j['evidence']).entries) e.key: '${e.value}'},
          notFoundInText: _strings(j['not_found_in_text']),
          modelCalls: _int(j['model_calls']),
          raw: j,
        );
      case 'skipped':
        return ExtractSkipped(_str(j['reason']) ?? '', raw: j);
      case 'failed':
        return ExtractFailed(_str(j['error']) ?? '', _str(j['message']) ?? '', _bool(j['retryable']) ?? false, raw: j);
      default:
        return ExtractUnknown(j);
    }
  }
}

class ExtractDone extends ExtractPart {
  const ExtractDone({
    required this.readAs,
    this.readBy,
    this.fields = const {},
    this.checks = const [],
    this.checksPassed,
    this.evidence = const {},
    this.notFoundInText = const [],
    this.modelCalls,
    Map<String, dynamic> raw = const {},
  }) : super(raw);

  /// The kind the fields were read as. Only `identify` says what the document is.
  final String readAs;
  final String? readBy;
  final Map<String, dynamic> fields;
  final List<OcrCheck> checks;

  /// true only when every check that could be made passed.
  final bool? checksPassed;
  final Map<String, String> evidence;

  /// Values the model gave that are not printed in the text: treat as made up.
  final List<String> notFoundInText;
  final int? modelCalls;
}

class ExtractSkipped extends ExtractPart {
  const ExtractSkipped(this.reason, {Map<String, dynamic> raw = const {}}) : super(raw);

  /// "not_expected" (it says it is another kind) or "cannot_tell_which".
  final String reason;
}

class ExtractFailed extends ExtractPart {
  const ExtractFailed(this.error, this.message, this.retryable, {Map<String, dynamic> raw = const {}}) : super(raw);

  /// "no_text", "needs_model" (sent with `model: 'never'` and the paper
  /// could not be read by position), or why the model could not answer.
  final String error;
  final String message;

  /// The same request may work later (the model was busy or down).
  final bool retryable;
}

/// A status this version does not know; its keys are in [raw].
class ExtractUnknown extends ExtractPart {
  const ExtractUnknown(super.raw);
}

/// How long each step of the reading took, in whole milliseconds.
class Timings {
  const Timings({this.pictureMs = 0, this.fieldsMs = 0, this.modelMs = 0, this.totalMs = 0});

  static Timings? fromJson(Object? v) {
    if (v is! Map) return null;
    return Timings(
      pictureMs: _int(v['picture_ms']) ?? 0,
      fieldsMs: _int(v['fields_ms']) ?? 0,
      modelMs: _int(v['model_ms']) ?? 0,
      totalMs: _int(v['total_ms']) ?? 0,
    );
  }

  /// Reading the picture: recognising it, its text and the checks on it.
  final int pictureMs;

  /// Reading the fields from that text, the model's part included.
  final int fieldsMs;

  /// Time with get.ocr's language model, the wait for its turn included. 0
  /// when it was not asked (a form read by position: `readBy` "labels").
  final int modelMs;
  final int totalMs;
}

class AnalyseResult {
  const AnalyseResult({
    required this.identify,
    this.extract,
    this.read,
    this.want = const [],
    this.pageCount,
    this.pagesRead,
    this.durationMs,
    this.timings,
    this.raw = const {},
  });

  factory AnalyseResult.fromJson(Map<String, dynamic> j) {
    if (j['identify'] is! Map) throw const FormatException('not an answer of /v1/analyse: it has no "identify"');
    final read = j['read'];
    return AnalyseResult(
      identify: Identified.fromJson(_map(j['identify'])),
      extract: ExtractPart.fromJson(j['extract']),
      read: read is Map ? ReadPart(_str(read['text']) ?? '', read.cast<String, dynamic>()) : null,
      want: _strings(j['want']),
      pageCount: _int(j['page_count']),
      pagesRead: _int(j['pages_read']),
      durationMs: _int(j['duration_ms']),
      timings: Timings.fromJson(j['timings']),
      raw: j,
    );
  }

  final Identified identify;

  /// Present when the fields were asked for (they are by default).
  final ExtractPart? extract;

  /// Present with want "read".
  final ReadPart? read;
  final List<String> want;
  final int? pageCount, pagesRead, durationMs;

  /// How long each step took; null from a get.ocr older than this field.
  final Timings? timings;

  /// The whole answer, every key included.
  final Map<String, dynamic> raw;
}

class ReadPart {
  const ReadPart(this.text, this.raw);
  final String text;

  /// With its `pages` and their lines.
  final Map<String, dynamic> raw;
}

/// What the app does with an answer.
enum OcrVerdict {
  /// It is the paper asked for, and its fields were read.
  accept,

  /// It says it is another paper: tell the user which ([Identified.label])
  /// and ask for the right one.
  wrongPaper,

  /// Not confirmed (not the same as wrong): the fields were read on the app's
  /// word, or not at all. Have a person look.
  notConfirmed,

  /// Nothing could be read: ask for a better picture.
  retake,

  /// get.ocr's model was busy or down: keep the photo and send it again later.
  tryLater,
}

/// The verdict on [r]. An answer without fields because none were asked for
/// (want without "extract") is accepted on the paper's name alone.
OcrVerdict verdict(AnalyseResult r) {
  final id = r.identify, x = r.extract;
  if (id.matchesExpected == false) return OcrVerdict.wrongPaper;
  if (id.reason == 'no_text') return OcrVerdict.retake;
  if (x is ExtractFailed) {
    if (x.retryable) return OcrVerdict.tryLater;
    if (x.error == 'no_text') return OcrVerdict.retake;
  }
  if (id.matchesExpected == true && (x is ExtractDone || x == null)) return OcrVerdict.accept;
  return OcrVerdict.notConfirmed;
}
