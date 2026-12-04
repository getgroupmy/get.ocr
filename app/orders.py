"""An order slip, read by where its lines stand.

It is what a restaurant's till prints for the kitchen, or lays on the table for the waiter to tick
off: a title ("Order List", "Order Check"), a few labelled values (the table, the guests, the date
and the time, who took the order, the store), and then the list itself: a quantity, the item, and
under an item what was asked of it ("<NO PRAWN FLOSS>", "NO SUGAR") or the shorter name the kitchen
knows it by. It prints no prices: a paper with prices is a bill, and is not read here.

What a hand added to the paper comes from the picture, not from these lines: a pen stroke through
a quantity and the tick in the box at the end of a row (lists.py finds them, the caller joins them
to the items by the rows given back here).

The reader answers only for a slip it follows line by line. Every till lays its slip out its own
way, and a line taken for the wrong thing gives a wrong order with nothing to show for it: a date
read as "29 x Nov 2026", the till's last words as a remark of the last dish, a row's running number
as its quantity. So a line under the list that is neither an item, nor a remark or a short name
standing under its item, nor a foot line this reader knows, gives the whole slip up: None, and the
model reads it instead, as it reads a slip with no title or no list."""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Optional

from .config import get_settings

TITLE = re.compile(r"\border\s*(?:list|check|slip|chit|ticket)\b|\bkitchen\s*(?:order|copy|slip)\b|\bcaptain'?s?\s*order\b|"
                   r"\bk\.?o\.?t\b|\bsenarai\s*pesanan\b|\bpesanan\s*dapur\b", re.I)
_PRICE = re.compile(r"\d[.,]\d{2}(?!\d)")  # an amount of money: an order slip prints none
# what only a paper with prices prints, however its amounts are written or were read ("RM 85", a total whose
# amount the photo cut off): such a paper is a bill
_MONEY = re.compile(r"\bRM\s*\d|\b(?:sub\s*-?\s*total|deposit|balance|baki|cash|tunai|sst|service\s*(?:charge|tax)|rounding|amount)\b", re.I)
_MARKS = " \t*#=-_|.:~"  # what a till decorates a line with: "** Order List **", "### BBV01/16541"
_LEAD = " \t*=-_|.~"     # the same in front of a label, whose own "#" and ":" are kept: "Table # 13C"

# --- the labelled values -----------------------------------------------------------------------
_NO = r"\s*(?:no\b\.?|number\b)?\s*[:#]?\s*"  # "Table No: 01", "Table # 13C", "TABLE 12"
_SIGN = r"\s*[:#]\s*"                         # a label that is an everyday word needs its colon: "By : AINA"
_TABLE_WORD = r"(?:table|tbl|meja)"
_GUEST_WORD = r"(?:guests?|pax|covers?|tetamu|bil\.?\s*orang)"
_STAFF_WORD = r"(?:served\s*by|order\s*taker|by|waiter|waitress|server|cashier|staff|captain|pelayan|juruwang)"
_STORE_WORD = r"(?:store|outlet|branch|cawangan|kedai)"
_NUMBER_WORD = r"(?:order|check|chk|bill|kot|ticket|slip|pesanan)\s*(?:no\b\.?|number\b|#)"
_TIME_WORD = r"(?:order\s*)?(?:time|masa)"
_DATE_WORD = r"(?:order\s*)?(?:date|tarikh)"
# the table's number may also be named before the word for it: "No. Meja: 5"
_LABELS = tuple((key, re.compile(pattern, re.I)) for key, pattern in (
    ("table", r"(?:no\b\.?\s*)?" + _TABLE_WORD + r"\b" + _NO), ("guests", _GUEST_WORD + r"\b" + _NO), ("staff", _STAFF_WORD + r"\b" + _SIGN),
    ("store", _STORE_WORD + r"\b" + _SIGN), ("order_number", _NUMBER_WORD + r"\s*[:#]?\s*"),
    ("time", _TIME_WORD + r"\b\s*[:#]?\s*"), ("date", _DATE_WORD + r"\b\s*[:#]?\s*")))
# where a second label begins inside a piece ("Table: 12   Pax: 4" read as one line): a label with its sign, or
# one of the table or the guests with its number
_INNER = re.compile(r"\s+(?=(?:(?:no\b\.?\s*)?" + _TABLE_WORD + "|" + _GUEST_WORD + r")\b\s*(?:no\b\.?\s*)?(?:[:#]|\d)|(?:" + _STAFF_WORD + "|" + _STORE_WORD
                    + "|" + _TIME_WORD + "|" + _DATE_WORD + r")\b\s*[:#]|" + _NUMBER_WORD + ")", re.I)
