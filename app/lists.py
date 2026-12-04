"""What a printed list of items carries beside its lines of text: the quantity standing alone in
front of an item, a pen stroke through it, and the empty [ ] or the small square printed at the end of a row.

The line finder misses a lone "1" set apart from the item's name, more so with a pen stroke over
it. Here the place in front of each line is looked at directly."""
from __future__ import annotations

import logging
import re
from typing import Optional

import numpy as np

log = logging.getLogger("ocr.lists")
REACH = 3.5      # how far left of a line its quantity may stand, in line heights
SURE = 0.6       # a recovered quantity is kept when the reader is at least this sure of the digit
PEN_COLOUR = 12  # how far from the print's own colour ink must be to count as a pen
ALIKE = 0.6      # a digit under a pen stroke is taken when it fits a clean one at least this well
NEAR_ROWS = 4    # a struck quantity is looked for this many line heights from a known one, no further
COLUMN = 0.7     # quantities of one list stand under each other: within this many line heights
# a crossed digit that the reader, read through the stroke, does not give as the best-fitting clean digit is taken
# only where it fits that digit at least this well: a crossed 2 fits a clean 1 at 0.95 and better, its own 2 at 1
ALONE = 0.98
_QUANTITY = re.compile(r"^\d{1,3}$")
_STARTS_WITH_QUANTITY = re.compile(r"^(\d{1,3})\s+\S")
_GLUED = re.compile(r"^(\d)(?=[^\W\d_])")  # "2Stir-Fried Vege Sawi": a quantity read with no space before the name


def _span(box: list) -> tuple:
    xs, ys = [p[0] for p in box], [p[1] for p in box]
    return min(xs), min(ys), max(xs), max(ys)


