"""An order slip, read by where its lines stand.

It is what a restaurant's till prints for the kitchen, or lays on the table for the waiter to tick
off: a title ("Order List", "Order Check"), a few labelled values (the table, the guests, the date
and the time, who took the order, the store), and then the list itself: a quantity, the item, and
under an item what was asked of it ("<NO PRAWN FLOSS>", "NO SUGAR") or the shorter name the kitchen
knows it by. It prints no prices: a paper with prices is a bill, and is not read here.

What a hand added to the paper comes from the picture, not from these lines: a pen stroke through
a quantity and the tick in the box at the end of a row (lists.py finds them, the caller joins them
to the items).

A slip whose build this reader cannot follow (no title, no list after its labels) gives None, and
the model reads it instead."""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Optional

from .config import get_settings

TITLE = re.compile(r"\border\s*(?:list|check|slip|chit|ticket)\b|\bkitchen\s*(?:order|copy|slip)\b|\bcaptain'?s?\s*order\b|"
                   r"\bk\.?o\.?t\b|\bsenarai\s*pesanan\b|\bpesanan\s*dapur\b", re.I)
_PRICE = re.compile(r"\d[.,]\d{2}(?!\d)")  # an amount of money: an order slip prints none
_MARKS = " \t*#=-_|.:~"  # what a till decorates a line with: "** Order List **", "### BBV01/16541"
_LABEL_END = r"\s*(?:no\b\.?|number\b|#)?\s*[:#]?\s*"
_TABLE = re.compile(r"(?:table|tbl|meja)\b" + _LABEL_END + r"(\S.*)$", re.I)
_GUESTS = re.compile(r"(?:guests?|pax|covers?|tetamu|bil\.?\s*orang)\b" + _LABEL_END + r"(\d{1,3})\b", re.I)
_STAFF = re.compile(r"(?:by|waiter|waitress|server|served\s*by|cashier|staff|captain|order\s*taker|pelayan|juruwang)\b\s*[:#]\s*(\S.*)$", re.I)
_STORE = re.compile(r"(?:store|outlet|branch|cawangan|kedai)\b\s*[:#]\s*(\S.*)$", re.I)
_NUMBER = re.compile(r"(?:order|check|chk|bill|kot|ticket|slip|pesanan)\s*(?:no\b\.?|number\b|#)\s*[:#]?\s*(\S+)$", re.I)
_BARE_NUMBER = re.compile(r"\(?#+\s*([A-Z0-9][A-Z0-9/\-]*)\)?$", re.I)
_SERVICE = re.compile(r"dine[ -]?in|take[ -]?away|take[ -]?out|tapau|bungkus|makan\s*(?:di\s*)?sini|delivery|pick[ -]?up|self[ -]?collect", re.I)
_TIME = r"(\d{1,2}[:.]\d{2}(?:[:.]\d{2})?\s*(?:[AP]\.?M\.?)?)"
_TIME_LABEL = re.compile(r"(?:order\s*)?(?:time|masa)\b\s*[:#]?\s*" + _TIME + r"$", re.I)
_DATE_LABEL = re.compile(r"(?:order\s*)?(?:date|tarikh)\b\s*[:#]?\s*(\S.*)$", re.I)
_DAY = re.compile(r"(\d{1,4})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{2,4})")
_LIST_HEAD = re.compile(r"(?:qty|quantity|kuantiti|kty|bil)\.?$|items?$|description$|butiran$|perkara$", re.I)
_LIST_HEADS = re.compile(r"(?:qty|quantity|kuantiti|kty|bil)\.?\s+(?:items?|description|butiran|perkara)$", re.I)  # read as one line
_QUANTITY = re.compile(r"(\d{1,3})\s*[xX]?$")
_ITEM = re.compile(r"(\d{1,3})\s*[xX]?\s+(\S.*)$")
# where the list ends: a time or a date alone on its line, a count of the items, the till's last words
_FOOT = re.compile(r"(?:" + _TIME + r"|\d{1,4}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{2,4}(?:\s+" + _TIME + r")?|end|tamat|"
                   r"(?:total|jumlah)\b.*|(?:printed|dicetak|powered|thank|terima)\b.*)$", re.I)