_BARE_LABEL = re.compile(r"[A-Za-z .]{2,20}\s*[:#]")  # a label read apart from its value: "By :"
_GUESTS_AFTER = re.compile(r"(\d{1,3})\s*(?:pax|guests?|covers?|orang|tetamu)\W*$", re.I)  # "4 PAX"
_BARE_NUMBER = re.compile(r"\(?#+\s*([A-Z0-9][A-Z0-9/\-]*)\)?$", re.I)
_SERVICE = re.compile(r"dine[ -]?in|take[ -]?away|take[ -]?out|tapau|bungkus|makan\s*(?:di\s*)?sini|delivery|pick[ -]?up|self[ -]?collect", re.I)

# --- dates and times ---------------------------------------------------------------------------
_TIME = r"\d{1,2}[:.]\d{2}(?:[:.]\d{2})?\s*(?:[AP]\.?M\.?)?"
_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "mac": 3, "apr": 4, "may": 5, "mei": 5, "jun": 6, "jul": 7, "aug": 8, "ogo": 8, "sep": 9,
           "oct": 10, "okt": 10, "nov": 11, "dec": 12, "dis": 12}
_MONTH = r"(?:" + "|".join(_MONTHS) + r")[a-z]{0,6}"
_DAY = re.compile(r"(\d{1,4})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{4}|\d{2})")  # the year of two digits or four: "24/11/269:04 PM" run together
_DAY_NAMED = re.compile(r"(?<!\d)(\d{1,2})[\s/.\-]*(" + _MONTH + r")\.?,?[\s/.\-]*(\d{4}|\d{2})(?![\d:]|\.\d)", re.I)  # "29 Nov 2026"
_A_DAY = (r"(?:\d{1,4}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*(?:\d{4}|\d{2})|(?<!\d)\d{1,2}[\s/.\-]*" + _MONTH
          + r"\.?,?[\s/.\-]*(?:\d{4}|\d{2})(?![\d:]|\.\d))")  # either, with nothing kept
# a line that is a date, a time or both and nothing else, with the day of the week in front or not
_WHEN = re.compile(r"(?:(?:mon|tue|wed|thu|fri|sat|sun|isn|sel|rab|kha|jum|sab|ahd)[a-z]{0,6}\b[,.]?\s*)?(?:(?P<d1>" + _A_DAY + r")(?:[\s,]+(?P<t1>"
                   + _TIME + r"))?|(?P<t2>" + _TIME + r")(?:[\s,]+(?P<d2>" + _A_DAY + r"))?)$", re.I)

# what a slip prints with a dot that is no amount of money: a date ("24.11.2026", with its time or not) and a
# time that is labelled or says AM or PM ("Time: 12.30", "1.05PM"). A bare "12.30" may be a price, and is kept.
# A date's two separators are the same: "2-8.50" and "3/12.50" are a quantity and a price, no date.
_SAME_DAY = (r"(?:\d{1,4}\s*(?P<sep>[/.\-])\s*\d{1,2}\s*(?P=sep)\s*(?:\d{4}|\d{2})|(?<!\d)\d{1,2}[\s/.\-]*" + _MONTH
             + r"\.?,?[\s/.\-]*(?:\d{4}|\d{2})(?![\d:]|\.\d))")
_NOT_MONEY = re.compile(r"(?<![\d.,])(?:" + _SAME_DAY + r")(?![.,]?\d)(?:[\s,]+" + _TIME + r")?|\b" + _TIME_WORD + r"\b\s*[:#]?\s*"
                        + _TIME + r"|(?<![\d.,])\d{1,2}[:.]\d{2}(?:[:.]\d{2})?\s*[AP]\.?M\b\.?", re.I)


def priced(text: str) -> bool:
    """Whether a text prints an amount of money ("12.50"), the dots of its dates and times not taken for one."""
    return bool(_PRICE.search(_NOT_MONEY.sub(" ", text)))


