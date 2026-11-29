"""Tick boxes and ink stamps on a page. Experimental: found by shape and colour, not by a trained
model, and tried only on made-up pages. Treat what it reports as a pointer for a person to check."""
from __future__ import annotations

from typing import Optional

import numpy as np


def _label(box: tuple, lines: list[dict]) -> str:
    """The text beside a tick box: the nearest line on the same row, to the right first, else the left."""
    x0, y0, x1, y1 = box
    mid, height = (y0 + y1) / 2, y1 - y0
    best, best_gap = "", None
    for ln in lines:
        xs, ys = [p[0] for p in ln["box"]], [p[1] for p in ln["box"]]
        if abs((min(ys) + max(ys)) / 2 - mid) > 1.2 * max(height, max(ys) - min(ys)):
            continue
        gap = min(xs) - x1 if min(xs) >= x1 - 2 else (x0 - max(xs)) * 3 if max(xs) <= x0 + 2 else None
        if gap is not None and (best_gap is None or gap < best_gap):
            best, best_gap = ln["text"], gap
    return best


def ink_of(gray: np.ndarray) -> np.ndarray:
    """Where ink stands on a page: what is darker than the paper round it, and narrow, as print and a pen's strokes
    are. The dark side of a shadow's edge is darker than what lies round it too, but it is no stroke: nothing
    wider than a tick box may be counts."""
    import cv2
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 15)
    wide = int(0.05 * gray.shape[1]) | 1
    narrow = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (wide, wide))) > 10
    ink[~narrow] = 0
    return ink


