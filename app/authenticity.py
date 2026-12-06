"""Is a document photo, a screenshot or a PDF what it seems? POST /v1/authenticity/check.

Classical image forensics only, all of it on this machine: no model is downloaded and nothing is sent
anywhere. Each check is one small function below; what it takes to flag is set by the named
constants at the top, calibrated on made-up pictures (tests/authenticity_synth.py) so that a clean
page, a phone photo of one and its benign edits (crop, rotation, resizing, brightness and contrast,
one JPEG re-save, phone HDR) stay clear. A false "suspicious" sends an honest driver away, so every
check gives up rather than guess when the evidence is thin.

Nothing of the picture or of its text leaves this module: the answer carries codes, severities,
page numbers and scores, never pixels, words read or file names.
"""
from __future__ import annotations

import hashlib
import io
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Optional

import numpy as np

log = logging.getLogger("ocr.authenticity")

# --- the contract ------------------------------------------------------------------------------
SCHEMA_VERSION = "1"
POLICY_VERSION = "2026-12-06.3"
DOCUMENT_TYPES = ("mykad", "passport", "driving_licence", "vocational_licence", "vehicle_registration", "road_tax",
                  "motor_insurance", "driver_permit", "driver_card", "vehicle_inspection", "ssm_certificate",
                  "bank_letter", "authorisation_letter", "certificate", "vehicle_photo", "other")
SIDES = ("front", "back", "photo-front", "photo-back", "photo-left", "photo-right")
_PAGE_SIDE = re.compile(r"page-[1-9]\d{0,3}")
REASON_CODES = ("ai_generated", "ai_edited", "splice", "text_altered", "copy_move", "screen_capture",
                "recompressed_regions", "metadata_inconsistent", "low_quality", "unsupported_file")
# every check, in the order of the answer; each one's name is also the reason code it gives
CHECKS = ("low_quality", "metadata_inconsistent", "screen_capture", "copy_move", "recompressed_regions", "splice",
          "ai_generated", "ai_edited", "text_altered")
RESERVED = ("ai_generated", "ai_edited", "text_altered")  # present, always "skip": not judged yet
MODEL_VERSIONS = {"low_quality": "laplacian-2", "metadata_inconsistent": "exif-2", "screen_capture": "moire-1",
                  "copy_move": "orb-noise-1", "recompressed_regions": "bag-3", "splice": "noise-1",
                  "ai_generated": "reserved-0", "ai_edited": "reserved-0", "text_altered": "reserved-0"}
SEVERITY = {"copy_move": "high", "recompressed_regions": "high", "splice": "high", "low_quality": "medium",
            "unsupported_file": "medium", "metadata_inconsistent": "low"}  # screen_capture: by what it found

# --- policy -------------------------------------------------------------------------------------
# What a photo of a screen (moire) makes of the answer. The owner's decision: a screenshot or a photo of
# a screen never changes the status on its own, so "clear" (its reason is informational, severity
# "low"). "inconclusive" would send it to review (severity "medium"), "suspicious" to resubmit ("high").
PHOTO_OF_SCREEN_STATUS = "clear"
_SCREEN_PHOTO_SEVERITY = {"clear": "low", "inconclusive": "medium", "suspicious": "high"}
MIN_UPLOAD_MB = 15  # this call takes files at least this large, whatever the service's own limit
DEADLINE_SECONDS = 40.0  # past this the answer is "inconclusive" + "retry" (a temporary problem)
# Pictures are checked at up to this many pixels (a 24 MP photo whole). A larger JPEG is decoded at a half,
# a quarter or an eighth of its size; any other picture larger than this is unsupported_file.
MAX_PIXELS = 25_000_000

# --- low_quality --------------------------------------------------------------------------------
MIN_SIDE_DOCUMENT = 400  # shortest side of a picture of a document, in pixels (real papers read down to about this)
MIN_SIDE_PHOTO = 320  # of a vehicle photo
BLUR_SIDE = 1000  # sharpness is measured on a copy this long, so that it does not depend on the camera
BLUR_MIN_SHARPNESS = 20.0  # variance of the Laplacian at BLUR_SIDE below which a picture is too blurred (no real
# paper the readers could read scored under this; at 60, one in twenty that was read in full was refused)

# --- metadata_inconsistent (informational) -------------------------------------------------------
THUMB_MIN_CORRELATION = 0.6  # the EXIF thumbnail against the picture, both at the thumbnail's size
THUMB_MAX_CELL_DIFFERENCE = 0.4  # mean difference (in standard deviations) in any of 4x4 cells: an edit since
THUMB_MAX_SIDE = 640  # pixels: a larger "thumbnail" is not compared (EXIF thumbnails are about 160 wide)

# --- screen_capture -----------------------------------------------------------------------------
# a screenshot: no camera EXIF, a phone screen's width and shape, and a flat status bar at the top
PHONE_SCREEN_WIDTHS = frozenset({640, 720, 750, 768, 800, 828, 1080, 1125, 1170, 1179, 1206, 1242, 1260, 1284, 1290,
                                 1320, 1344, 1440, 1600})
SCREEN_ASPECT = (1.6, 2.4)  # long side / short side of a phone screen
STATUS_BAR_SHARE = 0.025  # the top band looked at, as a share of the height
STATUS_BAR_FLAT = 0.80  # share of its pixels within STATUS_BAR_LEVELS of its usual colour
STATUS_BAR_LEVELS = 3
# the MyJPJ app's own words, any one of which on a screenshot makes it the app's (never the card's own print)
MYJPJ_WORDS = re.compile(r"my\s*jpj|fullscreen\s*view|show\s*qr|last\s*generated\s*on|vehicle\s*information|"
                         r"valid\s*period|please\s*visit\s*the\s*jpj|motor\s*vehicle\s*licen[cs]e|"
                         r"competent\s*driving\s*licen[cs]e", re.I)
# a photo of a screen: colour moire, a sharp periodic peak in the colour (not the brightness) of the picture
MOIRE_TILE = 256
MOIRE_GRID = 4  # tiles across and down, spread over the middle of the picture
MOIRE_MIN_RADIUS = 6  # frequencies below this (in bins of a tile) are shading, not a pattern
MOIRE_MIN_PROMINENCE = 1000.0  # the peak's power over the median power of the colour spectrum 3 to 8 bins around it
MOIRE_MIN_CHROMA_RATIO = 1.3  # colour amplitude over brightness amplitude at the peak: print varies in brightness
MOIRE_MIN_AMPLITUDE = 1.5  # levels (0-255) of the colour wave at the peak
MOIRE_MIN_TILES = 3
MOIRE_MIN_SHARE = 0.4  # of the tiles looked at

