/// When to take the photo by itself, and when to offer the shutter. Fed the
/// notes of each sampled frame with its time; holds no timer of its own.
library;

import 'quality.dart';

class GateState {
  const GateState({this.hint, this.capture = false, this.manual = false});

  /// The one thing to tell the user now; null when all is well.
  final QualityNote? hint;

  /// Take the photo now (all checks passed for long enough). Given once.
  final bool capture;

  /// Show the shutter button.
  final bool manual;
}

class CaptureGate {
  CaptureGate({this.hold = const Duration(milliseconds: 700), this.manualAfter = const Duration(seconds: 6)});

  /// How long every check must pass before the photo is taken.
  final Duration hold;

  /// After this long the shutter appears whatever the checks say.
  final Duration manualAfter;

  DateTime? _started, _goodSince;
  bool _fired = false, _manual = false;

  /// Starts again (a new frame shape, or after "Retake").
  void reset() {
    _started = null;
    _goodSince = null;
    _fired = false;
  }

  /// The user asked for the shutter ("Take photo myself"): it stays.
  void showManual() => _manual = true;

  GateState feed(List<QualityNote> notes, DateTime now) {
    _started ??= now;
    if (now.difference(_started!) >= manualAfter) _manual = true;
    var capture = false;
    if (notes.isEmpty) {
      _goodSince ??= now;
      if (!_fired && now.difference(_goodSince!) >= hold) {
        _fired = true;
        capture = true;
      }
    } else {
      _goodSince = null;
    }
    return GateState(hint: notes.isEmpty ? null : notes.first, capture: capture, manual: _manual);
  }
}