def _span(line: dict) -> tuple:
    xs, ys = [p[0] for p in line["box"]], [p[1] for p in line["box"]]
    return min(xs), min(ys), max(xs), max(ys)


def _rows(lines: list) -> list:
    """The lines of a page in rows, top to bottom, each row left to right."""
    rows: list = []
    for ln in sorted(lines, key=lambda ln: (_span(ln)[1] + _span(ln)[3]) / 2):
        _, y0, _, y1 = _span(ln)
        if rows and abs((y0 + y1) / 2 - rows[-1][0]) < 0.5 * max(y1 - y0, rows[-1][1]):
            rows[-1][2].append(ln)
        else:
            rows.append(((y0 + y1) / 2, y1 - y0, [ln]))
    return [sorted(row, key=lambda ln: _span(ln)[0]) for _, _, row in rows]


def _bare(text: str) -> str:
    return " ".join(text.split()).strip(_MARKS).strip()


def _title_of(text: str) -> Optional[str]:
    """A row that is the slip's title: the title's words and little else."""
    bare = _bare(text)
    return bare if TITLE.search(bare) and len(bare.split()) <= 5 and not re.search(r"\d", bare) else None


def _day(text: str) -> Optional[str]:
    """A date as printed on a slip, written year-month-day; None when the digits are no date."""
    m = _DAY.search(text)
    if not m:
        return None
    a, b, c = (int(v) for v in m.groups())
    if len(m.group(1)) == 4:
        year, month, day = a, b, c
    else:
        day, month = (a, b) if get_settings().date_order == "dmy" else (b, a)
        year = c + 2000 if c < 100 else c
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _is_short_name(name: str, text: str) -> bool:
    """A second line that says the item again in fewer words ("51.STEAMED RICE" under "51.THAI FRAGRANT
    STEAMED RICE"): every word of it is a word of the item's name."""
    words = re.findall(r"[A-Za-z0-9]+", text.upper())
    return len(words) >= 2 and all(w in re.findall(r"[A-Za-z0-9]+", name.upper()) for w in words)


def is_slip(lines: list) -> bool:
    """Whether a page is an order slip, for naming it: the reader reads it, with a title and a list."""
    return bool(lines) and parse([{"page": 1, "lines": lines}]) is not None