# --- copy_move ----------------------------------------------------------------------------------
CM_SIDE = 1600  # keypoints are found on a copy this long
CM_FEATURES = 5000
CM_GRID = 8  # keypoints are kept evenly over a grid of this many cells across and down
CM_MAX_HAMMING = 40  # descriptor distance of a match, of 256 bits
CM_RATIO = 0.7  # best match over the next best: a pattern printed many times matches many places alike
CM_MIN_OFFSET = 0.03  # copy and source at least this share of the longer side apart
CM_RANSAC_PX = 3.0
CM_MIN_INLIERS = 12  # matches that agree on one move
CM_MIN_SPAN = 24  # pixels (on the CM_SIDE copy): the matched region is at least this wide and tall
CM_MAX_MODELS = 6
# A printed word or logo shown twice is alike in shape but its camera noise is not; a region copied in
# an editor carries its noise with it. The match is confirmed on the noise of the flat paper inside it.
CM_FLAT_GRADIENT = 10.0  # levels: steeper is an edge, and the 8 pixels around an edge are left out (JPEG ringing)
CM_FLAT_SLOPE = 2.0  # levels a pixel on a copy blurred by 3 pixels: steeper is the shoulder of an edge
CM_BAND = (0.8, 2.5)  # pixels: the blurs whose difference is the grain compared
CM_NOISE_MIN_STD = 0.6  # levels of grain needed on both sides: a picture with none proves nothing
CM_GROW = 48  # pixels: the matched keypoints' box is grown by this much, as the copy reaches past its keypoints
CM_REACH = 8  # pixels around the estimated move searched for the exact one
CM_MIN_CORE_CORRELATION = 0.15  # grain correlation at the best whole-pixel move needed to look further
CM_MIN_CORE_PIXELS = 40  # ... and pixels of agreeing noise in the middle of the matched region
CM_MIN_FLAT = 200  # flat pixels on both sides, at the least, for the noise to be compared at all
CM_LOCAL = 15  # pixels: the square over which the noise of copy and source must agree
CM_LOCAL_CORRELATION = 0.6
CM_MIN_PIXELS = 800  # flat pixels where it agrees, for a flag (score 0.5 at this number)

# --- recompressed_regions (JPEG) ----------------------------------------------------------------
# The 8x8 block grid of an earlier JPEG compression: a patch from another JPEG pasted in brings its
# own grid, at its own offset, where the rest of the picture has none. Runs of 8 pixels that lie
# inside one block of an earlier compression are poor in high frequencies.
BAG_TILE = 32  # windows of 2x2 tiles (64 pixels)
BAG_MIN_ACTIVITY = 0.5  # mean log energy of a window's runs: below it the window is too flat to tell
BAG_MIN_DROP = 0.2  # how much poorer the runs at the window's foreign offset are than at the others (log energy)
BAG_MIN_CONTRAST = 3.0  # ... over the spread of the others
BAG_MIN_CLUSTER = 10  # windows, side by side, with the same foreign grid
BAG_MIN_SIDE = 3  # windows: the region is at least this wide and tall
BAG_NEXT_TO_OWN = 2.0  # a grid one pixel off the file's own must stand out this many times more (its runs are
#                        poorer anyway where the file's own compression is strong)
BAG_USUAL_UNEVEN = 0.12  # the usual window's runs this uneven over the offsets 2 to 6: the whole picture has been
#                          compressed on another grid before (a crop and a re-save), and no region is judged
BAG_MAX_REGION_SHARE = 0.25  # a foreign grid over more of the picture than this is the whole picture's history
BAG_MIN_SHARE = 0.6  # of all the windows with that foreign grid: the region holds most of them, or it is the
#                     history of the whole picture (a crop and a re-save) showing where the picture has detail

# --- splice -------------------------------------------------------------------------------------
SPLICE_TILE = 32
SPLICE_NOISE_RATIO = 2.0  # noise inside a flagged region against the ring around it, either way
SPLICE_MIN_TILES = 4
SPLICE_MIN_NOISE = 0.3  # levels: one side at least this noisy
SPLICE_EDGE = 20.0  # levels a pixel: steeper is an edge, left out of the noise level with the 2 pixels around it


class Unsupported(Exception):
    """Not an image or PDF this service can open."""


class Temporary(Exception):
    """Out of time or memory: the same request may work later."""


def clean_document_type(value) -> Optional[str]:  # noqa: ANN001
    from .errors import ApiError
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value not in DOCUMENT_TYPES:
        raise ApiError(422, "bad_request", "document_type must be one of " + ", ".join(DOCUMENT_TYPES))
    return value


def clean_side(value) -> Optional[str]:  # noqa: ANN001
    from .errors import ApiError
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not (value in SIDES or _PAGE_SIDE.fullmatch(value)):
        raise ApiError(422, "bad_request", "side must be one of " + ", ".join(SIDES[:2]) + ", page-N, "
                       + ", ".join(SIDES[2:]))
    return value


# --- what is looked at --------------------------------------------------------------------------
@dataclass
class Meta:
    """What the file says about how it was made. Never shown: only what the checks make of it."""
    camera: bool = False  # EXIF names a camera or an exposure
    software: list = field(default_factory=list)  # EXIF Software, PNG Software, XMP CreatorTool / softwareAgent
    taken: Optional[datetime] = None  # EXIF DateTimeOriginal
    changed: Optional[datetime] = None  # EXIF DateTime
    thumbnail: Optional[bytes] = None  # the EXIF thumbnail, as stored
    pdf_edited_with: Optional[str] = None
    pdf_created: Optional[str] = None
    pdf_modified: Optional[str] = None


@dataclass
class Picture:
    number: int
    rgb: Optional[np.ndarray]  # None for a page with a real text layer (born digital)
    jpeg: bool = False  # the pixels are the file's own JPEG blocks, uncropped and unscaled
    screenshot_possible: bool = True  # False for a rendered PDF page
    _gray: Optional[np.ndarray] = None

    @property
    def gray(self) -> np.ndarray:
        if self._gray is None:
            import cv2
            self._gray = cv2.cvtColor(self.rgb, cv2.COLOR_RGB2GRAY)
        return self._gray


@dataclass
class Finding:
    result: str = "pass"  # pass | flag | skip
    score: float = 0.0
    severity: Optional[str] = None
    kind: Optional[str] = None  # screen_capture: screenshot | myjpj_screenshot | photo_of_screen
    region: Optional[tuple] = None  # (x0, y0, x1, y1) in pixels, for splice; never in the answer


def _skip() -> Finding:
    return Finding("skip", 0.0)


