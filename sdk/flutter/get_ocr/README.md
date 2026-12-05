# get_ocr: photograph a paper and have get.ocr read it (Flutter, iOS and Android)

A capture screen that helps the user take a photo get.ocr can read (a frame
shaped like the paper, live checks for sharpness, light, glare and a steady
hand, and the photo taken by itself when all pass), and a client that sends the
photo to **your own server**, which asks get.ocr's `POST /v1/analyse` what the
paper is, whether it is the one asked for, and what it says.

```dart
import 'package:get_ocr/get_ocr.dart';

// 1. The photo (null when the user cancelled).
final shot = await GetOcr.capture(context, expect: 'vehicle_registration', language: 'ms');
if (shot == null) return;

// 2. To YOUR server, with the user's session; it adds the get.ocr key (see below).
final ocr = GetOcrClient(
  Uri.parse('https://<project>.supabase.co/functions/v1/ocr-analyse'),
  headers: {'Authorization': 'Bearer ${supabase.auth.currentSession!.accessToken}'},
);
try {
  final r = await ocr.analyse(shot); // expect defaults to the capture's kind
  switch (verdict(r)) {
    case OcrVerdict.accept:       save((r.extract as ExtractDone).fields);
    case OcrVerdict.wrongPaper:   tell(OcrStrings('ms').verdictMessage(OcrVerdict.wrongPaper, r)); // names the paper it is
    case OcrVerdict.notConfirmed: saveForReview(shot, r);  // have a person look
    case OcrVerdict.retake:       retake();
    case OcrVerdict.tryLater:     keepAndSendLater(shot);
  }
} on GetOcrException catch (e) {
  e.retryable ? keepAndSendLater(shot) : tell(e.message); // e.code: get.ocr's code, e.g. too_large
}
```

## The app never holds a get.ocr key

The package talks only to the endpoint you give it. That endpoint is your
server: it checks the user's session, adds the key, forwards the photo to
get.ocr and returns get.ocr's answer unchanged. get.ocr keeps neither the photo
nor the result (only one line in its record of documents read: the kind found,
never the content). The package makes no other network call, sends no
telemetry, and writes nothing to disk itself. The camera plugin's temporary
photo and the gallery picker's copy (the picker re-encodes the chosen picture
into the app's cache) are deleted as soon as they are read; the photo it returns has no EXIF (no place,
no phone model).

A Supabase Edge Function as the proxy. Copy get.ocr's `sdk/get_ocr.ts` to
`supabase/functions/_shared/get_ocr.ts`, set the secrets `GET_OCR_URL` and
`GET_OCR_KEY`, and deploy with `supabase functions deploy ocr-analyse
--no-verify-jwt` (it checks the token itself):

```ts
// supabase/functions/ocr-analyse/index.ts
import { createClient } from "https://esm.sh/@supabase/supabase-js@2";
import { GetOcr, OcrError } from "../_shared/get_ocr.ts";

const ocr = new GetOcr(Deno.env.get("GET_OCR_URL")!, Deno.env.get("GET_OCR_KEY")!);
const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });

Deno.serve(async (req) => {
  if (req.method !== "POST") return reply({ error: "bad_request", message: "POST a photo" }, 405);

  // Only a signed-in user of the app.
  const authorization = req.headers.get("Authorization");
  if (!authorization) return reply({ error: "not_signed_in", message: "sign in first" }, 401);
  const user = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_ANON_KEY")!, {
    global: { headers: { Authorization: authorization } },
    auth: { persistSession: false, autoRefreshToken: false },
  });
  const { data: who } = await user.auth.getUser();
  if (!who?.user) return reply({ error: "not_signed_in", message: "sign in first" }, 401);

  const form = await req.formData().catch(() => null);
  const file = form?.get("file");
  if (!(file instanceof File)) return reply({ error: "bad_request", message: "no file" }, 400);
  if (file.size > 15 * 1024 * 1024) return reply({ error: "too_large", message: "at most 15 MB" }, 413);
  const list = (v: FormDataEntryValue | null | undefined) => typeof v === "string" && v ? v.split(",") : undefined;

  try {
    const answer = await ocr.analyse(new Uint8Array(await file.arrayBuffer()), {
      filename: file.name,
      expect: list(form!.get("expect")),
      want: list(form!.get("want")) as ("identify" | "read" | "extract")[] | undefined,
      model: form!.get("model") === "never" ? "never" : undefined,
    });
    return reply(answer); // unchanged
  } catch (e) {
    // get.ocr refusing OUR key is this server's fault, not the user's session.
    if (e instanceof OcrError && e.status === 401) return reply({ error: "ocr_key", message: "the server's get.ocr key was refused" }, 502);
    if (e instanceof OcrError) return reply({ error: e.code, message: e.message }, e.status);
    return reply({ error: "network", message: "get.ocr could not be reached" }, 503);
  }
});
```

(Keep the app working when get.ocr is off: a `tryLater` verdict or a
`retryable` error means "keep the photo and send it again later", never a
blocker for the driver.)

## What to do with the answer

`verdict(result)` reads get.ocr's `identify.matches_expected` and the `extract`
part:

| Verdict | When | What to do |
|---|---|---|
| `accept` | `matches_expected` true and the fields were read (`extract` done) | Take `(r.extract as ExtractDone).fields`. `checksPassed` and `notFoundInText` still say how far to trust them |
| `wrongPaper` | `matches_expected` false: the paper says, by its form or heading, that it is another one | Tell the user which paper it is (`r.identify.label`) and ask for the right one |
| `notConfirmed` | `matches_expected` null: the paper does not say what it is, or not enough to settle it | Not the same as wrong. The fields were read as the kind you asked for, on your word: have a person look |
| `retake` | `identify.reason` is `no_text`, or the fields failed with `no_text` | Nothing could be read: ask for a better picture |
| `tryLater` | The fields failed and get.ocr says `retryable` (its model busy or down) | Keep the photo and send it again later |