def parse(pages: list) -> Optional[dict]:
    """The slip's fields, or None when the pages are no order slip this reader can follow."""
    for page in pages:
        lines = page.get("lines") or []
        if not lines or len(lines) > 150 or _PRICE.search("\n".join(ln["text"] for ln in lines)):
            continue
        # a cross or a tick in the square at the end of a row is read as a letter now and then ("X", "V"): it is the
        # hand's mark, which the picture tells of, and no word of the item
        squares = [_span(m) for m in page.get("list_marks") or [] if m.get("box")]

        def in_a_square(ln: dict) -> bool:
            x0, y0, x1, y1 = _span(ln)
            return len(ln["text"].strip()) <= 2 and any(sx0 - 0.3 * (sx1 - sx0) <= (x0 + x1) / 2 <= sx1 + 0.3 * (sx1 - sx0)
                                                        and sy0 - 0.3 * (sy1 - sy0) <= (y0 + y1) / 2 <= sy1 + 0.3 * (sy1 - sy0)
                                                        for sx0, sy0, sx1, sy1 in squares)
        rows = _rows([ln for ln in lines if not in_a_square(ln)])
        f: dict = {k: None for k in ("title", "order_number", "table", "guests", "date", "time", "staff", "service_type", "store")}
        items: list = []
        column = None  # where the quantities of the list stand
        headed = labelled = listing = False
        for row in rows:
            # (the reader gives a colon now and then as its full-width form, "By ： AINA": the plain one is meant)
            texts = [" ".join(unicodedata.normalize("NFKC", ln["text"]).split()) for ln in row]
            whole = " ".join(texts)
            title = _title_of(whole) if f["title"] is None else None
            if title:
                f["title"] = title
                continue
            if f["title"] is None:
                continue  # above the title stand the seller's name and numbers, which are not the order's
            if (all(_LIST_HEAD.match(_bare(t)) for t in texts) and len(texts) <= 4) or _LIST_HEADS.match(_bare(whole)):
                headed = True  # "Qty  Item": the list starts under it
                continue
            # an item: its quantity, alone or in front of its name, in the list's own column
            first = _QUANTITY.match(texts[0]) if len(texts) > 1 else None
            joined = _ITEM.match(texts[0]) if not first else None
            if (headed or labelled) and (first or joined) and not _FOOT.match(_bare(whole)) and not _labels(texts, {}):
                left = _span(row[0])[0]
                height = _span(row[0])[3] - _span(row[0])[1]
                if column is None or abs(left - column) <= 1.5 * max(height, 1.0):
                    column = left if column is None else column
                    name = " ".join(texts[1:]) if first else joined.group(2)
                    items.append({"quantity": float((first or joined).group(1)), "name": name.lstrip("* ").strip() or None,
                                  "short_name": None, "notes": None})
                    listing = True
                    continue
            if listing:
                if _FOOT.match(_bare(whole)) or _labels(texts, {}):
                    listing = False  # the list has ended; what follows may still be a label of the slip
                elif _bare(whole):
                    item, said = items[-1], _bare(whole).strip("<>()[]").strip()
                    if not said:
                        continue
                    asked = whole.lstrip().startswith(("<", "(", "[", "*", "-", "+", ">"))
                    if not asked and item["notes"] is None and item["name"] and _is_short_name(item["name"], said):
                        item["short_name"] = (item["short_name"] + " " + said) if item["short_name"] else said
                    else:
                        item["notes"] = (item["notes"] + " " + said) if item["notes"] else said
                    continue
            if _labels(texts, f):
                labelled = True
        if f["title"] is None or not items:
            continue
        f["items"] = items
        return {"fields": f, "checks": [], "extra": {}, "page": page.get("page", 1), "list_key": "items"}
    return None


def _labels(texts: list, f: dict) -> bool:
    """Take what a row's pieces say of the slip into `f` (a value already taken stays); whether any piece was a
    labelled value of the slip."""
    found = False
    pieces: list = []
    for text in texts:  # a label read apart from its value ("By :" and the name beside it) is one piece
        if pieces and re.fullmatch(r"[A-Za-z .]{2,20}\s*[:#]", pieces[-1].strip()):
            pieces[-1] = pieces[-1].strip() + " " + text
        else:
            pieces.append(text)
    for text in pieces:
        bare = _bare(text)
        for key, pattern in (("table", _TABLE), ("guests", _GUESTS), ("staff", _STAFF), ("store", _STORE), ("order_number", _NUMBER)):
            m = pattern.match(bare)
            if m:
                found = True
                if f.get(key) is None:
                    f[key] = float(m.group(1)) if key == "guests" else m.group(1).strip(_MARKS).strip() or None
                break
        else:
            m = _TIME_LABEL.match(bare)
            if m:
                found = True
                f.setdefault("time", None)
                f["time"] = f["time"] or " ".join(m.group(1).split())
                continue
            m = _DATE_LABEL.match(bare)
            if m and _day(m.group(1)):
                found = True
                f.setdefault("date", None)
                f["date"] = f["date"] or _day(m.group(1))
                rest = re.search(_TIME + r"$", m.group(1)[_DAY.search(m.group(1)).end():].strip(), re.I)
                if rest and f.get("time") is None:
                    f["time"] = " ".join(rest.group(1).split())
                continue
            m = _BARE_NUMBER.match(text.strip())
            if m and re.search(r"\d", m.group(1)):
                found = True
                f.setdefault("order_number", None)
                f["order_number"] = f["order_number"] or m.group(1)
                continue
            m = _SERVICE.search(bare)
            if m and len(bare.split()) <= 5:
                found = True
                f.setdefault("service_type", None)
                f["service_type"] = f["service_type"] or " ".join(w.capitalize() for w in re.split(r"[ -]+", m.group(0)))
    return found