def _exif_date(value) -> Optional[datetime]:  # noqa: ANN001
    try:
        return datetime.strptime(str(value).strip()[:19], "%Y:%m:%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


def _image_meta(im) -> Meta:  # noqa: ANN001
    from PIL import ExifTags
    meta = Meta()
    try:
        exif = im.getexif()
        sub = exif.get_ifd(ExifTags.IFD.Exif)
        meta.camera = any(exif.get(t) for t in (271, 272)) or any(sub.get(t) for t in (33434, 33437, 34855))
        if exif.get(305):
            meta.software.append(str(exif.get(305)))
        meta.changed, meta.taken = _exif_date(exif.get(306)), _exif_date(sub.get(36867))
        first = exif.get_ifd(ExifTags.IFD.IFD1)
        raw = im.info.get("exif") or b""
        tiff = raw[6:] if raw[:6] == b"Exif\x00\x00" else raw
        at, length = first.get(513), first.get(514)
        if isinstance(at, int) and isinstance(length, int) and 0 < length <= 200_000 and at + length <= len(tiff):
            meta.thumbnail = bytes(tiff[at:at + length])
    except Exception:  # noqa: BLE001 - damaged metadata proves nothing
        pass
    if isinstance(im.info.get("Software"), str):
        meta.software.append(im.info["Software"])
    xmp = im.info.get("xmp") or im.info.get("XML:com.adobe.xmp") or b""
    if isinstance(xmp, bytes):
        xmp = xmp.decode("utf-8", "replace")
    if isinstance(xmp, str):
        meta.software += re.findall(r"(?:CreatorTool|softwareAgent)(?:>|=\")([^<\"]{1,200})", xmp)[:20]
    return meta


def _open(data: bytes, max_pages: int, deadline: float):  # noqa: ANN202
    """(Meta, a generator of Pictures, page count). Raises Unsupported."""
    from PIL import Image
    from . import documents  # registers the HEIC opener
    from .errors import ApiError
    if data[:1024].lstrip().startswith(b"%PDF"):
        try:
            doc = documents.Document(data)
        except ApiError as exc:
            raise Unsupported() from exc
        info = doc.info()
        meta = Meta(pdf_edited_with=info.get("edited_with"), pdf_created=info.get("created"),
                    pdf_modified=info.get("modified"))

        def pages():  # noqa: ANN202
            try:
                for n in range(1, min(doc.page_count, max_pages) + 1):
                    if time.monotonic() > deadline:
                        raise Temporary()
                    p = doc.page(n)
                    rgb = None if p.image is None else np.ascontiguousarray(p.image[:, :, ::-1])
                    yield Picture(n, rgb, jpeg=False, screenshot_possible=False)
            finally:
                doc.close()
        return meta, pages(), doc.page_count
    try:
        im = Image.open(io.BytesIO(data))  # over twice Image.MAX_IMAGE_PIXELS Pillow refuses it here
        if im.format not in documents.IMAGE_FORMATS:
            raise Unsupported()
        meta = _image_meta(im)
        jpeg = im.format in ("JPEG", "MPO") and bool(getattr(im, "quantization", None))
        pixels = im.size[0] * im.size[1]
        if pixels > MAX_PIXELS:
            if not jpeg or pixels > Image.MAX_IMAGE_PIXELS * 2:
                raise Unsupported()  # documents.py's limit (Pillow itself only warns up to twice it)
            # a JPEG is decoded straight at a half, a quarter or an eighth of its size: quick, and small in
            # memory; its pixels are then no longer its own 8x8 blocks (recompressed_regions is skipped)
            factor = 2
            while pixels > MAX_PIXELS * factor * factor and factor < 8:
                factor *= 2
            im.draft("RGB", (-(-im.size[0] // factor), -(-im.size[1] // factor)))
            jpeg = False
        if im.size[0] * im.size[1] > MAX_PIXELS:  # the draft could not shrink it enough
            raise Unsupported()
        im.load()
        rgb = np.asarray(im.convert("RGB"))
    except Unsupported:
        raise
    except MemoryError as exc:
        raise Temporary() from exc
    except Exception as exc:  # noqa: BLE001 - not decodable, too many pixels, a truncated file
        raise Unsupported() from exc
    if rgb.ndim != 3 or min(rgb.shape[:2]) < 8:
        raise Unsupported()
    return meta, iter([Picture(1, rgb, jpeg=jpeg)]), 1


# --- the checks ---------------------------------------------------------------------------------
def _resized(gray: np.ndarray, side: int) -> tuple[np.ndarray, float]:
    import cv2
    h, w = gray.shape
    scale = side / max(h, w)
    if scale >= 1:
        return gray, 1.0
    return cv2.resize(gray, (max(int(w * scale), 1), max(int(h * scale), 1)), interpolation=cv2.INTER_AREA), scale


def sharpness(gray: np.ndarray) -> float:
    """Variance of the Laplacian on a copy BLUR_SIDE long: higher is sharper."""
    import cv2
    small, _ = _resized(gray, BLUR_SIDE)
    return float(cv2.Laplacian(small, cv2.CV_32F).var())


def check_low_quality(pic: Picture, document_type: Optional[str]) -> Finding:
    """Too small to read, or too blurred. Score 0.5 at the threshold, higher is worse."""
    if pic.rgb is None:
        return _skip()
    h, w = pic.gray.shape
    least = MIN_SIDE_PHOTO if document_type == "vehicle_photo" else MIN_SIDE_DOCUMENT
    if min(h, w) < least:
        return Finding("flag", 1.0, SEVERITY["low_quality"])
    sharp = sharpness(pic.gray)
    score = min(1.0, 0.5 * BLUR_MIN_SHARPNESS / max(sharp, 1e-6))
    return Finding("flag" if sharp < BLUR_MIN_SHARPNESS else "pass", round(score, 3),
                   SEVERITY["low_quality"] if sharp < BLUR_MIN_SHARPNESS else None)


def _thumbnail_differs(thumb: bytes, gray: np.ndarray) -> Optional[bool]:
    """Does the EXIF thumbnail show another picture than the file? None: cannot tell."""
    import cv2
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(thumb))
        tw, th = im.size  # before decoding it: a few kilobytes of PNG can declare a huge picture
        if max(tw, th) > THUMB_MAX_SIDE or min(tw, th) < 32:
            return None  # no camera writes such a thumbnail: nothing to compare
        t = np.asarray(im.convert("L"), dtype=np.float32)
    except Exception:  # noqa: BLE001
        return None
    th, tw = t.shape
    h, w = gray.shape
    if abs((tw / th) / (w / h) - 1) > 0.03:  # letterboxed or another shape: no comparison
        return None
    # both at the size of the smaller, never the picture enlarged
    scale = min(1.0, min(h / th, w / tw))
    size = (max(int(tw * scale), 1), max(int(th * scale), 1))
    if min(size) < 32:
        return None
    t = cv2.resize(t, size, interpolation=cv2.INTER_AREA) if scale < 1 else t
    th, tw = t.shape
    main = cv2.resize(gray, (tw, th), interpolation=cv2.INTER_AREA).astype(np.float32)
    a, b = (t - t.mean()) / (t.std() + 1e-6), (main - main.mean()) / (main.std() + 1e-6)
    if float((a * b).mean()) < THUMB_MIN_CORRELATION:
        return True
    cells = np.abs(a - b)[: th // 4 * 4, : tw // 4 * 4].reshape(4, th // 4, 4, tw // 4).mean(axis=(1, 3))
    return bool(cells.max() > THUMB_MAX_CELL_DIFFERENCE)


def check_metadata(meta: Meta, first: Optional[Picture]) -> Finding:
    """What the file says about how it was made. Informational (low) only: phone camera apps and
    screenshots write their own names here, and their absence proves nothing."""
    from .documents import _EDITORS
    hits = 0
    if any(_EDITORS.search(s) for s in meta.software):
        hits += 1
    if meta.pdf_edited_with:
        hits += 1
    soon = datetime.now() + timedelta(days=2)
    if meta.taken and meta.changed and meta.taken > meta.changed + timedelta(days=1):
        hits += 1  # taken after it was last changed
    if any(d and d > soon for d in (meta.taken, meta.changed)):
        hits += 1
    pdf_dates = [re.sub(r"\D", "", d or "")[:14] for d in (meta.pdf_created, meta.pdf_modified)]
    if all(len(d) == 14 for d in pdf_dates) and pdf_dates[1] < pdf_dates[0]:
        hits += 1  # modified before it was made
    if meta.thumbnail and first is not None and first.rgb is not None and _thumbnail_differs(meta.thumbnail, first.gray):
        hits += 1
    if hits:
        return Finding("flag", round(min(1.0, 0.5 + 0.25 * (hits - 1)), 3), SEVERITY["metadata_inconsistent"])
    return Finding("pass", 0.0)


def looks_like_screenshot(rgb: np.ndarray, meta: Meta) -> bool:
    """A phone's own screenshot: no camera EXIF, a phone screen's width and shape, a flat status bar."""
    if meta.camera:
        return False
    h, w = rgb.shape[:2]
    short, long_ = min(h, w), max(h, w)
    if short not in PHONE_SCREEN_WIDTHS or not SCREEN_ASPECT[0] <= long_ / short <= SCREEN_ASPECT[1]:
        return False
    band = rgb[: max(8, int(h * STATUS_BAR_SHARE))].astype(np.int16)
    usual = np.median(band.reshape(-1, 3), axis=0)
    near = np.abs(band - usual).max(axis=2) <= STATUS_BAR_LEVELS
    return float(near.mean()) >= STATUS_BAR_FLAT


def is_myjpj(rgb: np.ndarray, read_text: Optional[Callable]) -> bool:
    """Is this screenshot the MyJPJ app? Read once by OCR; False when it cannot be read."""
    if read_text is None:
        return False
    try:
        text = " ".join(read_text(np.ascontiguousarray(rgb[:, :, ::-1])))
    except Exception:  # noqa: BLE001 - the reader missing or failing: not known to be the app
        log.warning("the MyJPJ screenshot test could not read the picture")
        return False
    return bool(MYJPJ_WORDS.search(text))


def moire(rgb: np.ndarray) -> tuple[int, int]:
    """(tiles with the same colour moire, tiles looked at). The colour of a screen's red, green and blue
    sub-pixels, sampled by a camera, beats into waves of colour at a sharp frequency; printed
    patterns (guilloche, hatching) vary in brightness at least as much as in colour."""
    import cv2
    h, w = rgb.shape[:2]
    t = MOIRE_TILE
    if h < t or w < t:
        return 0, 0
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
    win = np.outer(np.hanning(t), np.hanning(t)).astype(np.float32)
    fy = np.fft.fftfreq(t) * t
    fx = np.fft.rfftfreq(t) * t
    FY, FX = np.meshgrid(fy, fx, indexing="ij")
    radius = np.hypot(FY, FX)
    grid = lambda f: np.minimum(np.abs(f) % 16, 16 - np.abs(f) % 16) <= 1  # noqa: E731 - JPEG block harmonics
    usable = ((radius >= MOIRE_MIN_RADIUS) & (radius <= 0.95 * t / 2) & (np.abs(FY) > 1) & (np.abs(FX) > 1)
              & ~(grid(FY) & grid(FX)))
    ys = np.linspace(int(0.05 * h), h - t - int(0.05 * h), MOIRE_GRID).astype(int) if h - t > 0.1 * h else [(h - t) // 2]
    xs = np.linspace(int(0.05 * w), w - t - int(0.05 * w), MOIRE_GRID).astype(int) if w - t > 0.1 * w else [(w - t) // 2]
    peaks, total = [], 0
    for y in sorted(set(int(v) for v in ys)):
        for x in sorted(set(int(v) for v in xs)):
            tile = ycc[y:y + t, x:x + t].astype(np.float32)
            spectra = []
            for c in range(3):
                ch = tile[:, :, c]
                spectra.append(np.abs(np.fft.rfft2((ch - ch.mean()) * win)) ** 2)
            luma, chroma = spectra[0], spectra[1] + spectra[2]
            total += 1
            at = np.unravel_index(int(np.argmax(np.where(usable, chroma, -1))), chroma.shape)
            # against the spectrum just around it: a wave is one sharp peak, an edge or a pattern of patches is broad
            ring = usable & (np.hypot(FY - FY[at], FX - FX[at]) >= 3) & (np.hypot(FY - FY[at], FX - FX[at]) <= 8)
            around = float(np.median(chroma[ring])) if ring.any() else 0.0
            if around <= 0 or chroma[at] / around < MOIRE_MIN_PROMINENCE:
                continue
            y0, y1, x0, x1 = max(at[0] - 1, 0), at[0] + 2, max(at[1] - 1, 0), at[1] + 2
            c_power, l_power = float(chroma[y0:y1, x0:x1].sum()), float(luma[y0:y1, x0:x1].sum())
            amplitude = 2 * np.sqrt(c_power) / float(win.sum())
            if amplitude >= MOIRE_MIN_AMPLITUDE and np.sqrt(c_power / max(l_power, 1e-6)) >= MOIRE_MIN_CHROMA_RATIO:
                peaks.append((float(FY[at]), float(FX[at])))
    # a screen's moire is one wave over the whole picture: the tiles agree on where its peak is
    agree = max((sum(1 for q in peaks if abs(q[0] - p[0]) <= 1 and abs(q[1] - p[1]) <= 1) for p in peaks), default=0)
    return agree, total


def check_screen_capture(pic: Picture, meta: Meta, read_text: Optional[Callable]) -> Finding:
    """A screenshot of the MyJPJ app passes; any other screenshot is noted (low); a photo of a
    screen is noted too, at the severity PHOTO_OF_SCREEN_STATUS gives it (low now)."""
    if pic.rgb is None:
        return _skip()
    if pic.screenshot_possible and looks_like_screenshot(pic.rgb, meta):
        if is_myjpj(pic.rgb, read_text):
            return Finding("pass", 0.0, kind="myjpj_screenshot")
        return Finding("flag", 0.5, "low", kind="screenshot")
    hits, total = moire(pic.rgb)
    score = round(hits / total, 3) if total else 0.0
    if hits >= MOIRE_MIN_TILES and total and hits / total >= MOIRE_MIN_SHARE:
        return Finding("flag", score, _SCREEN_PHOTO_SEVERITY.get(PHOTO_OF_SCREEN_STATUS, "low"), kind="photo_of_screen")
    return Finding("pass", score)


def _residual(gray: np.ndarray) -> np.ndarray:
    """The picture's fine noise: a second difference that a smooth slope or shading does not pass."""
    import cv2
    k = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float32)
    return cv2.filter2D(gray.astype(np.float32), -1, k, borderType=cv2.BORDER_REFLECT)


def _band(gray: np.ndarray) -> np.ndarray:
    """The picture's grain at the scale a JPEG re-save keeps (a difference of two blurs): the finest
    noise is what a re-save on a shifted block grid changes most."""
    import cv2
    g = gray.astype(np.float32)
    return cv2.GaussianBlur(g, (0, 0), CM_BAND[0]) - cv2.GaussianBlur(g, (0, 0), CM_BAND[1])


def _flat(gray: np.ndarray) -> np.ndarray:
    """Pixels of flat paper: away from edges (and the JPEG ringing around them) and not clipped."""
    import cv2
    g = cv2.GaussianBlur(gray.astype(np.float32), (5, 5), 1.0)
    steep = (np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)) + np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))) / 4
    wide = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 3.0)
    slope = (np.abs(cv2.Sobel(wide, cv2.CV_32F, 1, 0, ksize=3)) + np.abs(cv2.Sobel(wide, cv2.CV_32F, 0, 1, ksize=3))) / 4
    # a sharp edge, or the soft shoulder of one in a blurred picture (identical in two prints of the same word)
    edges = ((steep > CM_FLAT_GRADIENT) | (slope > CM_FLAT_SLOPE)).astype(np.uint8)
    near = cv2.dilate(edges, np.ones((17, 17), np.uint8)) > 0
    return ~near & (gray > 5) & (gray < 250)


