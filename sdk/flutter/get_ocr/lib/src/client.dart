/// Sends a photo to the APP'S OWN server, which adds get.ocr's key, forwards
/// it to `/v1/analyse` and returns the answer unchanged. The package never
/// holds a get.ocr key and never calls get.ocr itself.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import 'capture.dart';
import 'result.dart';

/// A call that failed. [code] is get.ocr's error code when the body carries
/// one (`{"error": "too_large", "message": ...}`), else `http_<status>`,
/// `timeout` or `network`.
class GetOcrException implements Exception {
  const GetOcrException(this.status, this.code, this.message);

  final int status;
  final String code;
  final String message;

  /// Worth trying again later: busy, starting, out of time, or no network.
  bool get retryable => status == 429 || status >= 500 || code == 'timeout' || code == 'network';

  @override
  String toString() => 'GetOcrException($status $code: $message)';
}

/// The multipart request for [endpoint]: `file`, `expect` and `want` as
/// comma-separated lists when given, and `model` when given.
http.MultipartRequest buildAnalyseRequest(
  Uri endpoint,
  List<int> bytes, {
  required String filename,
  List<String>? expect,
  List<String>? want,
  String? model,
  Map<String, String> headers = const {},
}) {
  final req = http.MultipartRequest('POST', endpoint)
    ..headers.addAll(headers)
    ..files.add(http.MultipartFile.fromBytes('file', bytes, filename: filename));
  if (expect != null && expect.isNotEmpty) req.fields['expect'] = expect.join(',');
  if (want != null && want.isNotEmpty) req.fields['want'] = want.join(',');
  if (model != null && model.isNotEmpty) req.fields['model'] = model;
  return req;
}

/// The error in a body that is not a 2xx answer: get.ocr's shape
/// (`error`, `message`), a FastAPI `detail`, or the start of the text.
GetOcrException errorFromResponse(int status, String body) {
  Object? data;
  try {
    data = body.isEmpty ? null : jsonDecode(body);
  } on FormatException {
    data = null; // an error page from a proxy
  }
  final d = data is Map ? data : const {};
  final code = d['error'] is String ? d['error'] as String : 'http_$status';
  final message = d['message'] is String
      ? d['message'] as String
      : d['detail'] is String
          ? d['detail'] as String
          : (body.length > 200 ? body.substring(0, 200) : body);
  return GetOcrException(status, code, message);
}

/// Parses the body of a 2xx answer.
AnalyseResult parseAnalyse(String body) {
  final Object? data;
  try {
    data = jsonDecode(body);
  } on FormatException {
    throw const GetOcrException(502, 'bad_answer', 'the server did not answer with JSON');
  }
  if (data is! Map) throw const GetOcrException(502, 'bad_answer', 'the answer is not an object');
  try {
    return AnalyseResult.fromJson(data.cast<String, dynamic>());
  } on FormatException catch (e) {
    throw GetOcrException(502, 'bad_answer', e.message);
  }
}

class GetOcrClient {
  /// [endpoint]: the app's server route that forwards to get.ocr (e.g. a
  /// Supabase Edge Function). [headers]: what that server wants, such as the
  /// user's session token; never a get.ocr key.
  GetOcrClient(
    this.endpoint, {
    this.headers = const {},
    http.Client? client,
    this.timeout = const Duration(seconds: 95),
  })  : _client = client ?? http.Client(),
        _own = client == null;

  final Uri endpoint;
  final Map<String, String> headers;
  final Duration timeout;
  final http.Client _client;
  final bool _own;

  /// Sends [file] (an [OcrCapture], or bytes with [filename]) and returns
  /// get.ocr's answer. [expect] defaults to the capture's kind; [want] to
  /// get.ocr's default (identify and extract). [model]: `'never'` keeps
  /// get.ocr's language model out of this call: a form is still read by
  /// position, and a paper only the model could read comes back as
  /// [ExtractFailed] with error `needs_model`. Left out: `'auto'`.
  Future<AnalyseResult> analyse(Object file,
      {String? filename, List<String>? expect, List<String>? want, String? model}) async {
    final List<int> bytes;
    if (file is OcrCapture) {
      bytes = file.jpeg;
      filename ??= file.filename;
      expect ??= [file.expect];
    } else if (file is List<int>) {
      bytes = file;
    } else {
      throw ArgumentError.value(file, 'file', 'an OcrCapture or the bytes of a picture');
    }
    if (filename == null) throw ArgumentError.notNull('filename');
    final req = buildAnalyseRequest(endpoint, bytes, filename: filename, expect: expect, want: want, model: model, headers: headers);
    final http.Response res;
    try {
      res = await (() async => http.Response.fromStream(await _client.send(req)))().timeout(timeout);
    } on TimeoutException {
      throw const GetOcrException(504, 'timeout', 'no answer in time');
    } on http.ClientException catch (e) {
      throw GetOcrException(503, 'network', e.message);
    }
    final body = utf8.decode(res.bodyBytes, allowMalformed: true);
    if (res.statusCode < 200 || res.statusCode >= 300) throw errorFromResponse(res.statusCode, body);
    return parseAnalyse(body);
  }

  /// Sends bytes of a picture or PDF; a shorthand for [analyse].
  Future<AnalyseResult> analyseBytes(Uint8List bytes,
          {required String filename, List<String>? expect, List<String>? want, String? model}) =>
      analyse(bytes, filename: filename, expect: expect, want: want, model: model);

  /// Closes the HTTP client this made itself (not one passed in).
  void close() {
    if (_own) _client.close();
  }
}
