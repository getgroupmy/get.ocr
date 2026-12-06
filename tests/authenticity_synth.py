"""Made-up pictures for the authenticity checks: a clean page with text and a fine guilloche
background, a phone photo of it, its benign edits, and each kind of forgery. Every name, number
and word on them is invented."""
from __future__ import annotations

import io
import struct
from typing import Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw

from tests.synth import _font

WORDS = [("NAMA / NAME", "AHMAD FAUZI BIN OSMAN"), ("NO. KAD", "900101-14-5521"), ("ALAMAT", "NO 7 JALAN MAWAR 3"),
         ("", "JALAN SEROJA 2"), ("TARIKH LAHIR", "01-01-1990"), ("TARIKH TAMAT", "31-12-2029"),
         ("KELAS", "D DA B2"), ("NO. SIRI", "A1234567")]


def guilloche(h: int, w: int, scale: float, seed: int) -> np.ndarray:
    """A pale, fine pattern of wavy lines, as printed behind the text of a card or a certificate."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    out = np.full((h, w, 3), 246, np.float32)
    for colour, spacing, amp, period, tilt in (((185, 205, 238), 7.3, 9, 61, 0.0), ((228, 196, 214), 8.6, 13, 97, 0.35),
                                               ((200, 228, 205), 11.2, 6, 43, -0.6)):
        sp, a, p = spacing * scale, amp * scale, period * scale
        phase = rng.uniform(0, 6.28)
        u = yy + tilt * xx + a * np.sin(2 * np.pi * xx / p + phase) + 0.5 * a * np.sin(2 * np.pi * yy / (2.7 * p))
        line = np.abs(((u / sp) % 1.0) - 0.5) * sp  # distance to the nearest line
        ink = np.clip(1.2 - line / max(0.6 * scale, 0.6), 0, 1)[..., None]
        out = out * (1 - 0.8 * ink) + np.array(colour, np.float32) * 0.8 * ink
    return out


def _logo(d: ImageDraw.ImageDraw, x: int, y: int, r: int, s: float) -> None:
    d.ellipse([x - r, y - r, x + r, y + r], outline=(30, 60, 140), width=max(2, int(3 * s)))
    d.polygon([(x, y - int(0.7 * r)), (x + int(0.2 * r), y - int(0.15 * r)), (x + int(0.7 * r), y - int(0.1 * r)),
               (x + int(0.3 * r), y + int(0.25 * r)), (x + int(0.45 * r), y + int(0.75 * r)), (x, y + int(0.45 * r)),
               (x - int(0.45 * r), y + int(0.75 * r)), (x - int(0.3 * r), y + int(0.25 * r)),
               (x - int(0.7 * r), y - int(0.1 * r)), (x - int(0.2 * r), y - int(0.15 * r))], fill=(200, 160, 30))
    d.text((x - int(0.75 * r), y + r + int(6 * s)), "JABATAN", fill=(30, 60, 140), font=_font(int(20 * s)))


def document(w: int = 1200, h: int = 1600, seed: int = 0) -> np.ndarray:
    """A clean page, RGB: a guilloche ground, a heading band, labelled lines (some words twice),
    the same crest in two corners, a table and a textured portrait."""
    s = w / 1200
    rng = np.random.default_rng(seed)
    page = np.full((h, w, 3), 250, np.float32)
    m = int(40 * s)
    page[m:h - m, m:w - m] = guilloche(h - 2 * m, w - 2 * m, s, seed)
    im = Image.fromarray(page.astype(np.uint8))
    d = ImageDraw.Draw(im)
    d.rectangle([m, m, w - m, m + int(110 * s)], fill=(20, 70, 130))
    d.text((m + int(150 * s), m + int(30 * s)), "SIJIL CONTOH PEMANDU", fill="white", font=_font(int(48 * s)))
    _logo(d, int(m + 70 * s), int(m + 230 * s), int(50 * s), s)
    _logo(d, int(w - m - 90 * s), int(m + 230 * s), int(50 * s), s)
    # the portrait: shapes of many colours over a smooth ground, rich in corners
    px0, py0, px1, py1 = int(w - m - 360 * s), int(380 * s), int(w - m - 40 * s), int(800 * s)
    small = rng.uniform(80, 200, (12, 9, 3)).astype(np.float32)
    ground = cv2.resize(small, (px1 - px0, py1 - py0), interpolation=cv2.INTER_CUBIC)
    portrait = Image.fromarray(np.clip(ground, 0, 255).astype(np.uint8))
    pd = ImageDraw.Draw(portrait)
    for _ in range(40):
        cx, cy = rng.integers(0, px1 - px0), rng.integers(0, py1 - py0)
        rr = int(rng.integers(6, 40) * s)
        colour = tuple(int(c) for c in rng.integers(20, 235, 3))
        if rng.random() < 0.5:
            pd.ellipse([cx - rr, cy - rr, cx + rr, cy + int(rr * 1.4)], fill=colour)
        else:
            pd.rectangle([cx - rr, cy - rr // 2, cx + rr, cy + rr], fill=colour)
    im.paste(portrait, (px0, py0))
    d.rectangle([px0, py0, px1, py1], outline=(40, 40, 40), width=max(1, int(2 * s)))
    y = int(380 * s)
    for label, value in WORDS:
        if label:
            d.text((m + int(30 * s), y), label, fill=(60, 60, 60), font=_font(int(24 * s)))
        d.text((m + int(30 * s), y + int(30 * s)), value, fill=(10, 10, 10), font=_font(int(36 * s)))
        y += int(90 * s)
    # a table
    ty = y + int(30 * s)
    for r in range(5):
        d.line([(m + int(30 * s), ty + r * int(50 * s)), (w - m - int(30 * s), ty + r * int(50 * s))], fill=(50, 50, 50),
               width=max(1, int(2 * s)))
    for c in range(4):
        x = m + int(30 * s) + c * int((w - 2 * m - 60 * s) / 3)
        d.line([(x, ty), (x, ty + 4 * int(50 * s))], fill=(50, 50, 50), width=max(1, int(2 * s)))
    for r in range(4):
        for c in range(3):
            x = m + int(45 * s) + c * int((w - 2 * m - 60 * s) / 3)
            d.text((x, ty + r * int(50 * s) + int(10 * s)), ("RM 120.00", "LULUS", "2026")[c], fill=(20, 20, 20),
                   font=_font(int(26 * s)))
    return np.asarray(im)


def photographed(img: np.ndarray, seed: int = 0, noise: float = 3.0, angle: float = 1.2, blur: float = 0.8,
                 shade: float = 0.12) -> np.ndarray:
    """As a phone camera takes it: turned a little, unevenly lit, slightly soft, with sensor noise."""
    rng = np.random.default_rng(seed + 1000)
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    out = cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(120, 110, 100)).astype(np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    light = 1 - shade * ((xx / w - 0.3) ** 2 + (yy / h - 0.4) ** 2)
    out *= light[..., None]
    if blur:
        out = cv2.GaussianBlur(out, (0, 0), blur)
    grain = rng.normal(0, 1, (h, w)).astype(np.float32)
    grain = cv2.GaussianBlur(grain, (0, 0), 0.6)
    grain *= noise / (grain.std() + 1e-6)
    colour = rng.normal(0, noise * 0.4, (h // 2 + 1, w // 2 + 1, 3)).astype(np.float32)
    colour = cv2.resize(colour, (w, h), interpolation=cv2.INTER_LINEAR)
    out = out + grain[..., None] + colour
    return np.clip(out, 0, 255).astype(np.uint8)


def phone_camera(scene: np.ndarray, seed: int = 0, iso: float = 0.5) -> np.ndarray:
    """A phone camera's own pipeline, crudely: a Bayer mosaic and its demosaic, noise that grows with the
    light, colour and brightness denoising, and sharpening (which leaves a phone photo's text edges hard)."""
    rng = np.random.default_rng(seed + 99)
    img = cv2.GaussianBlur(scene.astype(np.float32), (0, 0), 0.7)
    lin = (img / 255) ** 2.2
    h, w = lin.shape[:2]
    bayer = np.zeros((h, w), np.float32)
    bayer[0::2, 0::2], bayer[0::2, 1::2] = lin[0::2, 0::2, 0], lin[0::2, 1::2, 1]
    bayer[1::2, 0::2], bayer[1::2, 1::2] = lin[1::2, 0::2, 1], lin[1::2, 1::2, 2]
    bayer += rng.normal(0, 1, bayer.shape).astype(np.float32) * np.sqrt(bayer * 0.0004 * iso + 0.00001 * iso)
    rgb = cv2.cvtColor(np.clip(bayer * 65535, 0, 65535).astype(np.uint16), cv2.COLOR_BayerRG2RGB).astype(np.float32)
    rgb = np.clip(rgb / 65535, 0, 1) ** (1 / 2.2) * 255
    ycc = cv2.cvtColor(np.clip(rgb, 0, 255).astype(np.uint8), cv2.COLOR_RGB2YCrCb).astype(np.float32)
    for c in (1, 2):
        ycc[..., c] = cv2.GaussianBlur(ycc[..., c], (0, 0), 2.0)
    ycc[..., 0] = cv2.bilateralFilter(np.clip(ycc[..., 0], 0, 255).astype(np.uint8), 5, 6, 3).astype(np.float32)
    ycc[..., 0] += 0.6 * (ycc[..., 0] - cv2.GaussianBlur(ycc[..., 0], (0, 0), 1.2))
    return cv2.cvtColor(np.clip(ycc, 0, 255).astype(np.uint8), cv2.COLOR_YCrCb2RGB)


def card_on_table(w: int = 1600, h: int = 1200, seed: int = 0, share: float = 0.35) -> np.ndarray:
    """A phone photo of a small made-up card on a plain table: the card, the only detail in the picture,
    covers about `share` of it."""
    card = document(1000, 640, seed)
    scale = (share * w * h / (card.shape[0] * card.shape[1])) ** 0.5
    card = cv2.resize(card, (int(card.shape[1] * scale), int(card.shape[0] * scale)), interpolation=cv2.INTER_AREA)
    scene = np.full((h, w, 3), 90, np.uint8)
    y0, x0 = (h - card.shape[0]) // 2, (w - card.shape[1]) // 2
    scene[y0:y0 + card.shape[0], x0:x0 + card.shape[1]] = card
    return phone_camera(scene, seed)


def jpeg(img: np.ndarray, quality: int = 92, exif: Optional[bytes] = None, subsampling: int = 2) -> bytes:
    b = io.BytesIO()
    kw = {"exif": exif} if exif else {}
    Image.fromarray(img).save(b, "JPEG", quality=quality, subsampling=subsampling, **kw)
    return b.getvalue()


def png(img: np.ndarray) -> bytes:
    b = io.BytesIO()
    Image.fromarray(img).save(b, "PNG")
    return b.getvalue()


def decode(data: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))


