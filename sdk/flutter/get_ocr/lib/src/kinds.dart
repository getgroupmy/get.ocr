/// The shape of the frame drawn over the camera for a kind of paper, and the
/// words that ask for it.
library;

/// The outline the user fits the paper into. [aspect] is width / height as
/// the paper stands upright on a phone held upright.
enum FrameShape {
  /// ID-1 card, 85.6 x 54 mm, lying across the screen: a licence, MyKad, the
  /// driver card, today's vehicle ownership certificate.
  card(85.6 / 54),

  /// A4 standing up, 210 x 297 mm: letters, schedules, certificates, the older
  /// registration card.
  a4Portrait(210 / 297),

  /// The round road tax disc (drawn as a circle in a square).
  disc(1),

  /// Another phone's screen showing the MyJPJ app (digital road tax, e-VOC).
  /// A screenshot from the gallery is better still.
  screen(9 / 19.5);

  const FrameShape(this.aspect);
  final double aspect;
}

/// What the capture screen shows for one get.ocr kind.
class KindSpec {
  const KindSpec(this.kind, this.frames, this.prompt);

  /// The kind as get.ocr's `GET /v1/types` names it, e.g. `driving_licence`.
  final String kind;

  /// The frames the user can pick from; the first is shown first. More than
  /// one: the screen offers a switch.
  final List<FrameShape> frames;

  /// The prompt over the camera, by language ('en', 'ms').
  final Map<String, String> prompt;

  String promptIn(String language) => prompt[language] ?? prompt['en']!;
}

const _card = [FrameShape.card];
const _a4 = [FrameShape.a4Portrait];

/// The papers GET.ride collects from its drivers, and a few others. A kind not
/// listed here gets [specFor]'s A4 frame and a general prompt.
const Map<String, KindSpec> kindSpecs = {
  'driving_licence': KindSpec('driving_licence', _card, {
    'en': 'Your driving licence',
    'ms': 'Lesen memandu anda',
  }),
  'vocational_licence': KindSpec('vocational_licence', _card, {
    'en': 'Your vocational licence (PSV)',
    'ms': 'Lesen vokasional anda (PSV)',
  }),
  'driver_card': KindSpec('driver_card', _card, {
    'en': 'Your driver card (Kad Pemandu)',
    'ms': 'Kad Pemandu anda',
  }),
  'mykad': KindSpec('mykad', _card, {
    'en': 'Your MyKad',
    'ms': 'MyKad anda',
  }),
  'vehicle_registration': KindSpec('vehicle_registration', [FrameShape.card, FrameShape.a4Portrait], {
    'en': "Your vehicle's grant (VOC)",
    'ms': 'Geran kenderaan anda (VOC)',
  }),
  'road_tax': KindSpec('road_tax', [FrameShape.disc, FrameShape.screen], {
    'en': 'Your road tax',
    'ms': 'Cukai jalan anda',
  }),
  'motor_insurance': KindSpec('motor_insurance', _a4, {
    'en': 'Your motor insurance cover note or schedule',
    'ms': 'Nota perlindungan atau jadual insurans motor anda',
  }),
  'driver_permit': KindSpec('driver_permit', _a4, {
    'en': 'Your e-hailing vehicle permit (EVP)',
    'ms': 'Permit kenderaan e-hailing anda (EVP)',
  }),
  'vehicle_inspection': KindSpec('vehicle_inspection', _a4, {
    'en': 'Your Puspakom inspection report',
    'ms': 'Laporan pemeriksaan Puspakom anda',
  }),
  'ssm_certificate': KindSpec('ssm_certificate', _a4, {
    'en': 'Your SSM registration',
    'ms': 'Pendaftaran SSM anda',
  }),
  'authorisation_letter': KindSpec('authorisation_letter', _a4, {
    'en': "The vehicle owner's authorisation letter",
    'ms': 'Surat kebenaran pemilik kenderaan',
  }),
  'bank_letter': KindSpec('bank_letter', _a4, {
    'en': "Your bank's letter confirming your account",
    'ms': 'Surat pengesahan akaun daripada bank anda',
  }),
  'bank_statement': KindSpec('bank_statement', _a4, {
    'en': 'Your bank statement (the page with your name and account)',
    'ms': 'Penyata bank anda (muka surat dengan nama dan akaun anda)',
  }),
  'certificate': KindSpec('certificate', _a4, {
    'en': 'Your certificate',
    'ms': 'Sijil anda',
  }),
};

/// The spec for [kind]; an A4 frame and a general prompt for a kind not in
/// [kindSpecs].
KindSpec specFor(String kind) =>
    kindSpecs[kind] ??
    KindSpec(kind, _a4, const {
      'en': 'Your document',
      'ms': 'Dokumen anda',
    });