# --- the list ------------------------------------------------------------------------------------
# the words of the row that heads the list, by what stands under each
_HEAD = {**dict.fromkeys(("qty", "quantity", "kuantiti", "kty", "bil", "kuan"), "quantity"),
         **dict.fromkeys(("item", "items", "description", "desc", "butiran", "perkara", "menu", "name", "nama", "product", "produk"), "item"),
         **dict.fromkeys(("no", "num", "sn"), "number"), **dict.fromkeys(("price", "amount", "amt", "harga", "total", "jumlah", "rm"), "money"),
         **dict.fromkeys(("uom", "unit", "remark", "remarks", "note", "notes", "catatan", "code", "kod"), "other")}
_QUANTITY = re.compile(r"(\d{1,3})\s*[xX]?$")
_ITEM = re.compile(r"(\d{1,3})\s*[xX]?(?:\s+|(?=\*))(\S.*)$")  # "2 THAI ICED TEA", and "2*THAI ICED TEA" read without its space
# where the list ends: the till's last words, a count of the items
_FOOT = re.compile(r"(?:end|tamat|total|jumlah|sub\s*total|printed|dicetak|powered|thank|terima|reprint|cetak\s*semula)\b", re.I)
_COUNT = re.compile(r"(?:(?:(?:no\.?|number|total|jumlah|bil\.?)\s*(?:of\s*)?)?(?:items?|item\(s\)|qty|quantity|kuantiti|pcs|pieces)(?:\s*count)?\s*[:#=]?\s*"
                    r"(\d{1,4})|(\d{1,4})\s*(?:items?|item\(s\)|pcs|pieces))\W*$", re.I)
# what the reader makes of a tick square or of a tick at the end of a row: the hand's mark, which the picture tells
# of, and no word of the item
_GLYPHS = "□☐▢◻■☑☒✓✔√"
_MARK = r"(?:[" + _GLYPHS + r"]|\[\s*[" + _GLYPHS + r"]?\s*\])"
_PEN_MARK = r"\[\s*[xXvV/\\]\s*\]"  # a typed [ ] with what a pen left in it read as a letter


def _span(line: dict) -> tuple:
    xs, ys = [p[0] for p in line["box"]], [p[1] for p in line["box"]]
    return min(xs), min(ys), max(xs), max(ys)


def _letters_high(line: dict, text: str) -> float:
    """The height of a line's letters: the reader's boxes are drawn generously round a line."""
    x0, y0, x1, y1 = _span(line)
    return max(min(y1 - y0, 1.9 * (x1 - x0) / max(len(text), 1)), 1.0)