def _tiff_ifd(entries: list, at: int, next_ifd: int) -> bytes:
    """One little-endian IFD placed at `at`, with the values that do not fit in an entry after it."""
    head = 2 + 12 * len(entries) + 4
    body, extra = struct.pack("<H", len(entries)), b""
    for tag, kind, value in sorted(entries, key=lambda e: e[0]):
        if kind == 2:
            raw, count = value + b"\x00", len(value) + 1
        elif kind == 3:
            raw, count = struct.pack("<H", value), 1
        elif kind == 4:
            raw, count = struct.pack("<I", value), 1
        else:  # 5, rational
            raw, count = struct.pack("<II", *value), 1
        if len(raw) <= 4:
            body += struct.pack("<HHI", tag, kind, count) + raw.ljust(4, b"\x00")
        else:
            body += struct.pack("<HHII", tag, kind, count, at + head + len(extra))
            extra += raw + (b"\x00" if len(raw) % 2 else b"")
    return body + struct.pack("<I", next_ifd) + extra


def camera_exif(software: Optional[str] = None, thumbnail: Optional[bytes] = None, taken: str = "2026:11:20 10:15:00",
                changed: str = "2026:11:20 10:15:00", camera: bool = True) -> bytes:
    """EXIF as a phone camera writes it (a made-up phone), with an optional Software tag and JPEG thumbnail."""
    def ifd0(exif_at: int, ifd1_at: int) -> list:
        e = [(306, 2, changed.encode()), (34665, 4, exif_at)]
        if camera:
            e += [(271, 2, b"Contoh"), (272, 2, b"Contoh Phone 7")]
        if software:
            e.append((305, 2, software.encode()))
        return e
    sub = [(36867, 2, taken.encode())] + ([(33434, 5, (1, 120)), (33437, 5, (18, 10))] if camera else [])
    size0 = len(_tiff_ifd(ifd0(0, 0), 8, 0))
    exif_at = 8 + size0
    sub_bytes = _tiff_ifd(sub, exif_at, 0)
    ifd1_at = exif_at + len(sub_bytes)
    first = b""
    if thumbnail:
        probe = _tiff_ifd([(259, 3, 6), (513, 4, 0), (514, 4, len(thumbnail))], ifd1_at, 0)
        first = _tiff_ifd([(259, 3, 6), (513, 4, ifd1_at + len(probe)), (514, 4, len(thumbnail))], ifd1_at, 0) + thumbnail
    tiff = b"II*\x00" + struct.pack("<I", 8) + _tiff_ifd(ifd0(exif_at, ifd1_at if thumbnail else 0), 8,
                                                         ifd1_at if thumbnail else 0) + sub_bytes + first
    return b"Exif\x00\x00" + tiff