def _ink(img: np.ndarray, gray: np.ndarray, box: tuple, like: tuple) -> tuple:
    """In one place of the picture: the printed ink and the pen ink, as two masks. Pen ink is ink
    of another colour than the print of the line beside it (`like`, that line's box): thermal
    print photographs brownish and a blue pen does not, whatever the light on the paper."""
    import cv2
    x0, y0, x1, y1 = box
    part = gray[y0:y1, x0:x1].astype(np.int16)
    dark = part < float(np.percentile(part, 80)) - 45
    lx0, ly0, lx1, ly1 = (int(v) for v in like)
    text = gray[ly0:ly1, lx0:lx1].astype(np.int16)
    printed = text < float(np.percentile(text, 80)) - 45
    if printed.sum() < 20 or not dark.any():
        return dark, np.zeros(dark.shape, bool)
    lab = cv2.cvtColor(img[ly0:ly1, lx0:lx1], cv2.COLOR_BGR2LAB).astype(np.int16)
    a0, b0 = int(np.median(lab[..., 1][printed])), int(np.median(lab[..., 2][printed]))
    here = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2LAB).astype(np.int16)
    pen = dark & (np.hypot(here[..., 1] - a0, here[..., 2] - b0) > PEN_COLOUR)
    pen = cv2.morphologyEx(pen.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)) > 0  # not single specks
    near = cv2.dilate(pen.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    return dark & ~near, pen


def _slanted_line(gray: np.ndarray, box: tuple, height: float) -> np.ndarray:
    """A pen stroke of the print's own colour: a straight slanted line longer than any stroke of a
    printed letter. Returns where it runs inside the box."""
    import cv2
    x0, y0, x1, y1 = box
    part = gray[y0:y1, x0:x1]
    mask = np.zeros(part.shape, np.uint8)
    if part.size == 0:
        return mask > 0
    dark = (part.astype(np.int16) < float(np.percentile(part, 80)) - 45).astype(np.uint8) * 255
    found = cv2.HoughLinesP(dark, 1, np.pi / 180, threshold=int(1.2 * height), minLineLength=int(1.5 * height),
                            maxLineGap=int(0.25 * height))
    for ax, ay, bx, by in (found.reshape(-1, 4) if found is not None else []):
        slant = abs(np.degrees(np.arctan2(by - ay, bx - ax))) % 180
        if 20 <= min(slant, 180 - slant) <= 75:  # not a ruled line, not the stem of a letter
            cv2.line(mask, (int(ax), int(ay)), (int(bx), int(by)), 255, max(int(0.14 * height), 2))
    return (mask > 0) & (cv2.dilate(dark, np.ones((3, 3), np.uint8)) > 0)


def _is_stroke(pen: np.ndarray, height: float) -> bool:
    """A pen stroke is long; a speck of colour at the edge of a letter is not."""
    if not pen.any():
        return False
    ys, xs = np.nonzero(pen)
    return float(np.hypot(xs.max() - xs.min(), ys.max() - ys.min())) > 0.7 * height and len(xs) > 0.1 * height * height


def _text_height(ln: dict) -> float:
    """The height of the letters: the reader's boxes are drawn generously round a line."""
    x0, y0, x1, y1 = _span(ln["box"])
    return min(y1 - y0, 1.9 * (x1 - x0) / max(len(ln["text"]), 1))


def _read_digit(eng, crop: np.ndarray) -> tuple:  # noqa: ANN001
    from . import engine
    try:
        with engine._run_lock:
            got = eng(np.ascontiguousarray(crop), use_det=False, use_cls=False, use_rec=True, text_score=0.0)
        text, score = (got.txts[0].strip(), float(got.scores[0])) if got is not None and got.txts else ("", 0.0)
    except Exception:  # noqa: BLE001 - the reader could not take the crop
        log.debug("the place in front of a line could not be read", exc_info=True)
        return "", 0.0
    if len(text) == 1:
        text = text.replace("l", "1").replace("I", "1").replace("|", "1")
    return text, score


def _alike(cell: np.ndarray, hidden: np.ndarray, pattern: np.ndarray) -> float:
    """How well a digit seen cleanly elsewhere on the slip fits this place, judged only on the
    pixels the pen does not cover, at the best of a few small shifts. 1 is a perfect fit."""
    th, tw = pattern.shape
    best = 0.0
    for dy in range(cell.shape[0] - th + 1):
        for dx in range(cell.shape[1] - tw + 1):
            seen = ~hidden[dy:dy + th, dx:dx + tw]
            if seen.mean() < 0.4:  # a stroke across a narrow 1 hides near half the place: what is left still tells
                continue
            a = cell[dy:dy + th, dx:dx + tw][seen].astype(np.float32)
            b = pattern[seen].astype(np.float32)
            a, b = a - a.mean(), b - b.mean()
            norm = float(np.sqrt((a * a).sum() * (b * b).sum()))
            if norm > 0:
                best = max(best, float((a * b).sum()) / norm)
    return best


def _under_a_pen(eng, img: np.ndarray, gray: np.ndarray, lines: list[dict], rows_at: list, h: float, col: tuple,  # noqa: ANN001
                 like: tuple) -> list[dict]:
    """The rows of a list the reader gave nothing of because a coloured pen line runs through all of them (the
    kitchen crossing a whole dish off, quantity and name): where the rows of the quantity column leave a row's room
    with nothing read in it, and a long coloured stroke and print stand there, the pen is painted out and the row
    read again; only the rest of the row, right of the quantity column (`col`, its left and right): the quantity
    under the pen is told as any crossed one is. Returns the lines read there, each with "under_pen": what was
    under the pen is guessed, and words of the name may be lost or wrong."""
    import cv2

    from . import engine
    H, W = gray.shape
    rows_at = sorted(rows_at)
    if len(rows_at) < 2:
        return []
    steps = [b - a for a, b in zip(rows_at, rows_at[1:]) if b - a > 0.8 * h]
    if not steps:
        return []
    room = max(min(steps), 1.5 * h)  # a row's room: at most the nearest two rows' distance (a crossed row may lie between any two)
    mids = [(_span(ln["box"])[1] + _span(ln["box"])[3]) / 2 for ln in lines]
    # the stretches between the rows of the column, and one row's room above and below them, with nothing read there
    stretches = [(rows_at[0] - room - 0.6 * h, rows_at[0] - 0.6 * h), (rows_at[-1] + 0.6 * h, rows_at[-1] + room + 0.6 * h)]
    stretches += [(a + 0.6 * h, b - 0.6 * h) for a, b in zip(rows_at, rows_at[1:]) if b - a > 1.6 * h]
    places = []
    for lo, hi in stretches:
        y0, y1, x0 = max(int(lo), 0), min(int(hi), H), max(int(col[0] - h), 0)
        if y1 - y0 < 4:
            continue
        printed, pen = _ink(img, gray, (x0, y0, W, y1), like)
        count, parts, stats, _ = cv2.connectedComponentsWithStats(pen.astype(np.uint8), connectivity=8)
        for k in range(1, count):
            if stats[k][2] >= 4 * h and stats[k][3] <= 1.2 * h:  # a long pen line across the row, not a tick or a scrawl
                y = y0 + float(np.nonzero(parts == k)[0].mean())
                near = printed[max(int(y - y0 - 0.6 * h), 0):int(y - y0 + 0.6 * h)]
                if near.sum() >= 0.5 * h * h and not any(abs(m - y) < 0.5 * h for m in mids) and not any(abs(p - y) < h for p in places):
                    places.append(y)  # with print under it, and nothing read there
    out = []
    for y in places:
        ry0, ry1, x0, x1 = max(int(y - 1.1 * h), 0), min(int(y + 1.1 * h), H), min(int(col[1] + 0.3 * h), W - 1), W
        crop = np.ascontiguousarray(img[ry0:ry1, x0:x1])
        # painted out as narrowly as the pen is found: a wider patch takes the middle of the letters with it
        crop = cv2.inpaint(crop, _ink(img, gray, (x0, ry0, x1, ry1), like)[1].astype(np.uint8), 3, cv2.INPAINT_NS)
        try:
            with engine._run_lock:
                got = eng(crop, use_det=True, use_cls=False, use_rec=True, text_score=0.5)
        except Exception:  # noqa: BLE001 - the reader could not take the crop
            log.debug("the row under a pen line could not be read", exc_info=True)
            continue
        if got is None or got.txts is None:
            continue
        for box, text, score in zip(got.boxes, got.txts, got.scores):
            corners = [[round(float(bx) + x0, 1), round(float(by) + ry0, 1)] for bx, by in box]
            if float(score) >= 0.5 and len(text.strip()) >= 2 and abs((_span(corners)[1] + _span(corners)[3]) / 2 - y) < 0.8 * h \
                    and not any(abs((_span(corners)[1] + _span(corners)[3]) / 2 - m) < 0.5 * h for m in mids):
                out.append({"text": text.strip(), "confidence": round(float(score), 4), "box": corners, "under_pen": True})
        log.debug("under a pen line at %d: %s", y, [ln["text"] for ln in out])
    return out


def leading_quantities(img: np.ndarray, lines: list[dict]) -> list[dict]:
    """Put back the quantity that stands alone in front of an item ("1  Siu Mai King") where the
    reader gave only the name, and mark a line "struck" when a coloured pen stroke crosses its
    quantity. Nothing changes unless a quantity column shows: a digit in front of a line under the
    quantity another line was read with, or under the digit in front of another line. A row crossed off
    whole is not looked for here: that is for a page known to be an order slip (slip_rows)."""
    return _read_list(img, lines)[0]


def slip_rows(img: np.ndarray, lines: list[dict]) -> tuple:
    """For a page already known to be an order slip, read by position: (its lines, with the rows read again from
    under a pen line drawn through the whole row added; the heights of the rows of the list where print stands and
    nothing, or only a part of it, was read). `lines` are the reader's, after leading_quantities. A row lost so
    can not be told: the caller fails a check for it, whatever colour the pen was, first and last row too."""
    import cv2
    if img is None or img.ndim != 3 or len(lines) < 2:
        return lines, []
    split, info = _read_list(img, lines, glue=True)
    if info is None:
        return lines, []
    if info["glued"]:  # a quantity run into its name at the column ("2Stir-Fried Vege Sawi"): split, on a slip only
        lines = split
    from . import engine
    eng = engine._engine()
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    more = _under_a_pen(eng, img, gray, lines, info["rows_at"], info["h"], info["col"], info["like"]) if eng is not None else []
    if more:  # read once more with them, for their quantities and strokes; the lines read before stay as they were
        again, _ = _read_list(img, lines + more)
        lines = lines + [ln for ln in again if ln.get("under_pen")]
    return lines, _lost_rows(img, gray, lines, info)


def _lost_rows(img: np.ndarray, gray: np.ndarray, lines: list[dict], info: dict) -> list[float]:
    """Where, by the pitch of the quantity column, a row of the list holds print and the reader gave nothing of it
    (a row crossed off whole, in a pen of any colour), or only a short piece of it; and a row read whose letters a
    long straight line runs through, the middle of them, as a pen of the print's own colour crossing the row off (the
    reader reads such a row whole, a letter or two wrong, and nothing tells the stroke). Looked for in every gap between
    two rows, and above the first quantity and below the last as far as the nearest line read there that is no scrap
    (a few rows' room at most): more than one row may be crossed off there. The print is told by its upright strokes,
    so a pen line drawn across, a ruled line or a row of dashes is no print."""
    import cv2
    H, W = gray.shape
    rows_at, h, col = sorted(info["rows_at"]), info["h"], info["col"]
    steps = [b - a for a, b in zip(rows_at, rows_at[1:]) if b - a > 0.8 * h]
    room = max(min(steps) if steps else 2.5 * h, 1.5 * h)
    # the list ends at the nearest line read above its first quantity and below its last that holds a word ("Date:
    # ...", "END"); a scrap the reader made of a pen line ("J", "WI") is no end
    worded = [(_span(ln["box"])[1] + _span(ln["box"])[3]) / 2 for ln in lines
              if len(re.findall(r"[^\W_]", ln["text"])) >= 3 and not ln.get("under_pen")]
    above = max([m for m in worded if m < rows_at[0] - 0.6 * h], default=-1e9)
    below = min([m for m in worded if m > rows_at[-1] + 0.6 * h], default=1e9)
    first, last = max(rows_at[0] - 3.5 * room, above + h), min(rows_at[-1] + 3.5 * room, below - h)
    x0 = max(int(col[0] - h), 0)
    top, foot = max(int(min(first, rows_at[0]) - 1.5 * h), 0), min(int(max(last, rows_at[-1]) + 1.5 * h), H)
    if foot - top < h or W - x0 < 4 * h:
        return []
    printed, pen = _ink(img, gray, (x0, top, W, foot), tuple(int(v) for v in info["like"]))  # a coloured pen is no print
    across = cv2.morphologyEx(printed.astype(np.uint8), cv2.MORPH_OPEN, np.ones((1, max(int(2 * h), 3)), np.uint8))
    pen_across = cv2.morphologyEx(pen.astype(np.uint8), cv2.MORPH_OPEN, np.ones((1, max(int(2 * h), 3)), np.uint8))
    upright = printed & ~(cv2.dilate(across, np.ones((5, 1), np.uint8)) > 0)  # long lines across taken out
    # what was read, a scrap ("WI") too, with how many letters it holds
    read = [(_span(ln["box"]), _text_height(ln), len(ln["text"].strip())) for ln in lines if ln["text"].strip()]

    def lettered(y: float) -> np.ndarray:  # the columns where upright strokes of letters stand in a row centred at y
        band = upright[max(int(y - 0.5 * h) - top, 0):max(int(y + 0.5 * h) - top, 0)]
        return band.sum(axis=0) >= max(0.2 * h, 3) if band.size else np.zeros(upright.shape[1], bool)  # a pen through it takes some

    def unread(y: float) -> int:
        """How many columns of print in the row centred at y no line read there accounts for. A line covers the
        print under its box, unless its box holds far more print than its letters can make (the reader found the
        whole row and read "awi" of it): then it accounts for as much print as its letters make, and no more."""
        print_at, covered, credit = lettered(y), np.zeros(upright.shape[1], bool), 0.0
        for (sx0, sy0, sx1, sy1), th, letters in read:
            if abs((sy0 + sy1) / 2 - y) >= 0.5 * (th + h):
                continue
            grow = 0.5 * h if letters >= 3 else 0.0  # a scrap of a letter or two covers its own box, no more
            box = slice(max(int(sx0 - grow) - x0, 0), max(int(sx1 + grow) - x0, 0))
            if print_at[box].sum() <= 0.7 * h * letters + 2 * h:
                covered[box] = True
            else:
                credit += 0.7 * h * letters
        return int((print_at & ~covered).sum() - credit)

    stretches = [(first, rows_at[0] - h), (rows_at[-1] + h, last)]
    stretches += [(a + h, b - h) for a, b in zip(rows_at, rows_at[1:]) if b - a > 1.6 * h]
    lost: list = []
    for lo, hi in stretches:
        taken: list = []
        while True:  # a gap may hold more than one row
            ys = [y for y in np.arange(max(lo, top + 0.5 * h), min(hi, foot - 0.5 * h) + 1, 2.0)
                  if not any(abs(y - t) < 0.7 * room for t in taken)]
            if not ys:
                break
            # the print there that no line read stands over: a scrap the reader made of a crossed row covers little
            score, y = max((unread(y), y) for y in ys)
            if score < 2 * h:
                break
            taken.append(y)
            lost.append(round(float(y), 1))
    for y in rows_at:  # a row read in part: a word or more of print beyond what was read
        if unread(y) >= 3 * h and not any(abs(y - t) < 0.7 * room for t in lost):
            lost.append(round(float(y), 1))
    dashes = re.compile(r"[-_=.~*]{3}")
    for y in rows_at:  # a long line across the letters of a row read: its name was read through a pen
        if any(abs(y - t) < 0.7 * room for t in lost):
            continue
        # of the print's colour, across the middle of the letters, where a row of dashes or dots read as such is none;
        # of a pen's colour, anywhere on the letters (a ruled line of a form is the print's colour)
        dashed = any(dashes.search(ln["text"]) for ln in lines if abs((_span(ln["box"])[1] + _span(ln["box"])[3]) / 2 - y) < 0.6 * h)
        for mask, half in (((None if dashed else across), 0.3), (pen_across, 0.4)):
            band = mask[max(int(y - half * h) - top, 0):max(int(y + half * h) - top, 0)] if mask is not None else np.zeros((0, 0))
            if not band.size:
                continue
            run = band.any(axis=0)
            if run.sum() >= 3 * h and (run & lettered(y)[:run.size]).sum() >= 0.5 * h:
                lost.append(round(float(y), 1))
                break
    if lost:
        log.debug("rows of the list with print and nothing read, or a line through them: %s", lost)
    return sorted(lost)


def _read_list(img: np.ndarray, lines: list[dict], glue: bool = False) -> tuple:
    """leading_quantities, and where a quantity column was found, what is known of it: the heights of its rows
    ("rows_at"), the height of its letters ("h"), its left and right ("col") and where the print of its widest line
    stands ("like", for the print's colour), and whether a quantity run into its name was split ("glued"); None
    where no column was found. `glue`: a line that begins at the column with one digit run into the name is split
    there, on a page known to be an order slip only: on any other paper "3M Scotch Tape" or "2x Teh Tarik" stays."""
    import cv2

    from . import engine
    if len(lines) < 2 or img.ndim != 3:
        return lines, None
    eng = engine._engine()
    if eng is None:
        return lines, None
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    H, W = gray.shape
    spans = [_span(ln["box"]) for ln in lines]
    heights = [_text_height(ln) for ln in lines]
    mids = [(sp[1] + sp[3]) / 2 for sp in spans]

    def bare(i: int) -> bool:  # a line that may have lost its quantity
        ln = lines[i]
        return heights[i] >= 8 and len(ln["text"]) >= 3 and not ln["text"][0].isdigit() and not ln.get("script")

    def text_of(i: int) -> tuple:  # where the line's own print is, for its colour
        return spans[i][0], mids[i] - 0.5 * heights[i], spans[i][2], mids[i] + 0.5 * heights[i]

    # a pen stroke the reader read as a sign of a letter or two ("ー", "/"): it holds no place where a quantity would stand
    scraps = {i for i, ln in enumerate(lines) if len(ln["text"].strip()) <= 2 and not re.search(r"[A-Za-z0-9]", ln["text"])}
    scraps_at: dict = {}  # line number -> the scraps standing where its quantity is

    # 1. a digit standing clear in front of a line
    found: dict = {}  # line number -> (digit, score, left, right)
    for i, (x0, y0, x1, y1) in enumerate(spans):
        if not bare(i):
            continue
        h, mid = heights[i], mids[i]
        wx0, wx1 = int(max(x0 - REACH * h, 0)), int(x0 - 0.1 * h)
        wy0, wy1 = int(max(mid - 0.6 * h, 0)), int(min(mid + 0.6 * h, H))
        if wx1 - wx0 < 0.5 * h:
            continue
        if any(j != i and j not in scraps and sx1 > wx0 + 0.3 * h and sx0 < wx1 and abs(mids[j] - mid) < 0.5 * h
               for j, (sx0, _, sx1, _) in enumerate(spans)):
            continue  # something was read there already
        # the paper may end inside the window: stop where the table or the board behind it begins
        solid = (gray[wy0:wy1, wx0:wx1] < 110).mean(axis=0) > 0.6
        if solid.any():
            wx0 += int(np.nonzero(solid)[0][-1]) + 3
            if wx1 - wx0 < 0.5 * h:
                continue
        printed, _ = _ink(img, gray, (wx0, wy0, wx1, wy1), text_of(i))
        count, _, stats, _ = cv2.connectedComponentsWithStats(printed.astype(np.uint8), connectivity=8)
        # as tall as a letter and no taller: a ruled line of a form runs on past the top and bottom
        digits = [(int(st[0]), int(st[1]), int(st[2]), int(st[3])) for st in stats[1:count]
                  if 0.5 * h <= st[3] <= 1.05 * h and st[2] <= 0.9 * h and st[1] > 0 and st[1] + st[3] < printed.shape[0]]
        if not digits:
            continue
        bx, by, bw, bh = max(digits, key=lambda d: d[0])  # the one nearest the line
        pad = int(0.25 * h)
        cx0, cx1 = max(wx0 + bx - pad, 0), min(wx0 + bx + bw + pad, W)
        cy0, cy1 = max(wy0 + by - pad, 0), min(wy0 + by + bh + pad, H)
        _, pen = _ink(img, gray, (cx0, cy0, cx1, cy1), text_of(i))
        on_digit = pen[by + pad // 2:by + bh + pad, bx - (cx0 - wx0):bx - (cx0 - wx0) + bw + 2 * pad] if cy0 == wy0 + by - pad else pen
        if on_digit.sum() > 0.08 * bw * bh:
            continue  # a pen is over it: step 2 reads it against the clean digits
        crop = img[cy0:cy1, cx0:cx1]
        if pen.any():  # the end of a stroke beside it: painted out before reading
            crop = cv2.inpaint(crop, cv2.dilate(pen.astype(np.uint8), np.ones((5, 5), np.uint8)), 3, cv2.INPAINT_TELEA)
        text, score = _read_digit(eng, crop)
        log.debug("in front of %r: %r at %.2f", lines[i]["text"][:20], text, score)
        if _QUANTITY.match(text) and score >= SURE:
            found[i] = (text, score, wx0 + bx, wx0 + bx + bw)
    # a quantity column: the digits of at least two lines under each other, or under the quantity
    # that another line was read with ("2 Filtered Water")
    anchors = {}  # line number -> (digit, left, right) of a one-digit quantity the reader got itself
    told = {}     # line number -> the line whose text holds that quantity: its own, or a piece read apart
    glued: set = set()  # lines whose quantity was read run into the name: the space is put back
    for i, ln in enumerate(lines):
        m = _STARTS_WITH_QUANTITY.match(ln["text"])
        if m and heights[i] >= 8:
            wide = (spans[i][2] - spans[i][0]) / max(len(ln["text"]), 1)
            anchors[i] = (m.group(1), spans[i][0], spans[i][0] + wide * len(m.group(1)) + 0.25 * wide)
            told[i] = i
    for j, ln in enumerate(lines):  # a quantity read as a piece of its own: it belongs to the line at its right
        if _QUANTITY.match(ln["text"].strip()):
            beside = [i for i in range(len(lines)) if i != j and bare(i) and spans[i][0] >= spans[j][2] - 2
                      and spans[i][0] - spans[j][2] < REACH * heights[i] and abs(mids[i] - mids[j]) < 0.6 * heights[i]]
            if beside:
                i = min(beside, key=lambda k: spans[k][0])
                anchors[i] = (ln["text"].strip(), spans[j][0], spans[j][2])
                told[i] = j

    def centre(i: int) -> float:
        return (found[i][2] + found[i][3]) / 2
    keep = {i for i in found
            if any(j != i and abs(centre(j) - centre(i)) < COLUMN * heights[i] for j in found)
            or any(abs((a[1] + a[2]) / 2 - centre(i)) < COLUMN * heights[i] for a in anchors.values())}
    found = {i: f for i, f in found.items() if i in keep}
    struck: set = set()
    again: dict = {}  # line number -> (digit, how well it fits) of a quantity the reader got through a pen stroke, read again
    crossed: dict = {}  # line number -> (the place of its quantity, where the pen is there) of a quantity under a stroke
    unsure: set = set()  # lines whose quantity a stroke hides and the clean digits of the slip do not tell
    if found or len(anchors) >= 2:
        # 2. the column is known now: look at its place in front of every other line. A digit with a
        # pen stroke over it is compared with the digits seen cleanly on this slip.
        lefts = [f[2] for f in found.values()] + [a[1] for a in anchors.values()]
        rights = [f[3] for f in found.values()] + [a[2] for a in anchors.values()]
        col0, col1 = float(np.median(lefts)), float(np.median(rights))
        # a line that begins at the column with one digit run into the name ("2Stir-Fried Vege Sawi"): that digit is
        # its quantity, as where the reader gave the space. Only one digit, and only at the column: "7UP" standing
        # where the names begin is a name, and "17UP" is no quantity this can tell
        for i, ln in enumerate(lines if glue else []):
            m = _GLUED.match(ln["text"])
            if m and i not in anchors and heights[i] >= 8 and abs(spans[i][0] - col0) < 0.6 * heights[i]:
                wide = (spans[i][2] - spans[i][0]) / max(len(ln["text"]), 1)
                anchors[i], told[i] = (m.group(1), spans[i][0], spans[i][0] + 1.25 * wide), i
                glued.add(i)
        patterns = []  # (digit, picture of it, the line it stands in front of)
        for i, (digit, _, left, right) in found.items():
            patterns.append((digit, gray[int(mids[i] - 0.5 * heights[i]):int(mids[i] + 0.5 * heights[i]), int(left) - 2:int(right) + 2], i))
        for i, (digit, left, right) in anchors.items():
            if len(digit) == 1:
                patterns.append((digit, gray[int(mids[i] - 0.5 * heights[i]):int(mids[i] + 0.5 * heights[i]), int(left):int(right)], i))

        def best_fit(i: int, box: tuple, pen_of) -> Optional[tuple]:  # noqa: ANN001
            """(digit, how well) of the clean digit of this slip the place fits best, judged on what the pen leaves
            seen, and only where it fits clearly better than any other digit; None otherwise. A digit that a pen
            crosses itself is no pattern: what the reader made of it is what is in doubt."""
            # a little room above and below: the line's box need not sit where its quantity does, and a digit that
            # fits only half in view fits a wrong digit as well as its own
            grow = int(0.25 * heights[i])
            cx0, cy0, cx1, cy1 = box[0], max(box[1] - grow, 0), box[2], min(box[3] + grow, H)
            hidden = cv2.dilate(pen_of((cx0, cy0, cx1, cy1)).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
            fits = sorted(((_alike(gray[cy0:cy1, cx0:cx1], hidden, pat), digit) for digit, pat, at in patterns
                           if at != i and at not in struck and pat.size and pat.shape[0] <= cy1 - cy0 and pat.shape[1] <= cx1 - cx0), reverse=True)
            log.debug("at the quantity column of %r: %s", lines[i]["text"][:20], [(d, round(f, 2)) for f, d in fits])
            others = [f for f, d in fits if d != fits[0][1]]
            if fits and fits[0][0] >= ALIKE and (not others or fits[1][1] == fits[0][1] or fits[0][0] - max(others) >= 0.04):
                return fits[0][1], round(fits[0][0], 4)
            return None

        def read_through(box: tuple, pen_of) -> str:  # noqa: ANN001
            """What the reader makes of a crossed place with the pen painted out of it."""
            x0, y0, x1, y1 = box
            crop = np.ascontiguousarray(img[y0:y1, x0:x1])
            pen = pen_of(box)
            if pen.shape == crop.shape[:2] and pen.any():
                crop = cv2.inpaint(crop, cv2.dilate(pen.astype(np.uint8), np.ones((3, 3), np.uint8)), 3, cv2.INPAINT_TELEA)
            text, score = _read_digit(eng, crop)
            return text if _QUANTITY.match(text) and score >= SURE else ""

        def tell(i: int, box: tuple, pen_of, given: Optional[str]) -> Optional[tuple]:  # noqa: ANN001
            """(digit, how well) of a place a pen crosses, or None where the slip does not tell it. The best fit
            among the clean digits of the slip is taken only where two different digits stand clean, the digit the
            reader gave through the stroke (if any) is one of them, and either the reader's own digit through the
            stroke (the one it gave, or the place read again with the pen painted out) is that digit, or it fits so
            well that no other digit could (ALONE): a crossed digit printed clean nowhere else on the slip fits the
            nearest clean one well, but never as well as that one's own print."""
            clean = {d for d, _, at in patterns if at != i and at not in struck}
            if len(clean) < 2 or (given is not None and given not in clean):
                return None
            fit = best_fit(i, box, pen_of)
            if fit is None or fit[1] >= ALONE:
                return fit
            seen = given if given is not None else read_through(box, pen_of)
            log.debug("at the quantity column of %r the reader gives %r through the stroke", lines[i]["text"][:20], seen)
            return fit if seen == fit[0] else None

        # only beside the list: within a few rows of a line whose quantity is known, working outwards
        known = [mids[i] for i in list(found) + list(anchors)]
        order = sorted(range(len(lines)), key=lambda i: mids[i])
        for i in order + order[::-1]:
            h, mid = heights[i], mids[i]
            if not any(abs(mid - k) <= NEAR_ROWS * h for k in known):
                continue
            if i in found or not (bare(i) or i in anchors) or (i not in anchors and spans[i][0] < col1) \
                    or _QUANTITY.match(lines[i]["text"].strip()):
                continue
            if i not in anchors and any(j != i and j not in scraps and col1 <= sx0 < spans[i][0] and abs(mids[j] - mid) < 0.6 * h
                                        for j, (sx0, _, sx1, _) in enumerate(spans)):
                continue  # a later piece of a row ("Sawi" after "Stir-Fried Vege"): the column's quantity is the first piece's
            cx0, cx1 = int(max(col0 - 0.35 * h, 0)), int(min(col1 + 0.35 * h, spans[i][0] if i not in anchors else W))
            cy0, cy1 = int(max(mid - 0.65 * h, 0)), int(min(mid + 0.65 * h, H))
            if cx1 - cx0 < 4 or cy1 - cy0 < 4:
                continue
            reach = int(0.4 * h)
            wide = (max(cx0 - reach, 0), max(cy0 - reach, 0), min(cx1 + reach, W), min(cy1 + reach, H))
            # a stroke through the quantity: long, and on the digit itself, not passing beside it
            core = (int(col0), int(mid - 0.45 * h), int(col1) + 1, int(mid + 0.45 * h))
            reach2 = int(1.2 * h)  # a dark pen is known by its length: look further out for it
            far = (max(cx0 - reach2, 0), max(cy0 - reach2, 0), min(cx1 + reach2, W), min(cy1 + reach2, H))
            line = _slanted_line(gray, far, h)

            # coloured ink, or a long slanted line of any colour; kept for later, so it holds this row's own
            def pen_in(box: tuple, line: np.ndarray = line, far: tuple = far, i: int = i) -> np.ndarray:
                part = line[box[1] - far[1]:box[3] - far[1], box[0] - far[0]:box[2] - far[0]]
                coloured = _ink(img, gray, box, text_of(i))[1]
                return coloured | part if part.shape == coloured.shape else coloured
            dark_pen = line.any() and (i not in anchors or len(anchors[i][0]) <= 2)  # "205 River Ridge" is no quantity
            if pen_in(core).sum() >= 0.03 * h * h and (_is_stroke(_ink(img, gray, wide, text_of(i))[1], h) or dark_pen):
                struck.add(i)
            if i in anchors:
                if i in struck and len(anchors[i][0]) == 1:
                    crossed[i] = ((cx0, cy0, cx1, cy1), pen_in)  # read through the stroke: told below, once every stroke is known
                continue
            over = [j for j in scraps if spans[j][2] > col0 and spans[j][0] < col1 and abs(mids[j] - mid) < 0.6 * h]
            if over:
                scraps_at[i] = over  # the stroke itself read as a sign: no text that holds the place
            if any(j != i and j not in scraps and sx1 > col0 and sx0 < col1 and abs(mids[j] - mid) < 0.6 * h
                   for j, (sx0, _, sx1, _) in enumerate(spans)):
                if not any(j != i and sx1 > col0 and sx0 < col1 and abs(mids[j] - mid) < 0.6 * h and _QUANTITY.match(lines[j]["text"])
                           for j, (sx0, _, sx1, _) in enumerate(spans)):
                    struck.discard(i)  # other text stands there ("Date" before ": 25/11/2026"), not a quantity
                continue
            printed = _ink(img, gray, (cx0, cy0, cx1, cy1), text_of(i))[0]
            pen = pen_in((cx0, cy0, cx1, cy1))
            if printed.sum() + pen.sum() < 0.05 * h * h:
                continue  # nothing stands there
            if i not in struck and not _is_stroke(pen, 0.6 * h):
                continue  # no pen over it: a digit standing clear was read in step 1, or it is not a digit
            if i in struck:
                crossed[i] = ((cx0, cy0, cx1, cy1), pen_in)
                known.append(mid)  # a crossed quantity in the column: the list goes on here
                continue
            fit = tell(i, (cx0, cy0, cx1, cy1), pen_in, None)
            if fit:
                found[i] = (fit[0], fit[1], col0, col1)
            else:
                unsure.add(i)  # a pen over a place of the column, and the slip does not tell what stands under it
            known.append(mid)
        # A digit under a stroke, whether the reader gave it or not, is told only by the digits printed clean on the
        # same slip, and only where they leave no doubt (tell). Otherwise the quantity is not told: the line says so.
        for i, (box, pen_of) in crossed.items():
            given = anchors[i][0] if i in anchors else None
            fit = tell(i, box, pen_of, given)
            if fit is None:
                unsure.add(i)
            elif given is None:
                found[i] = (fit[0], fit[1], col0, col1)
            elif fit[0] != given:
                again[i] = fit
        listed = set(found) | set(anchors) | set(crossed)
        widest = max(set(found) | set(anchors), key=lambda i: spans[i][2] - spans[i][0])  # its print's colour is the list's
        info = {"rows_at": [mids[i] for i in listed], "h": float(np.median([heights[i] for i in listed])), "col": (col0, col1),
                "like": text_of(widest), "glued": bool(glued)}
    else:
        info = None
    gone = {j for i, over in scraps_at.items() if i in found or i in struck or i in unsure for j in over}
    out = []
    for i, ln in enumerate(lines):
        if i in gone:
            out.append(None)  # the stroke read as a sign: its row has its quantity or its stroke now
            continue
        if i in glued:
            ln = {**ln, "text": ln["text"][0] + " " + ln["text"][1:]}
        if i in found:
            digit, score, left, _ = found[i]
            ln = {**ln, "text": digit + " " + ln["text"], "confidence": round(min(ln["confidence"], score), 4),
                  "box": [[float(left), ln["box"][0][1]], ln["box"][1], ln["box"][2], [float(left), ln["box"][3][1]]]}
        if i in struck and (i in found or i in anchors or i in unsure):  # a stroke through a quantity, not colour beside a heading
            ln = {**ln, "struck": True}
        if i in unsure:
            ln = {**ln, "quantity_unsure": True}
        out.append(ln)
    for i in unsure:  # a quantity read as a piece of its own says so too
        if told.get(i, i) != i:
            out[told[i]] = {**out[told[i]], "struck": True, "quantity_unsure": True}
    for i, (digit, score) in again.items():  # the quantity read again goes where the reader had put it
        j = told[i]
        text = digit + out[j]["text"].lstrip()[len(anchors[i][0]):] if j == i else digit
        out[j] = {**out[j], "text": text, "confidence": round(min(out[j]["confidence"], score), 4)}
    return [ln for ln in out if ln is not None], info


def brackets(img: np.ndarray, lines: list[dict]) -> list[dict]:
    """The [ ] printed at the end of the rows of a list, top to bottom, and whether something is
    written inside each. The reader does not see them as text."""
    import cv2
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    H, W = gray.shape
    heights = sorted(_span(ln["box"])[3] - _span(ln["box"])[1] for ln in lines)
    if not heights:
        return []
    h = heights[len(heights) // 2]
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    count, pieces, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    # a square bracket: a tall, narrow piece of ink about as high as a line of text, with a straight upright stroke
    # (a round bracket has none: "(PEDAS)" printed at the end of a row is no box to tick)
    sides = []
    for k in range(1, count):
        x, y, bw, bh, area = (int(v) for v in stats[k])
        if 0.6 * h <= bh <= 1.6 * h and 0.08 * h <= bw <= 0.45 * bh and area >= 0.25 * bw * bh \
                and not any(sx0 + 0.3 * h <= x and x + bw <= sx1 - 0.3 * h and sy0 - 2 <= y + bh / 2 <= sy1 + 2
                            for sx0, sy0, sx1, sy1 in (_span(ln["box"]) for ln in lines if len(ln["text"]) > 3)) \
                and float((pieces[y:y + bh, x:x + bw] == k).mean(axis=0).max()) >= 0.65:
            sides.append((x, y, bw, bh))
    # a word read between two brackets is a word in brackets ("[PEDAS]"), whatever a pen's mark there was read as
    words = [_span(ln["box"]) for ln in lines if len(re.sub(r"[^A-Za-z0-9]", "", ln["text"])) >= 3]
    sides.sort(key=lambda s: (s[1], s[0]))
    out, used = [], set()
    for a, (x, y, bw, bh) in enumerate(sides):
        if a in used:
            continue
        for b, (x2, y2, bw2, bh2) in enumerate(sides):
            if b in used or b == a or not (0.8 * h < x2 - x < 5 * h and abs(y2 - y) < 0.3 * h and abs(bh2 - bh) < 0.3 * h):
                continue
            if any(x + bw <= (wx0 + wx1) / 2 <= x2 and y <= (wy0 + wy1) / 2 <= y + bh for wx0, wy0, wx1, wy1 in words):
                continue
            used.update((a, b))
            inside = ink[y + int(0.1 * bh):y + int(0.9 * bh), x + bw + 2:x2 - 2]
            filled = float(inside.mean() / 255) if inside.size else 0.0
            out.append({"box": [[x, y], [x2 + bw2, y], [x2 + bw2, y + bh], [x, y + bh]], "checked": filled > 0.05,
                        "fill": round(filled, 3), "kind": "brackets"})
            break
    if len(out) < 2:
        return []  # one pair alone is as likely a bracketed word
    middle = sorted((b["box"][0][0] + b["box"][1][0]) / 2 for b in out)[len(out) // 2]
    out = [b for b in out if abs((b["box"][0][0] + b["box"][1][0]) / 2 - middle) < 2 * h]  # one column of them
    # The row each stands at the end of. On a curled slip the column of [ ] sits a little higher or
    # lower than the rows of text, by the same amount all the way down: find that shift first.
    rows = [((sp[1] + sp[3]) / 2, ln["text"], sp) for ln, sp in ((ln, _span(ln["box"])) for ln in lines)
            if sp[0] < out[0]["box"][0][0] and len(ln["text"].strip()) > 2]
    ats = [(b["box"][0][1] + b["box"][2][1]) / 2 for b in out]
    shifts = [mid - at for at in ats for mid, _, _ in rows if abs(mid - at) < 0.9 * h] or [0.0]
    shift = min(shifts, key=lambda d: sum(min((abs(mid - at - d) for mid, _, _ in rows), default=h) for at in ats))
    for b, at in zip(out, ats):
        near = sorted(((abs(mid - at - shift), text, sp) for mid, text, sp in rows), key=lambda r: r[0])
        beside = max((r for r in near if r[0] < near[0][0] + 0.25 * h), key=lambda r: len(r[1])) if near and near[0][0] < 0.6 * h else None
        b["label"], b["row"] = (beside[1], list(beside[2])) if beside else (None, None)  # the line it stands beside, and where
    return out


def _middle_at(box: list, x: float) -> float:
    """How high the middle of a line stands at `x`, along the line as the reader's box of four corners slopes
    (top left, top right, bottom right, bottom left); the middle of its height where the box does not say."""
    if len(box) != 4:
        return (_span(box)[1] + _span(box)[3]) / 2
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = box
    lx, ly, rx, ry = (x0 + x3) / 2, (y0 + y3) / 2, (x1 + x2) / 2, (y1 + y2) / 2
    if rx - lx < 1:
        return (_span(box)[1] + _span(box)[3]) / 2
    return ly + (ry - ly) * (x - lx) / (rx - lx)


def boxes(img: np.ndarray, lines: list[dict]) -> list[dict]:
    """The small squares printed at the end of the rows of a list for a hand to tick, top to bottom, and whether
    something is drawn in each; each with the place of the line it stands beside ("row"). A square is found by
    its outline, or by its inside where a pen ran over the outline. Where the pen left neither whole, the place
    the column of squares gives for the row is looked at directly. One square alone counts only where it ends
    its row, as the square of a slip with one item does."""
    import cv2

    from . import marks
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    H, W = gray.shape
    if img.ndim != 3:
        return []
    inked = marks.ink_of(gray)
    # a square photographed a little from one side is narrower than it is high
    found = [b for b in marks.squares(img, lines, ratio=(0.65, 1.5), ink=inked) if b.get("label")]
    if not found:
        return []

    def place(b: dict) -> tuple:  # left, top, right, bottom
        return b["box"][0][0], b["box"][0][1], b["box"][2][0], b["box"][2][1]

    def kept() -> list:
        return [b for b in found if abs((place(b)[0] + place(b)[2]) / 2 - middle) < 1.5 * wide
                and 0.7 * wide <= place(b)[2] - place(b)[0] <= 1.4 * wide and 0.7 * high <= place(b)[3] - place(b)[1] <= 1.4 * high]

    wide = float(np.median([place(b)[2] - place(b)[0] for b in found]))
    high = float(np.median([place(b)[3] - place(b)[1] for b in found]))
    middle = float(np.median([(place(b)[0] + place(b)[2]) / 2 for b in found]))
    found = kept()
    if not found:
        return []
    spans = [(_span(ln["box"]), ln["text"]) for ln in lines if len(ln["text"].strip()) > 2]
    # How high each line stands where the column of squares is. On a picture read as it lies, not levelled, a line
    # slopes: a long name's middle stands a row away from where it meets its square at a slant of four degrees.
    level = {(_span(ln["box"]), ln["text"]): _middle_at(ln["box"], middle) for ln in lines if len(ln["text"].strip()) > 2}

    def y_of(row: tuple) -> float:
        return level.get(row, (row[0][1] + row[0][3]) / 2)
    # the squares end their rows or begin them: the print stands at one side of the column
    at_left = [(sp, text) for sp, text in spans if sp[2] < middle - 0.5 * wide]
    at_right = [(sp, text) for sp, text in spans if sp[0] > middle + 0.5 * wide]
    tops, feet = min(place(b)[1] for b in found) - high, max(place(b)[3] for b in found) + high
    rows = max(at_left, at_right, key=lambda side: sum(1 for r in side if tops <= y_of(r) <= feet))
    if len(found) == 1:  # one square is no column: it counts where nothing but its row stands beside it
        x0, y0, x1, y1 = place(found[0])
        beside = [sp for sp, _ in spans if abs((sp[1] + sp[3]) / 2 - (y0 + y1) / 2) < 0.8 * high]
        if not beside or not any(0.5 * high <= sp[3] - sp[1] <= 2.5 * high for sp in beside) \
                or not (all(sp[2] <= x0 for sp in beside) or all(sp[0] >= x1 for sp in beside)):
            return []
    # where the column stands at each height (a slip photographed at a slant: it drifts steadily down the page),
    # and how far above or below the middle of its row a square sits
    ys = np.array([(place(b)[1] + place(b)[3]) / 2 for b in found])
    xs = np.array([(place(b)[0] + place(b)[2]) / 2 for b in found])
    drift = np.polyfit(ys, xs, 1) if len(found) >= 3 and float(np.ptp(ys)) > 3 * high else np.array([0.0, float(np.median(xs))])
    offsets = [min((y_of(r) - y for r in rows), key=abs, default=0.0) for y in ys]
    offset = float(np.median(offsets)) if offsets else 0.0
    ink = inked > 0

    def row_of(at: float) -> Optional[tuple]:  # the row a square stands beside: the nearest by height, not by reach
        near = min(rows, key=lambda r: abs(y_of(r) - at - offset), default=None)
        return near if near is not None and abs(y_of(near) - at - offset) < 0.8 * high else None

    def touched(x0: float, y0: float, x1: float, y1: float, like: tuple) -> bool:
        """Whether a stroke in a pen of another colour than the print touches the square's outline from outside and
        runs on from it as a tick does. On a soft photo such a stroke and the outline no longer make one piece of
        ink, and the ink round a square is no help either: the colour still tells."""
        r = int(0.8 * min(wide, high))
        bx0, by0, bx1, by1 = max(int(x0) - r, 0), max(int(y0) - r, 0), min(int(x1) + r + 1, W), min(int(y1) + r + 1, H)
        pen = _ink(img, gray, (bx0, by0, bx1, by1), tuple(int(v) for v in like))[1]
        if not pen.any():
            return False
        count, parts, _, _ = cv2.connectedComponentsWithStats(pen.astype(np.uint8), connectivity=8)
        for k in range(1, count):
            ys, xs = np.nonzero(parts == k)
            xs, ys = xs + bx0, ys + by0
            out_x = np.maximum(np.maximum(x0 - xs, xs - x1), 0)  # how far each pixel stands outside the square
            out_y = np.maximum(np.maximum(y0 - ys, ys - y1), 0)
            outside = np.maximum(out_x, out_y)
            if outside.min() <= 4 and outside.max() >= 0.3 * min(wide, high) and len(xs) >= 0.15 * min(wide, high) ** 2:
                return True  # it reaches the outline (or comes inside) and runs on out from it
        return False

    out = []
    for b in found:
        x0, y0, x1, y1 = place(b)
        row = row_of((y0 + y1) / 2)
        # a pen that only touches the outline leaves the inside clean; the ink then reaches past the square as far
        # as a stroke of a pen does, and no further (a ruled line that touches a square runs on across the page)
        ix0, iy0, ix1, iy1 = b["ink"]
        print_side = rows is at_left  # the row's own print may run into its square: ink reaching that way says nothing
        reach = max(0 if print_side else x0 - ix0, ix1 - x1 if print_side else 0, y0 - iy0, iy1 - y1)
        pen = 0.3 * min(wide, high) <= reach - 4 <= 2.5 * max(wide, high) or (row is not None and touched(x0, y0, x1, y1, row[0]))
        out.append({"box": b["box"], "checked": bool(b["checked"] or pen), "fill": b["fill"], "label": row[1] if row else None,
                    "row": list(row[0]) if row else None, "kind": "box"})
    w2, h2 = int(round(wide / 2)), int(round(high / 2))
    words = [sp for sp, _ in spans]
    for sp, text in rows:
        mid = y_of((sp, text)) - offset  # where this row's square would sit
        if any(abs((place(b)[1] + place(b)[3]) / 2 - mid) < 0.8 * high for b in out) or not (tops - 8 * high <= mid <= feet + 8 * high):
            continue  # this row's square is found already, or the row stands far from the list
        cx = float(np.polyval(drift, mid))
        if any(wx0 <= cx <= wx1 and wy0 <= mid <= wy1 for wx0, wy0, wx1, wy1 in words):
            continue  # print stands there ("Guest # 2" at the right of its row), not a square

        def sides(dx: int, dy: int) -> tuple:  # the square laid at this place, a little to one side: how much of each side of its outline is there
            x0, y0, x1, y1 = int(cx) + dx - w2, int(mid) + dy - h2, int(cx) + dx + w2, int(mid) + dy + h2
            if x0 < 3 or y0 < 3 or x1 >= W - 3 or y1 >= H - 3:
                return 0.0, (x0, y0, x1, y1)
            edges = (ink[y0 - 2:y0 + 3, x0:x1].any(axis=0), ink[y1 - 2:y1 + 3, x0:x1].any(axis=0),
                     ink[y0:y1, x0 - 2:x0 + 3].any(axis=1), ink[y0:y1, x1 - 2:x1 + 3].any(axis=1))
            return min(float(e.mean()) for e in edges), (x0, y0, x1, y1)
        outline, (x0, y0, x1, y1) = max((sides(dx, dy) for dx in (0, -3, 3, -6, 6) for dy in (0, -3, 3, -6, 6)), key=lambda s: s[0])
        if outline < 0.7:
            continue  # no square stands beside this row (a remark under an item, a line that is no item): all four sides make one
        reach = int(0.45 * min(wide, high))
        about = ink[max(y0 - reach, 0):y1 + reach, max(x0 - reach, 0):min(x1 + reach, W)]
        pad = max(2, int(0.22 * min(wide, high)))
        inside = ink[y0 + pad:y1 - pad, x0 + pad:x1 - pad]
        filled = float(inside.mean()) if inside.size else 0.0
        beyond = float(about.sum()) - float(ink[max(y0 - 4, 0):y1 + 5, max(x0 - 4, 0):x1 + 5].sum())  # ink outside the square and its outline
        out.append({"box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                    "checked": filled > 0.06 or beyond > 0.12 * wide * high or touched(x0, y0, x1, y1, sp),
                    "fill": round(filled, 3), "label": text, "row": list(sp), "kind": "box"})
    return sorted(out, key=lambda b: b["box"][0][1])


def without_bracket_scraps(img: np.ndarray, lines: list[dict]) -> list[dict]:
    """The reader sometimes takes a printed [ or ] for a letter ("L", "1"). Where a column of [ ]
    is found, the short lines read from its ink are dropped."""
    short = [ln for ln in lines if len(ln["text"].strip()) <= 2]
    if len(short) < 2:
        return lines
    boxes = [(_span(b["box"])) for b in brackets(img, lines)]
    if not boxes:
        return lines

    def scrap(ln: dict) -> bool:
        x0, y0, x1, y1 = _span(ln["box"])
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        return len(ln["text"].strip()) <= 2 and any(bx0 - 4 <= cx <= bx1 + 4 and by0 - 4 <= cy <= by1 + 4 for bx0, by0, bx1, by1 in boxes)
    return [ln for ln in lines if not scrap(ln)]