def squares(img: np.ndarray, lines: list[dict], ratio: tuple = (0.8, 1.25), ink: Optional[np.ndarray] = None) -> list[dict]:
    """Small printed squares and whether something is drawn inside each. `ratio`: how far from square the width
    over the height may be (a square photographed a little from one side is narrower than it is high). Beside
    what checkboxes() gives, each carries "ink": the box of the whole piece of ink its outline is part of, which
    reaches past the square where a pen ran over its edge."""
    import cv2
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    ink = ink_of(gray) if ink is None else ink
    # every piece of ink and, under it, the holes in it: a square's outline is a piece of ink with its inside for a hole
    contours, tree = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    low, high = max(10, 0.008 * w), 0.05 * w
    # what a hand drew: the ink without the lines that run on across the page (a fold through a square, a ruled line)
    far = int(3 * high)
    ruled = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, far), np.uint8)) | cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((far, 1), np.uint8))
    drawn = ink & ~cv2.dilate(ruled, np.ones((3, 3), np.uint8))

    def fits(bw: int, bh: int) -> bool:
        return low <= bw <= high and low <= bh <= high and ratio[0] <= bw / bh <= ratio[1]

    def square(c: np.ndarray, bw: int, bh: int) -> bool:
        return len(cv2.approxPolyDP(c, 0.06 * cv2.arcLength(c, True), True)) == 4 and cv2.contourArea(c) >= 0.6 * bw * bh

    def outlined(x: int, y: int, bw: int, bh: int, share: float = 0.7) -> bool:  # ink stands along all four sides
        sides = (ink[max(y - 2, 0):y + 3, x:x + bw], ink[y + bh - 3:y + bh + 2, x:x + bw],
                 ink[y:y + bh, max(x - 2, 0):x + 3], ink[y:y + bh, x + bw - 3:x + bw + 2])
        return all(s.size and (s.any(axis=0) if n < 2 else s.any(axis=1)).mean() >= share for n, s in enumerate(sides))

    found: list[tuple] = []  # (x, y, width, height, the inside where holes show it, whether it is cut in pieces, the box of the whole piece of ink)
    for i, c in enumerate(contours):
        if tree[0][i][3] != -1:
            continue  # a hole: looked at with the ink it is in
        holes, j = [], tree[0][i][2]
        while j != -1:
            if cv2.contourArea(contours[j]) >= 9:
                holes.append(j)
            j = tree[0][j][0]
        holes.sort(key=lambda j: -cv2.contourArea(contours[j]))
        # The insides of the squares in this piece of ink, as its holes show them: a hole, and with it each other
        # that still leaves ink standing round them both. A pen that went through a square cuts its inside in
        # pieces; a tick that turns under the square closes a hole of its own below it, which is no part of the
        # inside; a tick whose end touches the square of the next row makes one piece of ink of two squares.
        insides: list = []  # (left, top, right, bottom), the one hole it is where it is one
        while holes:
            j = holes.pop(0)
            hx, hy, hw, hh = cv2.boundingRect(contours[j])
            box, one = (hx, hy, hx + hw, hy + hh), j
            for k in list(holes):
                kx, ky, kw, kh = cv2.boundingRect(contours[k])
                both = (min(box[0], kx), min(box[1], ky), max(box[2], kx + kw), max(box[3], ky + kh))
                if both[2] - both[0] <= high and both[3] - both[1] <= high and outlined(both[0], both[1], both[2] - both[0], both[3] - both[1], 0.85):
                    box, one = both, None
                    holes.remove(k)
            insides.append((box, one))
        x, y, bw, bh = whole = cv2.boundingRect(c)
        alone = fits(bw, bh) and square(c, bw, bh) and len(insides) <= 1
        if alone and insides:  # the outline of one square and nothing more: it is as thick on one side as on the others
            (ix0, iy0, ix1, iy1), even = insides[0][0], max(3, 0.08 * min(bw, bh))
            thick = (ix0 - x, x + bw - ix1, iy0 - y, y + bh - iy1)
            alone = max(thick) - min(thick) <= even
        if alone:
            squares_here = [(x, y, bw, bh, insides[0][0] if insides else None, bool(insides) and insides[0][1] is None)]
        else:
            # A pen that runs over the outline joins it, and the ink is no square any more. Its inside still is.
            squares_here = [(box[0], box[1], box[2] - box[0], box[3] - box[1], box, one is None) for box, one in insides
                            if fits(box[2] - box[0], box[3] - box[1]) and (outlined(box[0], box[1], box[2] - box[0], box[3] - box[1])
                                                                          or (one is not None and square(contours[one], box[2] - box[0], box[3] - box[1])))]
        if len(squares_here) == 1 and not alone:
            # How far this piece of ink reaches past its square, which says a pen touched the square: of what a hand
            # drew only (a fold through the square reaches the paper's edge and is no pen). Where two squares share
            # the ink, the reach is the other's tick, and says nothing.
            wx, wy, ww, wh = whole
            piece = np.zeros((wh, ww), np.uint8)
            cv2.drawContours(piece, [c - np.array([[wx, wy]])], -1, 255, cv2.FILLED)
            ys, xs = np.nonzero(piece & drawn[wy:wy + wh, wx:wx + ww])
            whole = (wx + int(xs.min()), wy + int(ys.min()), int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1) if len(xs) else squares_here[0][:4]
        for x, y, bw, bh, inside, cut in squares_here:
            if any(abs(x - fx) < bw / 2 and abs(y - fy) < bh / 2 for fx, fy, *_ in found):
                continue  # the inner edge of a box already found
            found.append((x, y, bw, bh, inside, cut, whole if len(squares_here) == 1 else (x, y, bw, bh)))

    def in_text(x: int, y: int, bw: int, bh: int) -> bool:
        cx, cy = x + bw / 2, y + bh / 2  # a letter such as D or O is a small closed shape too
        for ln in lines:  # a letter is shorter than its line; a tick box is about as tall, or taller
            if len(ln["text"].strip()) <= 1:
                continue  # one sign read where the square stands is the square itself, read as a letter
            xs, ys = [p[0] for p in ln["box"]], [p[1] for p in ln["box"]]
            if min(xs) < cx < max(xs) and min(ys) < cy < max(ys) and bh < 0.85 * (max(ys) - min(ys)):
                return True
        return False

    out = []
    for x, y, bw, bh, inside, cut, whole in sorted(found, key=lambda b: (b[1], b[0])):
        if in_text(x, y, bw, bh):
            continue
        pad = max(2, int(0.22 * min(bw, bh)))  # look inside the frame, not at it
        middle = drawn[y + pad:y + bh - pad, x + pad:x + bw - pad]
        filled = float(middle.mean() / 255) if middle.size else 0.0
        if inside is not None:  # a pen that cuts the corners leaves the middle clean: ink anywhere in the inside counts
            edge = max(3, int(round(0.08 * min(bw, bh))))  # (not the soft edge of the outline itself on a photo)
            all_of_it = drawn[inside[1] + edge:inside[3] - edge, inside[0] + edge:inside[2] - edge]
            filled = max(filled, float(all_of_it.mean() / 255) if all_of_it.size else 0.0)
        label = _label((x, y, x + bw, y + bh), lines)
        if label:  # a box with nothing written beside it is not a question on a form
            # an inside that something cut in pieces holds a stroke, however thin the pen (a fold is no stroke: it is not in `drawn`)
            out.append({"box": [[x, y], [x + bw, y], [x + bw, y + bh], [x, y + bh]], "checked": filled > (0.02 if cut else 0.06),
                        "fill": round(filled, 3), "label": label, "ink": [whole[0], whole[1], whole[0] + whole[2], whole[1] + whole[3]]})
    return out


def checkboxes(img: np.ndarray, lines: list[dict]) -> list[dict]:
    """Small printed squares and whether something is drawn inside each."""
    return [{k: v for k, v in b.items() if k != "ink"} for b in squares(img, lines)]


def stamps(img: np.ndarray) -> list[dict]:
    """Patches of red, blue or purple ink large enough to be a rubber stamp or a chop."""
    import cv2
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, w = hsv.shape[:2]
    strong = (hsv[:, :, 1] > 90) & (hsv[:, :, 2] > 60)
    hue = hsv[:, :, 0]
    out = []
    for colour, mask in (("red", strong & ((hue < 10) | (hue > 168))), ("blue", strong & (hue > 100) & (hue < 128)),
                         ("purple", strong & (hue >= 128) & (hue < 160))):
        blob = cv2.dilate(mask.astype(np.uint8), np.ones((max(3, w // 60), max(3, w // 60)), np.uint8))
        n, _, stats, _ = cv2.connectedComponentsWithStats(blob)
        for i in range(1, n):
            x, y, bw, bh, _ = stats[i]
            ink_share = float(mask[y:y + bh, x:x + bw].mean())
            if bw * bh >= 0.004 * w * h and min(bw, bh) >= 0.04 * w and 0.03 < ink_share < 0.7:
                out.append({"colour": colour, "box": [[int(x), int(y)], [int(x + bw), int(y)],
                                                      [int(x + bw), int(y + bh)], [int(x), int(y + bh)]]})
    return out
