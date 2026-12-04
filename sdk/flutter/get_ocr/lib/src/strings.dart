import 'kinds.dart';
import 'quality.dart';
import 'result.dart';

/// The package's words, in English and Bahasa Melayu.
class OcrStrings {
  OcrStrings(String lang)
      : language = lang == 'ms' ? 'ms' : 'en',
        _m = lang == 'ms' ? _ms : _en;
  final String language;
  final Map<String, String> _m;

  String call(String key, [Map<String, String> vars = const {}]) {
    var s = _m[key] ?? _en[key] ?? key;
    vars.forEach((k, v) => s = s.replaceAll('{$k}', v));
    return s;
  }

  /// The one short hint for [note].
  String hint(QualityNote note) => call(note.name);

  /// The name of a frame, for the switch between two.
  String frame(FrameShape f) => call('frame_${f.name}');

  /// What to tell the user about a [verdict] on [r].
  String verdictMessage(OcrVerdict v, AnalyseResult r) => switch (v) {
        OcrVerdict.wrongPaper => call('wrongPaper', {'d': r.identify.label ?? call('anotherPaper')}),
        _ => call('verdict_${v.name}'),
      };

  /// Whether this language has its own words for [key].
  bool defines(String key) => _m.containsKey(key);

  /// Every key the package uses.
  static const keys = [
    'tooDark', 'tooBright', 'moving', 'glare', 'blurry', 'fit', 'good',
    'takeMyself', 'shutter', 'gallery', 'usePhoto', 'retake', 'cancel', 'preparing',
    'frame_card', 'frame_a4Portrait', 'frame_disc', 'frame_screen', 'screenTip',
    'camDenied', 'noCamera', 'error', 'unreadable', 'galleryNotes',
    'wrongPaper', 'anotherPaper', 'verdict_accept', 'verdict_notConfirmed', 'verdict_retake', 'verdict_tryLater',
  ];

  static const _en = {
    'tooDark': 'Too dark: find more light',
    'tooBright': 'Too bright: move out of direct light',
    'moving': 'Hold still',
    'glare': 'Glare: tilt the paper',
    'blurry': 'Not sharp: hold the phone a little further away',
    'fit': 'Fit the paper inside the frame',
    'good': 'Good, hold still…',
    'takeMyself': 'Take photo myself',
    'shutter': 'Take photo',
    'gallery': 'Choose from gallery',
    'usePhoto': 'Use photo',
    'retake': 'Retake',
    'cancel': 'Cancel',
    'preparing': 'Preparing the photo…',
    'frame_card': 'Card',
    'frame_a4Portrait': 'A4 paper',
    'frame_disc': 'Disc',
    'frame_screen': 'Phone screen',
    'screenTip': 'Showing it in the MyJPJ app? A screenshot from the gallery is best.',
    'camDenied': 'Camera access is off. Allow the camera for this app in Settings, or choose a photo from the gallery.',
    'noCamera': 'No camera found. Choose a photo from the gallery.',
    'error': 'Something went wrong ({e}). Please try again.',
    'unreadable': 'This picture cannot be opened. Choose a JPEG or PNG photo or screenshot.',
    'galleryNotes': 'This picture may be hard to read: {n}',
    'wrongPaper': 'This looks like another paper: {d}. Please send the one asked for.',
    'anotherPaper': 'not the one asked for',
    'verdict_accept': 'Thank you, your document has been read.',
    'verdict_notConfirmed': 'Received. Our team will check it.',
    'verdict_retake': 'We could not read this. Please take the photo again in good light.',
    'verdict_tryLater': 'We could not read it just now. We will try again shortly.',
  };

  static const _ms = {
    'tooDark': 'Terlalu gelap: cari tempat lebih terang',
    'tooBright': 'Terlalu terang: jauhkan dari cahaya terus',
    'moving': 'Jangan bergerak',
    'glare': 'Silau: condongkan kertas',
    'blurry': 'Kabur: jauhkan telefon sedikit',
    'fit': 'Letakkan kertas di dalam bingkai',
    'good': 'Bagus, jangan bergerak…',
    'takeMyself': 'Ambil gambar sendiri',
    'shutter': 'Ambil gambar',
    'gallery': 'Pilih dari galeri',
    'usePhoto': 'Guna gambar',
    'retake': 'Ambil semula',
    'cancel': 'Batal',
    'preparing': 'Menyediakan gambar…',
    'frame_card': 'Kad',
    'frame_a4Portrait': 'Kertas A4',
    'frame_disc': 'Cakera',
    'frame_screen': 'Skrin telefon',
    'screenTip': 'Dalam aplikasi MyJPJ? Tangkapan skrin dari galeri adalah terbaik.',
    'camDenied': 'Akses kamera dimatikan. Benarkan kamera untuk aplikasi ini dalam Tetapan, atau pilih gambar dari galeri.',
    'noCamera': 'Tiada kamera ditemui. Pilih gambar dari galeri.',
    'error': 'Ralat ({e}). Sila cuba lagi.',
    'unreadable': 'Gambar ini tidak dapat dibuka. Pilih gambar atau tangkapan skrin JPEG atau PNG.',
    'galleryNotes': 'Gambar ini mungkin sukar dibaca: {n}',
    'wrongPaper': 'Ini kelihatan seperti dokumen lain: {d}. Sila hantar dokumen yang diminta.',
    'anotherPaper': 'bukan yang diminta',
    'verdict_accept': 'Terima kasih, dokumen anda telah dibaca.',
    'verdict_notConfirmed': 'Diterima. Pasukan kami akan menyemaknya.',
    'verdict_retake': 'Kami tidak dapat membacanya. Sila ambil gambar semula di tempat yang terang.',
    'verdict_tryLater': 'Kami tidak dapat membacanya sekarang. Kami akan cuba lagi sebentar lagi.',
  };
}