def _slope(lines: list) -> float:
    """How the lines of a page slope (down per across), as the reader's boxes of four corners show it: a photo read
    as it lies, not levelled. Taken from the long lines, whose slope their boxes tell best; 0 where none does."""
    slopes = []
    for ln in lines:
        box = ln["box"]
        if len(box) != 4:
            continue
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = box
        across = (x1 - x0) + (x2 - x3)
        if across > 6 * _thick(ln):
            slopes.append(((y1 - y0) + (y2 - y3)) / across)
    return float(min(max(sorted(slopes)[len(slopes) // 2], -0.27), 0.27)) if slopes else 0.0


def _thick(ln: dict) -> float:
    """How high a line is across its own slope: the left and the right side of its box, not the height of the
    upright box round it, which a long line that slopes makes several rows high."""
    box = ln["box"]
    if len(box) != 4:
        return _span(ln)[3] - _span(ln)[1]
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = box
    return max((((x3 - x0) ** 2 + (y3 - y0) ** 2) ** 0.5 + ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5) / 2, 1.0)


def _rows(lines: list) -> list:
    """The lines of a page in rows, top to bottom, each row left to right. On a page that slopes a row is taken
    along the slope: where each line would stand at the page's left edge."""
    slope = _slope(lines)

    def level(ln: dict) -> float:
        xs, ys = [p[0] for p in ln["box"]], [p[1] for p in ln["box"]]
        return sum(ys) / len(ys) - slope * sum(xs) / len(xs)
    rows: list = []
    for ln in sorted(lines, key=level):
        at, high = level(ln), _thick(ln)
        if rows and abs(at - rows[-1][0]) < 0.5 * max(high, rows[-1][1]):
            rows[-1][2].append(ln)
        else:
            rows.append((at, high, [ln]))
    return [sorted(row, key=lambda ln: _span(ln)[0]) for _, _, row in rows]


def _bare(text: str) -> str:
    return " ".join(text.split()).strip(_MARKS).strip()


def _title_of(text: str) -> Optional[str]:
    """A row that is the slip's title: the title's words and little else. "Subject: Order list" is a label."""
    bare = _bare(text)
    return bare if TITLE.search(bare) and len(bare.split()) <= 5 and not re.search(r"[\d:]", bare) else None


def _day(text: str) -> Optional[str]:
    """A date as printed on a slip, written year-month-day; None when the digits are no date."""
    named = _DAY_NAMED.search(text)
    m = named or _DAY.search(text)
    if not m:
        return None
    try:
        if named:
            day, month, year = int(m.group(1)), _MONTHS[m.group(2)[:3].lower()], int(m.group(3))
        else:
            a, b, c = (int(v) for v in m.groups())
            if len(m.group(1)) == 4:
                year, month, day = a, b, c
            else:
                (day, month), year = ((a, b) if get_settings().date_order == "dmy" else (b, a)), c
        return date(year + 2000 if year < 100 else year, month, day).isoformat()
    except ValueError:
        return None


def _when(bare: str) -> Optional[tuple]:
    """The date and the time of a line that holds a date, a time or both and nothing else (either may be None: a
    date that is none in this country's order is still no item and no remark); None for any other line."""
    m = _WHEN.match(bare)
    if not m:
        return None
    time = m.group("t1") or m.group("t2")
    return _day(m.group("d1") or m.group("d2") or ""), " ".join(time.split()) if time else None


def _is_short_name(name: str, text: str) -> bool:
    """A second line that says the item again in fewer words ("51.STEAMED RICE" under "51.THAI FRAGRANT
    STEAMED RICE"): every word of it is a word of the item's name."""
    words = re.findall(r"[A-Za-z0-9]+", text.upper())
    return len(words) >= 2 and all(w in re.findall(r"[A-Za-z0-9]+", name.upper()) for w in words)


def _head(bare: str) -> Optional[str]:
    """What a row that heads the list says of it: "list" when the quantity comes first ("Qty  Item"), which is the
    build read here; "other" when the rows are numbered, the quantity stands further along or a price has its
    column ("No  Item  Qty", "Item  Qty", "Qty  Item  Price"); None for a row that heads nothing."""
    words = re.findall(r"[a-z]+", bare.lower())
    kinds = [_HEAD.get(w) for w in words]
    if not words or len(words) > 5 or None in kinds or not ({"quantity", "item"} & set(kinds)) or not re.fullmatch(r"[A-Za-z\s./#()]+", bare):
        return None
    if len(words) == 1:
        return "list" if kinds[0] in ("quantity", "item") else None
    if "number" in kinds or "money" in kinds or kinds.count("quantity") > 1 or ("quantity" in kinds and kinds[0] != "quantity"):
        return "other"
    return "list" if "quantity" in kinds else None


def _label_of(text: str) -> Optional[tuple]:
    """(which value, the value as printed) when a piece is a labelled value of the slip; the value is "" where the
    label stands alone ("Table #" on a take-away)."""
    lead = text.strip().lstrip(_LEAD)
    for key, pattern in _LABELS:
        m = pattern.match(lead)
        if not m:
            continue
        value = lead[m.end():].strip(_MARKS).strip()
        if value and ((key == "guests" and not re.match(r"\d{1,3}\b", value)) or (key == "order_number" and len(value.split()) > 1)
                      or (key == "time" and not re.fullmatch(_TIME, value, re.I)) or (key == "date" and not re.match(_A_DAY, value, re.I))):
            continue
        return key, value
    return None


def is_slip(lines: list) -> bool:
    """Whether a page is an order slip, for naming it: the reader reads it, with a title and a list."""
    return bool(lines) and parse([{"page": 1, "lines": lines}]) is not None


def parse(pages: list) -> Optional[dict]:
    """The slip's fields, or None when the pages are no order slip this reader can follow. Beside the fields,
    `rows`: for each item the places of the lines of its row, by which the caller joins what a hand marked there.
    A slip is one page: a file of several (a bill with its slip, a slip that runs on) is not read here."""
    printed = [p for p in pages if p.get("lines")]
    if len(printed) != 1:
        return None
    page = printed[0]
    text = "\n".join(ln["text"] for ln in page["lines"])
    if len(page["lines"]) > 150 or priced(text) or _MONEY.search(text):
        return None
    return _read(page)


def _read(page: dict) -> Optional[dict]:
    marks = [m for m in page.get("list_marks") or [] if m.get("box")]
    squares = [_span(m) for m in marks]
    marked_rows = {tuple(m["row"]) for m in marks if m.get("row")}
    mark = _MARK + ("|" + _PEN_MARK if any(m.get("kind") == "brackets" for m in marks) else "")

    def in_a_square(ln: dict) -> bool:  # a cross or a tick in the square at the end of a row, read as a letter ("X", "V")
        x0, y0, x1, y1 = _span(ln)
        return len(ln["text"].strip()) <= 2 and any(sx0 - 0.3 * (sx1 - sx0) <= (x0 + x1) / 2 <= sx1 + 0.3 * (sx1 - sx0)
                                                    and sy0 - 0.3 * (sy1 - sy0) <= (y0 + y1) / 2 <= sy1 + 0.3 * (sy1 - sy0)
                                                    for sx0, sy0, sx1, sy1 in squares)

    def said(ln: dict) -> str:
        """A line's words: its spaces single, a colon the reader gave in its full-width form ("By ： AINA") as the
        plain one, and without the mark read at its end ("Siu Mai King [√]", "AIR MINERAL BOTOL □")."""
        text = " ".join(unicodedata.normalize("NFKC", ln["text"]).split())
        return "" if re.fullmatch(mark + "|[口囗]", text) else re.sub(r"\s*(?:" + mark + r")$|\s+[口囗]$", "", text)

    f: dict = {k: None for k in ("title", "order_number", "table", "guests", "date", "time", "staff", "service_type", "store")}
    above: dict = {}   # what stood above the title with its label: the table or the number in large type as the first line
    loose: dict = {}   # a date and a time printed without a label, taken where the slip labels none
    items: list = []
    places: list = []  # for each item, where the lines of its row stand
    column = name_at = tall = None  # where the quantities of the list stand, where the names begin, how high the letters are
    headed = labelled = listing = ended = starred = False
    remarks: set = set()  # how this slip prints what was asked of an item: marked ("<...>", "- ...") or plain
    count = None
    passed: list = []  # (where it begins, how high, "name" or "quantity") of each line above the list that was not taken
    penned: list = []  # the items (counted from 1) whose row was read from under a pen line drawn through all of it
    for row in _rows([ln for ln in page["lines"] if not in_a_square(ln)]):
        row = [(ln, said(ln)) for ln in row]
        row = [(ln, text) for ln, text in row if text]
        texts = [text for _, text in row]
        whole = " ".join(texts)
        bare = _bare(whole)
        if not bare:
            continue  # a row of marks: the till's decoration
        if f["title"] is None:
            f["title"] = _title_of(whole)
            if f["title"] is None:  # above the title stand the seller's name and numbers, which are not the order's
                _labels(texts, above, service=False, numbers=False)
            continue
        head = _head(bare) if not items else None
        if head == "other":
            return None  # numbered rows, the quantity further along, a column of prices: not the list read here
        if head:
            headed = True  # "Qty  Item": the list starts under it
            continue
        when, counted = _when(bare), _COUNT.match(bare)
        foot = bool(when or counted or _FOOT.match(bare) or _title_of(whole) or re.fullmatch(r"[\d\s:./\-]*\d[\d\s:./\-]*", bare)
                    and sum(ch.isdigit() for ch in bare) >= 4)
        # an item: its quantity, alone or in front of its name, in the list's own column
        first = _QUANTITY.match(texts[0]) if len(texts) > 1 else None
        joined = _ITEM.match(texts[0]) if not first else None
        left, high = _span(row[0][0])[0], max(_letters_high(ln, text) for ln, text in row)
        name = " ".join(texts[1:] if first else [joined.group(2)] + texts[1:]) if first or joined else ""
        # a pen stroke hides this row's quantity and the slip's clean digits do not tell it: the item, with none
        unsure = any(ln.get("quantity_unsure") for ln, _ in row)
        bare_name = unsure and not name and (name_at is None or abs(left - name_at) <= 0.8 * high)
        name = whole.strip() if bare_name else name
        if (headed or labelled) and not first and not joined and not foot and not ended and re.match(r"\d{1,3}[^\W\d_]{2}", texts[0]) \
                and not _GUESTS_AFTER.match(bare) and not _label_of(texts[0]) and (column is None or abs(left - column) <= 0.8 * high):
            return None  # "2Stir-Fried Vege Sawi" where the quantities stand, its digits run into the name: not followed
        if (headed or labelled) and name and re.search(r"[^\W\d_]", name) and not foot and not _GUESTS_AFTER.match(bare):
            if len(texts) > (2 if first else 1) and re.fullmatch(r"\d{1,4}", texts[-1]):
                return None  # a number at the row's end: the quantity stands there, or the rows are numbered
            if joined and len(texts) == 1 and items and items[-1]["notes"] is None and _is_short_name(items[-1]["name"], bare):
                items[-1]["short_name"] = ((items[-1]["short_name"] or "") + " " + bare).strip()  # "51 STEAMED RICE", its dot unread
                continue
            if bare_name or column is None or abs(left - column) <= 0.8 * high:
                if ended or len(name.split()) > 8 or (name.rstrip().endswith((".", "?", "!")) and len(name.split()) > 3):
                    return None  # an item after the list's end, or a sentence: this is no list this reader follows
                if bare_name:
                    at, tall = left, tall or high
                else:
                    column, tall = left, high
                    at = _span(row[1][0])[0] if first else left + (len(joined.group(1)) + 1) * (_span(row[0][0])[2] - left) / max(len(texts[0]), 1)
                name_at = at if name_at is None else max(name_at, at)
                starred = starred or name.startswith("*")
                items.append({"quantity": None if unsure else float((first or joined).group(1)), "name": name.lstrip("* ").strip(),
                              "short_name": None, "notes": None})
                places.append([list(_span(ln)) for ln, _ in row])
                if any(ln.get("under_pen") for ln, _ in row):
                    penned.append(len(items))
                listing = True
                continue
        if listing:
            if foot or _labels(texts, f, service=False):
                listing, ended = False, True  # the list has ended; what follows may still be a label of the slip
                if when:
                    loose.update({k: v for k, v in zip(("date", "time"), when) if v and k not in loose})
                if counted:
                    count = int(counted.group(1) or counted.group(2))
                continue
            if re.match(r"\s*([*=\-~])\1+.*([*=\-~])\2+\s*$", whole):  # "** Take Away **": a line the till set off on both sides
                if not (_SERVICE.search(bare) and len(bare.split()) <= 5):
                    return None  # a heading inside the list ("--- DRINKS ---", "*** HOLD ***"): not followed
                f["service_type"] = f["service_type"] or " ".join(w.capitalize() for w in re.split(r"[ -]+", _SERVICE.search(bare).group(0)))
                continue
            item, words = items[-1], bare.strip("<>()[]").strip()
            if not words:
                continue
            start = whole.lstrip()
            asked = start.startswith(("<", "(", "[", "-", "+", ">")) or (start.startswith("*") and not starred)
            if len(texts) > 1 or any(tuple(_span(ln)) in marked_rows for ln, _ in row) \
                    or not ((name_at if column is None else column) - 0.8 * tall <= left <= name_at + 2.5 * tall):
                return None  # no remark: a row of pieces, a row with a tick square at its end, a line that stands elsewhere
            if not asked and item["notes"] is None and _is_short_name(item["name"], words):
                item["short_name"] = ((item["short_name"] or "") + " " + words).strip()
            elif asked or (not start.startswith("*") and not re.search(r"[\d:]", words) and len(words.split()) <= 8
                           and (starred or (column is not None and abs(left - column) <= 0.4 * tall) or left > name_at + 0.6 * tall)):
                item["notes"] = ((item["notes"] or "") + " " + words).strip()
                remarks.add("marked" if asked else "plain")
            else:
                # A line with no mark of a remark is taken for one only if it is plain words and cannot be an item whose
                # quantity the reader lost: such an item would begin where the names begin, so the line must stand at
                # the quantities or clearly further in, or the slip must mark its items (a star in front of each name)
                # where this line has none.
                return None
            continue
        if headed and not items and not ended:
            return None  # under "Qty  Item" stands a line that is no item: its quantity was not read
        if when:
            loose.update({k: v for k, v in zip(("date", "time"), when) if v and k not in loose})
        elif _labels(texts, f):
            labelled = True
        elif labelled and not items and len(texts) > 1 and re.fullmatch(r"\d{1,3}", texts[-1]):
            return None  # "NASI LEMAK AYAM     2": a list with its quantities at the right
        elif (headed or labelled) and not items and not ended:
            # words that are no label, between the labels and the list, and a quantity with no name beside it: kept to
            # be weighed once the place of the names and of the quantities is known
            passed.extend((_span(ln)[0], high, "name") for ln, text in row if re.search(r"[^\W\d_]{2}", text))
            if len(texts) == 1 and _QUANTITY.match(texts[0]):
                passed.append((left, high, "quantity"))
    if any(abs(at - (name_at if kind == "name" else column)) <= 0.8 * high for at, high, kind in passed
           if (name_at if kind == "name" else column) is not None):
        return None  # above the first item, a line where the names begin (an item whose quantity was not read) or a lone quantity
    numbered = len(items) > 2 and all(i["quantity"] == n for n, i in enumerate(items, 1)) and all(
        re.search(r"\s\d{1,4}(?:\s+[A-Za-z]{1,6})?$", i["name"]) for i in items)  # 1, 2, 3 in front and the quantity after each name
    counts = (len(items), sum(i["quantity"] or 0 for i in items))
    if f["title"] is None or not items or len(remarks) > 1 or numbered or (count is not None and count not in counts):
        return None
    for key in f:
        f[key] = f[key] if f[key] is not None else above.get(key, loose.get(key))
    f["items"] = items
    # a row crossed off whole: its item is given, struck, but its name was read with the pen painted out of it; and
    # a row of the list that holds print where nothing, or only a piece, was read (a pen of any colour through it,
    # first and last row too): an item may be missing or cut short, and nothing here can tell which
    said = ([f"item(s) {penned} were read from under a pen line drawn through the whole row: words of the name may be "
             "lost or wrong"] if penned else []) + \
        ([f"{len(page['lost_rows'])} row(s) of the list hold print that was not read, or a long line drawn through their "
          "letters (crossed off whole by a pen?): an item may be missing, not marked struck, or its name cut short or "
          "misread"] if page.get("lost_rows") else [])
    checks = [{"name": "item_names", "passed": False, "detail": "; ".join(said)}] if said else []
    return {"fields": f, "checks": checks, "extra": {}, "page": page.get("page", 1), "list_key": "items", "rows": places}


def _labels(texts: list, f: dict, service: bool = True, numbers: bool = True) -> bool:
    """Take what a row's pieces say of the slip into `f` (a value already taken stays); whether any piece was a
    labelled value of the slip. `service`: a word of how the order is served counts ("Take Away" is a remark or
    part of a dish's name inside the list); `numbers`: so does a number with only its "#" ("(#990011)" above the
    title is the seller's, not the order's)."""
    found = False
    pieces: list = []
    for text in texts:  # a label read apart from its value ("By :" and the name beside it, "Table #" and "13C") is one piece
        if pieces and (_BARE_LABEL.fullmatch(pieces[-1].strip()) or (_label_of(pieces[-1]) or ("", "x"))[1] == "") and _label_of(text) is None:
            pieces[-1] = pieces[-1].strip() + " " + text
        else:
            pieces.append(text)
    # two labels read as one line ("Table: 12   Pax: 4") are two pieces
    pieces = [part for text in pieces for part in (_INNER.split(text) if any(p.match(text.strip().lstrip(_LEAD)) for _, p in _LABELS) else [text])
              if part.strip()]
    for text in pieces:
        bare = _bare(text)
        label = _label_of(text)
        after = _GUESTS_AFTER.match(bare)
        if label or after:
            found = True
            key, value = label or ("guests", after.group(1))
            if key == "guests" and value:
                value = float(re.match(r"\d+", value).group())
            elif key == "date" and value:
                rest = re.fullmatch(_TIME, value[re.match(_A_DAY, value, re.I).end():].strip(_MARKS + ","), re.I)
                if rest and f.get("time") is None:
                    f["time"] = " ".join(rest.group(0).split())
                value = _day(value)
            elif key == "time":
                value = " ".join(value.split())
            if value not in (None, "") and f.get(key) is None:
                f[key] = value
            continue
        m = _BARE_NUMBER.match(text.strip()) if numbers else None
        if m and re.search(r"\d", m.group(1)):
            found = True
            f["order_number"] = f.get("order_number") or m.group(1)
            continue
        m = _SERVICE.search(bare) if service else None
        if m and len(bare.split()) <= 5:
            found = True
            f["service_type"] = f.get("service_type") or " ".join(w.capitalize() for w in re.split(r"[ -]+", m.group(0)))
    return found