`ocr.analyse(shot, model: 'never')` keeps get.ocr's language model out of the
call: a form is still read by position (`readBy` "labels"), and a paper only
the model could read comes back as `ExtractFailed` with error `needs_model`
(not retryable: send it again without `model` to let the model read it).
`r.timings` says how long each step took (`pictureMs`, `fieldsMs`, `modelMs`,
`totalMs`).

An answer for which only `identify` was asked (`want: ['identify']`) is
`accept` when the paper is the one expected. Every key of the answer, known to
this version or not, is in `r.raw`.

## The capture screen

`GetOcr.capture(context, expect: kind, language: 'en' | 'ms')` shows the
camera with a frame for the paper (`kindSpecs` in `lib/src/kinds.dart`):

| Frame | Kinds |
|---|---|
| Card (85.6 x 54, across) | `driving_licence`, `vocational_licence`, `driver_card`, `mykad` |
| Card or A4, the user switches | `vehicle_registration` (today's certificate is a card-sized sheet, the older card an A4 page) |
| Disc or phone screen, the user switches | `road_tax` (the disc, or the digital road tax in MyJPJ; a screenshot from the gallery is better) |
| A4 standing | `motor_insurance`, `driver_permit`, `vehicle_inspection`, `ssm_certificate`, `authorisation_letter`, `bank_letter`, `bank_statement`, `certificate`, and any kind not listed |

The camera runs at its 4K preset (`ResolutionPreset.ultraHigh`, up to
3840 x 2160, or the phone's best below that), so a card photo is about 1900 px
across and an A4 page about 2100 x 3000 before the 2400 px cap: enough for the
small print of an insurance schedule or an inspection report. On iOS the stream
comes as BGRA (full-range brightness), on Android as YUV 4:2:0.

One frame in four from the camera is checked, on the part inside the frame
only, and one short hint is shown at a time. When every check has passed for
0.7 s the photo is taken by itself. The shutter appears after 6 s, or at once
with "Take photo myself". "Choose from gallery" takes a screenshot (the MyJPJ
app's e-VOC or digital road tax) or an earlier photo: the same checks run on it
once and their notes come back in `OcrCapture.notes`; they never block it.
The picker is asked to re-encode the picture (quality 95, at most 4000 px a
side), so a HEIC/HEIF photo from an Android phone arrives as JPEG (a PNG
screenshot stays PNG) and can be read.

The photo is then cropped to the frame with a margin of 6 % of the frame each
side, turned upright from its EXIF, scaled to at most 2400 px on its long side
and saved as JPEG quality 88 (a gallery picture is not cropped). The user sees
it with "Use photo" and "Retake".

### What is measured, and why

All on the frame's area of the brightness (luma) plane. Sharpness is
measured on the frame's own pixels (each pixel against its real neighbours,
every pixel of a row, every n-th row on a big frame so about 250 000 pixels are
read): a sampled copy would miss blur of a pixel or two and would count the
skipped pixels as edges. The other checks use a small copy, at most 256
samples a side, so they cost the same on any phone. A gallery picture is
measured the same way, on the picture as it is sent:

| Check | Measure | Hint | Why |
|---|---|---|---|
| Light | Mean brightness below 60 or above 220 (of 255) | "Too dark" / "Too bright" | Dark photos are noisy; a washed-out paper loses its print |
| Steadiness | Mean difference to the frame checked before, above 10 | "Hold still" | A moving phone blurs the photo taken next |
| Glare | 1 % or more of the area in patches of saturated pixels (250+; single specks do not count) | "Glare: tilt the paper" | A laminated card or glossy schedule under a lamp hides the text under the shine |
| Sharpness | Variance of the Laplacian below 250, with the frame area-averaged by a whole factor to a longer side of at most 1100 px, so it means the same on a 1080p and a 4K stream | "Not sharp: hold the phone a little further away" | Out of focus text is what OCR reads worst; too close is the usual cause |

The thresholds are a first guess (`QualityThresholds`, passed to
`GetOcr.capture`): tune them on phones. Every check is a pure function with
tests on made-up data: `sampleLuma`, `sharpnessOf`, `measureRegion`, `measure`, `CaptureGate`, `frameFor`,
`toRaw`, `prepareImage`, `buildAnalyseRequest`, `AnalyseResult.fromJson`,
`verdict`.

## Add it to the app

```yaml
dependencies:
  get_ocr:
    git:
      url: https://github.com/getgroupmy/get.ocr
      path: sdk/flutter/get_ocr
      ref: main   # or a tag, to update on your schedule
```

(If the app's build machine cannot read this repository, copy
`sdk/flutter/get_ocr` into the app's `packages/` folder and use
`path: packages/get_ocr`.) It needs `camera`, `image`, `image_picker` and
`http`, at the versions GET-Ride already has.

**iOS** (`ios/Runner/Info.plist`): `NSCameraUsageDescription` (e.g. "To
photograph your documents") and `NSPhotoLibraryUsageDescription` (e.g. "To
choose a photo or screenshot of your documents").

**Android**: `<uses-permission android:name="android.permission.CAMERA"/>`.
The gallery uses the system photo picker, which needs no permission.

Both are already in GET-Ride.

## Notes

- Languages: `'en'` and `'ms'` for every hint, button and verdict message
  (`OcrStrings`).
- Tests: `flutter test` (quality measures, frame geometry, the capture timing,
  the photo preparation, the request, the answer and the verdict). The camera
  screen itself is tested on phones.