def _noise_agreement(src: np.ndarray, dst: np.ndarray) -> tuple[float, int]:
    """(correlation of the noise of the flat paper in two equal crops, pixels of it where the noise
    agrees locally). A region copied in an editor carries its noise: there the two agree pixel
    for pixel; two prints of the same word or crest, each with its own noise, do not."""
    import cv2
    if src.shape != dst.shape or min(src.shape) < 16:
        return 0.0, 0
    keep = _flat(src) & _flat(dst)
    if int(keep.sum()) < CM_MIN_FLAT:
        return 0.0, 0
    a, b = _band(src), _band(dst)
    ka, kb = a[keep], b[keep]
    if min(float(ka.std()), float(kb.std())) < CM_NOISE_MIN_STD:
        return 0.0, 0
    corr = float(np.corrcoef(ka, kb)[0, 1])
    m = keep.astype(np.float32)
    a, b = a * m, b * m
    k = (CM_LOCAL, CM_LOCAL)
    n = cv2.boxFilter(m, -1, k, normalize=False)
    sab = cv2.boxFilter(a * b, -1, k, normalize=False)
    saa = cv2.boxFilter(a * a, -1, k, normalize=False)
    sbb = cv2.boxFilter(b * b, -1, k, normalize=False)
    local = sab / np.sqrt(np.maximum(saa * sbb, 1e-6))
    floor = n * CM_NOISE_MIN_STD ** 2  # both sides noisy here too: a blank stretch on each side agrees in nothing
    agree = keep & (n >= 0.3 * CM_LOCAL * CM_LOCAL) & (saa >= floor) & (sbb >= floor) & (local >= CM_LOCAL_CORRELATION)
    return corr, int(agree.sum())