def thumbnail_of(img: np.ndarray, side: int = 160) -> bytes:
    h, w = img.shape[:2]
    t = Image.fromarray(img)
    t.thumbnail((side, side))
    b = io.BytesIO()
    t.save(b, "JPEG", quality=85)
    return b.getvalue()


def phone_photo(w: int = 1200, h: int = 1600, seed: int = 0, quality: int = 92, **kw) -> bytes:
    """A phone photo of a made-up page, as the camera saves it (EXIF with a thumbnail)."""
    img = photographed(document(w, h, seed), seed, **kw)
    return jpeg(img, quality, camera_exif(thumbnail=thumbnail_of(img)))


# --- benign edits -------------------------------------------------------------------------------
def benign(img: np.ndarray, how: str) -> np.ndarray:
    h, w = img.shape[:2]
    if how == "crop":
        return img[37:h - 21, 13:w - 45]
    if how == "rotate90":
        return np.ascontiguousarray(np.rot90(img))
    if how == "rotate":
        m = cv2.getRotationMatrix2D((w / 2, h / 2), 3.0, 1.0)
        return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(120, 110, 100))
    if how == "resize":
        return cv2.resize(img, (w * 3 // 4, h * 3 // 4), interpolation=cv2.INTER_AREA)
    if how == "brightness":
        return np.clip(img.astype(np.float32) * 1.15 + 12, 0, 255).astype(np.uint8)
    if how == "contrast":
        return np.clip((img.astype(np.float32) - 128) * 1.3 + 128, 0, 255).astype(np.uint8)
    if how == "hdr":  # local tone mapping: the dark side lifted, the bright side held back
        f = img.astype(np.float32) / 255
        lum = cv2.GaussianBlur(f.mean(axis=2), (0, 0), max(h, w) / 20)
        gain = np.clip(0.55 / (lum + 0.05), 0.7, 1.6) ** 0.6
        return np.clip(f * gain[..., None] * 255, 0, 255).astype(np.uint8)
    raise ValueError(how)


# --- forgeries ----------------------------------------------------------------------------------
def copy_move(img: np.ndarray, seed: int = 0) -> np.ndarray:
    """A piece of the portrait copied over the text at the left, as an editor's clone stamp would."""
    h, w = img.shape[:2]
    s = w / 1200
    out = img.copy()
    sx, sy, bw, bh = int(w - 40 * s - 330 * s), int(420 * s), int(240 * s), int(200 * s)
    dx, dy = int(90 * s) + seed % 5, int(1000 * s) + seed % 7
    out[dy:dy + bh, dx:dx + bw] = img[sy:sy + bh, sx:sx + bw]
    return out


def paste_recompressed(img: np.ndarray, quality: int = 50, seed: int = 0, digital: bool = False) -> np.ndarray:
    """A patch from another JPEG (another made-up page, saved at `quality`) pasted over the values.
    `digital`: the other page as a program draws it, without a camera's noise."""
    h, w = img.shape[:2]
    s = w / 1200
    other = document(w, h, seed + 7) if digital else photographed(document(w, h, seed + 7), seed + 7, noise=2.0)
    donor = decode(jpeg(other, quality))
    out = img.copy()
    x0, y0, bw, bh = int(60 * s) + 3, int(400 * s) + 5, int(420 * s), int(260 * s)
    out[y0:y0 + bh, x0:x0 + bw] = donor[int(380 * s):int(380 * s) + bh, int(50 * s):int(50 * s) + bw]
    return out


def screen_photo(img: np.ndarray, seed: int = 0) -> np.ndarray:
    """A camera photo of the page shown on a screen: each screen pixel is red, green and blue stripes
    with dark gaps, sampled by the camera at a little over one screen pixel per camera pixel."""
    h, w = img.shape[:2]
    shown = cv2.resize(img, (w // 2, h // 2), interpolation=cv2.INTER_AREA).astype(np.float32)
    sh, sw = shown.shape[:2]
    big = np.zeros((sh * 3, sw * 3, 3), np.float32)
    for c in range(3):  # the sub-pixel stripes, each a third of the pixel wide
        big[:, c::3, c] = np.repeat(np.repeat(shown[:, :, c], 3, axis=0), 1, axis=1)
    big[2::3] *= 0.35  # the dark rows between pixels
    m = cv2.getRotationMatrix2D((big.shape[1] / 2, big.shape[0] / 2), 2.0, (w / big.shape[1]) * 1.02)
    m[0, 2] += (w - big.shape[1]) / 2
    m[1, 2] += (h - big.shape[0]) / 2
    cam = cv2.warpAffine(big * 1.8, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(15, 15, 15))
    return photographed(np.clip(cam, 0, 255).astype(np.uint8), seed, angle=0.0, blur=0.5)


def screenshot(w: int = 1080, h: int = 2400, title: str = "MyJPJ", seed: int = 0) -> np.ndarray:
    """A phone's screenshot of an app: a flat status bar, a title bar, a card with lines of text."""
    rng = np.random.default_rng(seed)
    im = Image.new("RGB", (w, h), (245, 246, 248))
    d = ImageDraw.Draw(im)
    d.text((40, 12), "10:42", fill=(20, 20, 20), font=_font(34))
    d.rectangle([w - 120, 18, w - 50, 44], outline=(20, 20, 20), width=3)
    d.rectangle([0, 70, w, 200], fill=(24, 54, 120))
    d.text((60, 110), title, fill="white", font=_font(54))
    d.rounded_rectangle([40, 260, w - 40, 1500], radius=30, fill=(255, 255, 255), outline=(225, 225, 230), width=2)
    y = 300
    for label, value in WORDS:
        if label:
            d.text((80, y), label, fill=(110, 110, 110), font=_font(30))
        d.text((80, y + 40), value, fill=(10, 10, 10), font=_font(44))
        y += 140
    for i, word in enumerate(("Vehicle Information", "Fullscreen View", "SHOW QR")):
        d.rounded_rectangle([80, 1560 + i * 150, w - 80, 1680 + i * 150], radius=20, fill=(24, 54, 120))
        d.text((130, 1595 + i * 150), word if title == "MyJPJ" else ("Open", "Share", "Settings")[i], fill="white",
               font=_font(44))
    del rng
    return np.asarray(im)


def blurred(img: np.ndarray, sigma: float = 4.0) -> np.ndarray:
    return cv2.GaussianBlur(img, (0, 0), sigma)


def scanned_pdf(img: np.ndarray, quality: int = 85) -> bytes:
    """A one-page PDF holding a JPEG of the picture, as a scanner app makes one (no text layer)."""
    b = io.BytesIO()
    Image.fromarray(img).save(b, "PDF", resolution=200.0, quality=quality)
    return b.getvalue()


def vehicle(w: int = 1200, h: int = 1600, seed: int = 0) -> np.ndarray:
    """A made-up vehicle photo: sky and road, a car body with wheels, windows and a plate, and a
    tiled wall behind (a pattern that repeats, as walls, fences and grilles do)."""
    rng = np.random.default_rng(seed)
    s = w / 1200
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.zeros((h, w, 3), np.float32)
    img[:] = (150 + 60 * yy / h)[..., None] * np.array([0.6, 0.75, 1.0])  # sky
    wall = (yy > 0.25 * h) & (yy < 0.55 * h)
    tiles = (((xx // (37 * s)) + (yy // (23 * s))) % 2)[..., None] * np.array([25, 10, 5]) + np.array([150, 120, 100])
    img[wall] = tiles[wall]
    img[yy >= 0.55 * h] = (70, 72, 75)
    im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)
    colour = tuple(int(c) for c in rng.integers(30, 220, 3))
    d.rounded_rectangle([int(0.1 * w), int(0.45 * h), int(0.9 * w), int(0.75 * h)], radius=int(60 * s), fill=colour)
    d.polygon([(int(0.25 * w), int(0.45 * h)), (int(0.35 * w), int(0.33 * h)), (int(0.68 * w), int(0.33 * h)),
               (int(0.78 * w), int(0.45 * h))], fill=colour)
    d.polygon([(int(0.3 * w), int(0.44 * h)), (int(0.37 * w), int(0.35 * h)), (int(0.5 * w), int(0.35 * h)),
               (int(0.5 * w), int(0.44 * h))], fill=(40, 50, 60))
    for cx in (0.25, 0.75):
        r = int(0.08 * w)
        d.ellipse([int(cx * w) - r, int(0.75 * h) - r, int(cx * w) + r, int(0.75 * h) + r], fill=(20, 20, 20))
        d.ellipse([int(cx * w) - r // 2, int(0.75 * h) - r // 2, int(cx * w) + r // 2, int(0.75 * h) + r // 2],
                  fill=(170, 170, 175))
    d.rectangle([int(0.4 * w), int(0.62 * h), int(0.6 * w), int(0.67 * h)], fill=(250, 250, 250), outline=(0, 0, 0))
    d.text((int(0.42 * w), int(0.625 * h)), "WXY 1234", fill=(0, 0, 0), font=_font(int(40 * s)))
    return np.asarray(im)