def _matched_pairs(small: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Keypoints of the picture matched with others of the same picture, far enough apart."""
    import cv2
    orb = cv2.ORB_create(nfeatures=CM_FEATURES * 4, fastThreshold=10, edgeThreshold=15)
    found = orb.detect(small, None)
    # the strongest in each cell of a grid: print and text would otherwise take every keypoint
    h, w = small.shape
    cells: dict = {}
    for k in found:
        cells.setdefault((int(k.pt[1] * CM_GRID / h), int(k.pt[0] * CM_GRID / w)), []).append(k)
    per = max(CM_FEATURES // (CM_GRID * CM_GRID), 8)
    chosen = [k for group in cells.values() for k in sorted(group, key=lambda k: -k.response)[:per]]
    kps, des = orb.compute(small, chosen)
    if des is None or len(kps) < CM_MIN_INLIERS * 2:
        return np.zeros((0, 2), np.float32), np.zeros((0, 2), np.float32)
    pts = np.array([k.pt for k in kps], dtype=np.float32)
    far = CM_MIN_OFFSET * max(small.shape)
    matches = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(des, des, k=min(6, len(kps)))
    src, dst, seen = [], [], set()
    for i, row in enumerate(matches):
        others = [m for m in row if m.trainIdx != i and np.hypot(*(pts[m.trainIdx] - pts[i])) >= 4]
        if len(others) < 1:
            continue
        best = others[0]
        nxt = others[1].distance if len(others) > 1 else 256.0
        j = best.trainIdx
        if best.distance > CM_MAX_HAMMING or best.distance >= CM_RATIO * nxt:
            continue
        if np.hypot(*(pts[j] - pts[i])) < far or (min(i, j), max(i, j)) in seen:
            continue
        seen.add((min(i, j), max(i, j)))
        a, b = pts[i], pts[j]
        if (b[0] - a[0], b[1] - a[1]) < (0, 0):  # one direction for every pair of a copy
            a, b = b, a
        src.append(a)
        dst.append(b)
    return np.array(src, np.float32).reshape(-1, 2), np.array(dst, np.float32).reshape(-1, 2)


def check_copy_move(pic: Picture) -> Finding:
    """A region of the picture copied elsewhere in it: keypoints that match others under one move,
    over a region of some size, confirmed by the copy carrying the same camera noise."""
    import cv2
    if pic.rgb is None:
        return _skip()
    gray = pic.gray
    small, scale = _resized(gray, CM_SIDE)
    src, dst = _matched_pairs(small)
    best, where = 0, None
    for _ in range(CM_MAX_MODELS):
        if len(src) < CM_MIN_INLIERS:
            break
        model, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=CM_RANSAC_PX,
                                                 maxIters=2000, confidence=0.995)
        if model is None or inl is None:
            break
        inl = inl.ravel().astype(bool)
        s, d = src[inl], dst[inl]
        src, dst = src[~inl], dst[~inl]
        if len(np.unique(np.round(s / 2), axis=0)) < CM_MIN_INLIERS:
            continue
        zoom = float(np.hypot(model[0, 0], model[1, 0]))
        x0, y0 = s.min(axis=0)
        x1, y1 = s.max(axis=0)
        if not 0.8 <= zoom <= 1.25 or x1 - x0 < CM_MIN_SPAN or y1 - y0 < CM_MIN_SPAN:
            continue
        if float(np.median(np.hypot(*(d - s).T))) < CM_MIN_OFFSET * max(small.shape):
            continue
        pad = 8
        box = ((x0 - pad) / scale, (y0 - pad) / scale, (x1 + pad) / scale, (y1 + pad) / scale)
        full = model.astype(np.float64).copy()
        full[:, 2] /= scale
        angle = abs(float(np.degrees(np.arctan2(model[1, 0], model[0, 0]))))
        shift = tuple(np.median(d - s, axis=0) / scale)
        # an editor's copy is most often moved without turning: try the move by whole pixels first
        agree = _confirm(gray, box, full, shift, scale, True) if angle < 2 and abs(zoom - 1) < 0.03 else 0
        if agree < CM_MIN_PIXELS and (angle >= 0.5 or abs(zoom - 1) >= 0.01):
            agree = max(agree, _confirm(gray, box, full, shift, scale, False))
        if agree > best:
            dx, dy = shift
            best, where = agree, (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)
    score = round(min(1.0, 0.5 * best / CM_MIN_PIXELS), 3)
    if best >= CM_MIN_PIXELS:
        return Finding("flag", score, SEVERITY["copy_move"], region=where)
    return Finding("pass", score)


def _confirm(gray: np.ndarray, box: tuple, full: np.ndarray, shift: tuple, scale: float, shift_only: bool) -> int:
    """Pixels of flat paper in `box` (grown by CM_GROW) whose noise is the same where the move takes them."""
    import cv2
    h, w = gray.shape
    x0, y0, x1, y1 = box
    x0, y0, x1, y1 = (int(max(x0 - CM_GROW, 0)), int(max(y0 - CM_GROW, 0)), int(min(x1 + CM_GROW, w)),
                      int(min(y1 + CM_GROW, h)))
    if x1 - x0 < 16 or y1 - y0 < 16:
        return 0
    src = gray[y0:y1, x0:x1]
    if not shift_only:
        m = full.copy()
        m[:, 2] += m[:, :2] @ np.array([x0, y0], dtype=np.float64)  # sample the copy at each pixel of the box
        dst = cv2.warpAffine(gray, m, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                             borderMode=cv2.BORDER_REFLECT)
        return _noise_agreement(src, dst)[1]

    # an editor's copy moves by whole pixels: find the exact move near the estimate, on the middle of the box
    reach = int(np.ceil(2 / scale)) + CM_REACH
    cx, cy = int(round(shift[0])), int(round(shift[1]))
    mx, my = (x0 + x1) // 2, (y0 + y1) // 2
    a0, b0, a1, b1 = max(x0, mx - 200), max(y0, my - 200), min(x1, mx + 200), min(y1, my + 200)
    if a0 + cx - reach < 0 or b0 + cy - reach < 0 or a1 + cx + reach > w or b1 + cy + reach > h:
        return 0
    area = gray[b0 + cy - reach:b1 + cy + reach, a0 + cx - reach:a1 + cx + reach]
    fit = cv2.matchTemplate(_band(area), _band(gray[b0:b1, a0:a1]), cv2.TM_CCOEFF_NORMED)
    _, top, _, (ix, iy) = cv2.minMaxLoc(fit)
    if top < CM_MIN_CORE_CORRELATION:
        return 0
    dx, dy = cx - reach + ix, cy - reach + iy
    if a0 + dx < 0 or b0 + dy < 0 or a1 + dx > w or b1 + dy > h:
        return 0
    core = _noise_agreement(gray[b0:b1, a0:a1], gray[b0 + dy:b1 + dy, a0 + dx:a1 + dx])[1]
    if core < CM_MIN_CORE_PIXELS:
        return core  # two prints of the same thing, each with its own noise: no need to look wider
    # the copy reaches past its keypoints: look as far again around them, wherever both sides are in the picture
    bx0, by0, bx1, by1 = box
    grow = max(2 * CM_GROW, bx1 - bx0, by1 - by0)
    x0, y0 = int(max(bx0 - grow, 0, -dx)), int(max(by0 - grow, 0, -dy))
    x1, y1 = int(min(bx1 + grow, w, w - dx)), int(min(by1 + grow, h, h - dy))
    if x1 - x0 < 16 or y1 - y0 < 16:
        return 0
    return _noise_agreement(gray[y0:y1, x0:x1], gray[y0 + dy:y1 + dy, x0 + dx:x1 + dx])[1]


_DCT8 = np.sqrt(2 / 8) * np.cos(np.pi * (2 * np.arange(8)[None, :] + 1) * np.arange(8)[:, None] / 16)
_HIGH = np.ascontiguousarray(_DCT8[5:].T).astype(np.float32)  # the three highest of the 8 frequencies


def _grid_profiles(y: np.ndarray, axis: int) -> tuple[np.ndarray, np.ndarray]:
    """For each window of 2x2 tiles and each of the 8 offsets of a block grid along `axis` (1: across,
    0: down): the log energy of the highest frequencies of the 8-pixel runs starting at that offset
    (the tile's median run, so that one straight edge of print, which a run boundary may happen to
    meet, does not count). A JPEG compression leaves its runs poor in them; at a shifted offset a run
    straddles two blocks and is not. Shapes (nty-1, ntx-1, 8) and, whether the window holds enough
    detail to tell, (nty-1, ntx-1)."""
    import cv2
    t = BAG_TILE
    energy = np.zeros(y.shape, np.float32)
    for k in range(_HIGH.shape[1]):  # every run at once: run x is the 8 pixels from x on
        kernel = _HIGH[:, k].reshape(1, 8) if axis == 1 else _HIGH[:, k].reshape(8, 1)
        c = cv2.filter2D(y, cv2.CV_32F, kernel, anchor=(0, 0), borderType=cv2.BORDER_CONSTANT)
        energy += np.multiply(c, c, out=c)
    energy = np.log1p(energy, out=energy)
    h, w = y.shape
    nty, ntx = ((h - 7) // t, w // t) if axis == 0 else (h // t, (w - 7) // t)
    out = np.empty((nty, ntx, 8), np.float32)
    half = t * t // 8 // 2
    for o in range(8):
        if axis == 1:  # runs from x = o, o + 8 ...: run j in tile j // 4
            runs = energy[: nty * t, o:o + ntx * t:8].reshape(nty, t, ntx, t // 8).transpose(0, 2, 1, 3)
        else:
            runs = energy[o:o + nty * t:8, : ntx * t].reshape(nty, t // 8, ntx, t).transpose(0, 2, 1, 3)
        runs = runs.reshape(nty, ntx, -1)
        out[:, :, o] = np.partition(runs, half, axis=2)[:, :, half]
    win = (out[:-1, :-1] + out[1:, :-1] + out[:-1, 1:] + out[1:, 1:]) / 4
    return win, win.mean(axis=2) >= BAG_MIN_ACTIVITY


def _foreign(profile: np.ndarray, ok: np.ndarray) -> tuple:
    """(the picture's usual profile, each window's against it, the offset other than the file's own
    (0) whose runs are the poorest in it, whether that stands out). The usual profile (the median
    window's) holds the grid of the file's own compression and of any earlier one of the whole
    picture; only what differs from it in one place is foreign."""
    centred = profile - profile.mean(axis=2, keepdims=True)
    usual = np.median(centred[ok], axis=0) if ok.any() else np.zeros(8, np.float32)
    d = centred - usual
    # where the file's own compression is strong, the runs one pixel off its grid (1 and 7) are poorer
    # too, both alike: only what one of them has beyond the other counts
    both = np.minimum(np.maximum(d[..., 1], d[..., 7]), 0)
    d[..., 1] -= both
    d[..., 7] -= both
    offset = np.argmin(d[..., 1:], axis=2) + 1
    low = np.take_along_axis(d, offset[..., None], axis=2)[..., 0]
    keep = np.ones(d.shape, bool)
    keep[..., 0] = False
    np.put_along_axis(keep, offset[..., None], False, axis=2)
    others = d[keep].reshape(d.shape[0], d.shape[1], 6)
    drop = others.mean(axis=2) - low
    spread = others.std(axis=2) + 0.01
    return usual, d, offset, ok & (drop >= BAG_MIN_DROP) & (drop / spread >= BAG_MIN_CONTRAST)


def check_recompressed_regions(pic: Picture) -> Finding:
    """A region carrying the 8x8 grid of another JPEG compression than the rest of the picture.
    The file's own last compression is at offset 0 (in stored pixels) in both directions; a grid at
    another offset found in one compact region, and not in the rest of the picture (where a crop and
    a re-save would leave it everywhere), is a patch pasted in from another JPEG."""
    import cv2
    if pic.rgb is None or not pic.jpeg:
        return _skip()
    y = pic.gray.astype(np.float32)
    if min(y.shape) < 4 * BAG_TILE:
        return _skip()
    found: list = []  # (axis, offset, score, (x0, y0, x1, y1) in pixels)
    t = BAG_TILE
    for axis in (1, 0):
        profile, ok = _grid_profiles(y, axis)
        usual, d, offset, sure = _foreign(profile, ok)
        if float(np.ptp(usual[2:7])) >= BAG_USUAL_UNEVEN:
            continue  # the picture as a whole carries another grid: an earlier compression of all of it
        windows = ok.size
        for value in np.unique(offset[sure]):
            mask = (sure & (offset == value)).astype(np.uint8)
            total = int(mask.sum())
            # windows a window apart are one region: a patch is seldom found whole in every window of it
            grown = cv2.dilate(mask, np.ones((3, 3), np.uint8))
            count, labels, stats, _ = cv2.connectedComponentsWithStats(grown, connectivity=8)
            for k in range(1, count):
                region = (labels == k) & (mask > 0)
                size = int(region.sum())
                if size < BAG_MIN_CLUSTER or size < BAG_MIN_SHARE * total:
                    continue  # small, or the same grid found in many places: the whole picture's history
                bx, by, bw, bh = (int(stats[k, i]) for i in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH,
                                                             cv2.CC_STAT_HEIGHT))
                if bw * bh > BAG_MAX_REGION_SHARE * windows or min(bw, bh) < BAG_MIN_SIDE + 2:
                    continue  # most of the picture, or a line of print along a run boundary
                if _drop_at(d[region], int(value)) < BAG_MIN_DROP * (BAG_NEXT_TO_OWN if value in (1, 7) else 1):
                    continue
                found.append((axis, int(value), min(1.0, 0.5 * size / BAG_MIN_CLUSTER),
                              ((bx + 1) * t, (by + 1) * t, (bx + bw) * t, (by + bh) * t)))
    best, where = 0.0, None
    for axis, value, score, box in found:
        # A grid one pixel off the file's own, found across one way only, is most often the file's own
        # compression on lines of print (a re-save at a lower quality, a crop by a pixel): an earlier
        # JPEG's grid lies both ways, so the other direction must show a foreign grid over the same place.
        # (A weaker sign the other way is not enough: a crop leaves the whole picture's earlier grid there.)
        if value in (1, 7) and not any(a != axis and _overlap(box, b) for a, _, _, b in found):
            continue
        if score > best:
            best, where = score, box
    if where is not None:
        return Finding("flag", round(best, 3), SEVERITY["recompressed_regions"], region=where)
    return Finding("pass", 0.0)


def _overlap(a: tuple, b: tuple) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _drop_at(d: np.ndarray, offset: int) -> float:
    """How much poorer the runs at `offset` are, on average over these windows, than at the other
    offsets but the file's own (0)."""
    mean = d.mean(axis=0)
    return float(np.mean([mean[i] for i in range(1, 8) if i != offset]) - mean[offset])


def noise_map(gray: np.ndarray) -> np.ndarray:
    """The level of the fine noise in each SPLICE_TILE square, away from edges (NaN: too few such pixels)."""
    import cv2
    t = SPLICE_TILE
    h, w = gray.shape
    nty, ntx = h // t, w // t
    r = np.abs(_residual(gray))[: nty * t, : ntx * t]
    g = cv2.GaussianBlur(gray.astype(np.float32), (3, 3), 0)
    steep = (np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)) + np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))) / 4
    quiet = (cv2.dilate((steep > SPLICE_EDGE).astype(np.uint8), np.ones((5, 5), np.uint8)) == 0) & (gray > 5) & (gray < 250)
    keep = quiet[: nty * t, : ntx * t].astype(np.float32)
    s = (r * keep).reshape(nty, t, ntx, t).sum(axis=(1, 3))
    n = keep.reshape(nty, t, ntx, t).sum(axis=(1, 3))
    level = np.sqrt(np.pi / 2) / 6 * s / np.maximum(n, 1)
    level[n < 0.3 * t * t] = np.nan
    return level


def check_splice(pic: Picture, regions: list) -> Finding:
    """Only where clear: a region already flagged (copy_move or recompressed_regions) whose noise
    level differs sharply from the ring around it. Never flags alone."""
    if pic.rgb is None:
        return _skip()
    if not regions:
        return Finding("pass", 0.0)
    t = SPLICE_TILE
    h, w = pic.gray.shape
    best = 1.0
    for x0, y0, x1, y1 in regions:
        # the noise of the tiles of the region and of a ring three tiles wide around it, on a crop that holds both
        a0, b0 = int(np.ceil(max(x0, 0) / t)), int(np.ceil(max(y0, 0) / t))
        a1, b1 = int(min(x1, w) // t), int(min(y1, h) // t)
        if a1 <= a0 or b1 <= b0:
            continue
        c0, d0 = max(a0 - 3, 0), max(b0 - 3, 0)
        c1, d1 = min(a1 + 3, w // t), min(b1 + 3, h // t)
        levels = noise_map(pic.gray[d0 * t:d1 * t, c0 * t:c1 * t])
        inside = np.zeros(levels.shape, bool)
        inside[b0 - d0:b1 - d0, a0 - c0:a1 - c0] = True
        inner, ring = levels[inside], levels[~inside]
        inner, ring = inner[~np.isnan(inner)], ring[~np.isnan(ring)]
        if inner.size < SPLICE_MIN_TILES or ring.size < SPLICE_MIN_TILES:
            continue
        a, b = max(float(np.median(inner)), 0.05), max(float(np.median(ring)), 0.05)
        if max(a, b) < SPLICE_MIN_NOISE:
            continue  # no noise on either side: nothing to compare
        best = max(best, a / b, b / a)
    score = round(min(1.0, 0.5 * best / SPLICE_NOISE_RATIO), 3) if best > 1 else 0.0
    if best >= SPLICE_NOISE_RATIO:
        return Finding("flag", score, SEVERITY["splice"])
    return Finding("pass", score)


# --- one file -----------------------------------------------------------------------------------
def _page_checks(pic: Picture, meta: Meta, document_type: Optional[str], read_text: Optional[Callable],
                 deadline: float, broken: list) -> dict:
    out: dict = {name: _skip() for name in CHECKS}

    def run(name: str, fn: Callable, *args) -> None:  # noqa: ANN002
        if time.monotonic() > deadline:
            raise Temporary()
        try:
            out[name] = fn(*args)
        except (MemoryError, Temporary):
            raise
        except Exception as exc:  # noqa: BLE001 - one check failing makes the answer inconclusive, not a 500
            log.warning("authenticity check %s failed: %s", name, type(exc).__name__)
            broken.append(name)
            out[name] = _skip()

    if pic.number == 1:
        run("metadata_inconsistent", check_metadata, meta, pic)
    if pic.rgb is None:  # born digital: the camera checks have nothing to look at
        return out
    run("low_quality", check_low_quality, pic, document_type)
    run("screen_capture", check_screen_capture, pic, meta, read_text)
    if out["low_quality"].result == "flag":
        return out  # too small or too blurred for its pixels to say anything: the driver retakes it
    run("copy_move", check_copy_move, pic)
    if meta.camera:  # a file as a camera saved it; once a messaging app or an editor has re-saved it, an honest
        run("recompressed_regions", check_recompressed_regions, pic)  # re-save looks like a pasted region: skip
    regions = [f.region for f in (out["copy_move"], out["recompressed_regions"]) if f.result == "flag" and f.region]
    run("splice", check_splice, pic, regions)
    return out


def check(data: bytes, document_type: Optional[str] = None, side: Optional[str] = None, max_pages: int = 5,
          read_text: Optional[Callable] = None) -> dict:
    """The answer of POST /v1/authenticity/check for these bytes. `read_text(bgr) -> [str]` reads a
    screenshot once, to tell the MyJPJ app's from others; without it no screenshot is the app's."""
    began = time.monotonic()
    deadline = began + DEADLINE_SECONDS
    digest = hashlib.sha256(data).hexdigest()
    pages: list = []  # (number, {check: Finding})
    broken: list = []
    unsupported = temporary = False
    try:
        meta, pictures, _ = _open(data, max(1, max_pages), deadline)
        for pic in pictures:
            pages.append((pic.number, _page_checks(pic, meta, document_type, read_text, deadline, broken)))
            pic.rgb = pic._gray = None  # let a page's pixels go before the next is rendered
    except Unsupported:
        unsupported = True
    except (Temporary, MemoryError):
        temporary = True
    except Exception as exc:  # noqa: BLE001 - a page that cannot be rendered: inconclusive, never a 500
        log.warning("authenticity check could not finish: %s", type(exc).__name__)
        broken.append("open")
    if not pages:
        pages = [(1, {name: _skip() for name in CHECKS})]
    return answer(digest, pages, unsupported=unsupported, temporary=temporary, broken=bool(broken),
                  duration_ms=int((time.monotonic() - began) * 1000))


def answer(digest: str, pages: list, unsupported: bool = False, temporary: bool = False, broken: bool = False,
           duration_ms: int = 0) -> dict:
    reasons, checks = [], []
    for number, found in pages:
        for name in CHECKS:
            f = found[name]
            if name in RESERVED:
                f = _skip()
            checks.append({"name": name, "result": f.result, "score": float(f.score), "page": number})
            if f.result == "flag":
                reasons.append({"code": name, "severity": f.severity or "low", "page": number,
                                "_kind": f.kind})
    if unsupported:
        reasons.append({"code": "unsupported_file", "severity": SEVERITY["unsupported_file"], "page": 1, "_kind": None})
    codes = {r["code"] for r in reasons}
    screen_photo = any(r["_kind"] == "photo_of_screen" for r in reasons)
    if any(r["severity"] == "high" for r in reasons) or (screen_photo and PHOTO_OF_SCREEN_STATUS == "suspicious"):
        status, action = "suspicious", "resubmit"
    elif temporary:
        status, action = "inconclusive", "retry"
    elif "unsupported_file" in codes:
        status, action = "inconclusive", "review"
    elif "low_quality" in codes:
        status, action = "inconclusive", "resubmit"
    elif screen_photo and PHOTO_OF_SCREEN_STATUS == "inconclusive":
        status, action = "inconclusive", "review"
    elif broken:
        status, action = "inconclusive", "review"
    else:
        status, action = "clear", "continue"
    return {
        "schema_version": SCHEMA_VERSION,
        "check_id": "auth_" + uuid.uuid4().hex,
        "input_sha256": digest,
        "status": status,
        "recommended_action": action,
        "reasons": [{k: v for k, v in r.items() if not k.startswith("_")} for r in reasons],
        "checks": checks,
        "model_versions": dict(MODEL_VERSIONS),
        "policy_version": POLICY_VERSION,
        "_duration_ms": duration_ms,
    }


def ocr_lines(bgr: np.ndarray) -> list:
    """The service's own reader, for the MyJPJ test of a screenshot."""
    from . import engine
    if not engine.available():
        raise RuntimeError("no reader")
    return [ln["text"] for ln in engine.read(bgr)]
