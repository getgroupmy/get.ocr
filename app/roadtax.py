"""The Malaysian road tax disc (Lesen Kenderaan Motor, LKM), read by the shape of what it prints.

The disc has no labels: a plate number, the expiry in large print ("24 MAC" over "2023"), the
period as two runs of eight digits (25032022 24032023), the engine capacity, the fee after "RM",
the region and the class of use, and a serial number. Each is taken by its shape, no model is
asked, and the large expiry is checked against the period.

The MyJPJ app shows the licence in two ways, and both are read: a picture of the disc with the
word "BERKUATKUASA" (in force) or "TIDAK BERKUATKUASA" under it, and a screen of labels with the
owner's name and the dates beside "Tarikh Mula" and "Tarikh Luput". `layout` says whether a page
shows the disc's face or the app's display. What the page says of itself is kept beside what its
date says (`shown_in_force`, checked by `status_agrees`): a licence can be withdrawn before it
runs out, and a screenshot can be old."""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

from . import headings

TITLE = re.compile(r"lesen\s*kenderaan\s*motor", re.I)
MONTHS = {m: n for n, names in enumerate(
    ("JAN", "FEB", "MAC MAR", "APR", "MEI MAY", "JUN", "JUL", "OGO OGOS AUG", "SEP SEPT", "OKT OCT", "NOV", "DIS DEC"), 1)
    for m in names.split()}
_PLATE = re.compile(r"[A-Z]{1,4}\s?\d{1,4}\s?[A-Z]{0,2}")
_PERIOD = re.compile(r"(?<!\d)([0-3]\d)([01]\d)(20\d{2})\s*([0-3]\d)([01]\d)(20\d{2})(?!\d)")
_DAY_MONTH = re.compile(r"(\d{1,2})\s*([A-Z]{3,4})")
_FEE = re.compile(r"RM\s*(\d{1,5})\s*[.,\s]\s*(\d{2})(?!\d)")
_NOT_A_DISC = re.compile(r"PERAKUAN\s*PENDAFTARAN|SIJIL\s*PEMILIKAN|INSUR|TAKAFUL|SCHEDULE|JADUAL")  # these name the licence too
_REGIONS = ("SEMENANJUNG", "SABAH", "SARAWAK", "LABUAN", "LANGKAWI", "PANGKOR")
_USES = re.compile(r"PERSENDIRIAN|PERDAGANGAN|SYARIKAT|TEKSI|KERETA SEWA|SEWA PANDU|E-?HAILING|BAS|LORI|MOTOSIKAL|KERAJAAN")


def _iso(day: str, month: str, year: str) -> Optional[str]:
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return None


def _height(line: dict) -> float:
    ys = [p[1] for p in line["box"]]
    return max(ys) - min(ys)


_REGION = re.compile(r"\w?EMENANJUNG|SABAH|SARAWAK|LABUAN|LANGKAWI|PANGKOR")  # the first letter is often lost at the disc's edge
_ANY_FEE = re.compile(r"RM\s*\d{2,6}")  # so is the fee's small point
# which a page is, as `document_layout` says it
LAYOUTS = {"road_tax_disc": "Road tax disc (the disc's face, on paper or as a picture of it)",
           "road_tax_digital": "Digital road tax as the MyJPJ app shows it (e-LKM)"}
_IN_FORCE, _NOT = "BERKUATKUASA", "TIDAK"  # the app's word for a licence in force, and what stands before it for one that is not
_BESIDE_STATUS = ("STATUS", "LKM", "LESEN")  # what else a short line that holds the word may hold
_DATE_LABEL = re.compile(r"(?P<period_start>TARIKH\s*MULA|START\s*DATE)|(?P<expiry_date>TARIKH\s*(?:LUPUT|TAMAT)|EXPIRY\s*DATE)")
_DATE = re.compile(r"(?<!\d)(\d{1,2})[/\-.](\d{1,2})[/\-.](20\d{2})(?!\d)")
_INSURER = re.compile(r"INSUR|TAKAFUL|POLISI|POLICY|ASSURANCE")  # the screen prints the insurance's two dates under these
_NUMBER_LABEL = re.compile(r"(?:NO|NOMBOR)\b\.?\s*(?:PENDAFTARAN\s*)?KENDERAAN\W*|NO\b\.?\s*PENDAFTARAN\W*")
_MONTH_YEAR = re.compile(r"(?:%s)\s?20\d{2}" % "|".join(MONTHS))  # "NOV 2026" has a plate's shape, and is a plate only now and then
# what the app's screen of labels shows of itself: a short line of its own, not the app's name in a sentence
_SCREEN = re.compile(r"\W*(?:SEMAKAN\b(?:\s+\S+){0,4}|KEPUTUSAN\s*CARIAN)\W*")
_HEAD_TRIM = re.compile(r"^\W*SEMAKAN\b\W*|(?:\W+|^)(?:E-?)?LKM\W*$", re.I)  # the screen's heading is "Semakan Lesen Kenderaan Motor (LKM)"
# what stands where a name would and is none: another label, or the screen's words for nothing to show
_NO_NAME = re.compile(r"(?:NO|NOMBOR|TARIKH|STATUS|ALAMAT|JENIS|TIADA|TIDAK|MAKLUMAT|KENDERAAN|NAMA)\b|.*\b(?:KENDERAAN|MAKLUMAT)$"
                      r"|.*KAD\s*PENGENALAN")
_NAME = re.compile(r"[A-Z][A-Z .'/@&()\-]{2,60}")
_SUMMONS = re.compile(r"\bSAMAN\b|KOMPAUN|SUMMONS|COMPOUND|NOTIS\s*KESALAHAN")
_PAID = re.compile(r"RESIT|RECEIPT|BAYARAN|\bRM\s*\d")  # a receipt for the licence's fee prints the same two dates


def is_disc(lines: list[dict]) -> bool:
    """Whether a page is a road tax disc, for naming it. The disc is known by its shape: the
    period as two runs of eight digits beside a fee, a region or a class of use, on a page that
    holds little else. That holds in whatever holder it is kept (an insurer's prints its name
    beside it). Or by its heading standing as a line of its own, with the period or the expiry in
    large print. A summons or a circular that mentions "Lesen Kenderaan Motor" is neither."""
    if not lines or len(lines) > 45:
        return False
    texts = [" ".join(ln["text"].upper().split()) for ln in lines]
    whole = " ".join(texts)
    period = _PERIOD.search(whole)
    if period and (_FEE.search(whole) or _ANY_FEE.search(whole) or _REGION.search(whole) or _USES.search(whole)):
        return True
    if re.search(r"PERAKUAN\s*PENDAFTARAN|SIJIL\s*PEMILIKAN", whole):  # the certificate prints the licence's rate
        return False
    # the licence as JPJ shows it on a screen, which stands in for the disc: its name, a number plate, when it runs
    # out. A summons for a licence that ran out prints all three, and is a summons; so does a receipt for its fee.
    # The name counts only as a heading: an insurer's cover note and a reminder say it in a sentence.
    if re.search(r"TARIKH\s*(?:LUPUT|TAMAT)|EXPIRY\s*DATE", whole) and not _SUMMONS.search(whole) and not _PAID.search(whole) \
            and _headed(lines) and any(len(t.replace(" ", "")) >= 4 for _, t in _plates(_texts(lines))):
        return True
    titled = any(headings.is_title(ln["text"], ("lesenkenderaanmotor",)) for ln in lines)
    large = any(m and m.group(2) in MONTHS for m in (_DAY_MONTH.fullmatch(t) for t in texts)) \
        and any(re.fullmatch(r"20\d{2}", t) for t in texts)
    return bool(titled and (period or large))


def _texts(lines: list[dict]) -> list:
    return [(ln, " ".join(ln["text"].upper().split())) for ln in lines]


def _large(texts: list) -> Optional[str]:
    """The expiry in large print: a day and month, with the year on a line of its own."""
    printed = None
    years = [t for _, t in texts if re.fullmatch(r"20\d{2}", t)]
    for _, t in texts:
        m = _DAY_MONTH.fullmatch(t)
        if m and m.group(2) in MONTHS and years:
            printed = _iso(m.group(1), str(MONTHS[m.group(2)]), years[0])
    return printed


def _span(line: dict) -> tuple:
    xs = [p[0] for p in line["box"]]
    return min(xs), max(xs)


def _mid(line: dict) -> float:
    ys = [p[1] for p in line["box"]]
    return (min(ys) + max(ys)) / 2


def _level(line: dict, texts: list) -> list:
    """The lines that stand level with a line, from the left: a label's value is one of them."""
    mid, height = _mid(line), _height(line)
    return sorted(((other, u) for other, u in texts if other is not line and abs(_mid(other) - mid) < height),
                  key=lambda pair: _span(pair[0])[0])


def _value(label: dict, texts: list) -> Optional[tuple]:
    """A label's value: the nearest line that starts to its right, level with it. None where that line is another
    date's label: a value two cells away belongs to that label, not to this one."""
    right = _span(label)[1] - _height(label) / 2
    for other, u in _level(label, texts):
        if _span(other)[0] < right or not re.search(r"\w", u):  # a colon read as a line of its own is no value
            continue
        return None if _DATE_LABEL.search(u) else (other, u)
    return None


def _plates(texts: list) -> list:
    """The lines that have a number plate's shape. A month with a year ("NOV 2026", on a reminder of when the
    licence runs out) has it too, and such plates exist: it is one only on the disc, which prints its dates as
    digits, or beside the label of the vehicle's number."""
    found = [(ln, t) for ln, t in texts if _PLATE.fullmatch(t)]
    if not any(_MONTH_YEAR.fullmatch(t) for _, t in found) or any(_PERIOD.search(t) for _, t in texts):
        return found
    # by its text, not by the line: the screen prints the number again as a line of its own, over the licence's dates
    labelled = {v[1].replace(" ", "") for v in (_value(ln, texts) for ln, t in texts if _NUMBER_LABEL.fullmatch(t)) if v}
    # or after it on its own line, where the label and its value are read as one ("No Kenderaan : JUN 2045")
    labelled |= {t[m.end():].replace(" ", "") for m, t in ((_NUMBER_LABEL.match(t), t) for _, t in texts) if m and t[m.end():]}
    return [(ln, t) for ln, t in found if not _MONTH_YEAR.fullmatch(t) or t.replace(" ", "") in labelled]


def _headed(lines: list) -> bool:
    """Whether the licence's name stands as a heading: a line of its own, or two lines one under the other, as
    the app's screen prints it ("Semakan Lesen" over "Kenderaan Motor (LKM)"). A sentence that says the name
    ("Sila perbaharui Lesen Kenderaan Motor anda") is no heading, nor is a label."""
    def named(text: str) -> bool:
        return headings.is_title(_HEAD_TRIM.sub("", _HEAD_TRIM.sub("", text)), ("lesenkenderaanmotor",))
    for ln in lines:
        if named(ln["text"]):
            return True
        (x0, x1), foot, height = _span(ln), max(p[1] for p in ln["box"]), _height(ln)
        under = [o for o in lines if o is not ln and _mid(o) > foot and headings.top(o) - foot <= 2 * height
                 and _span(o)[0] < x1 and _span(o)[1] > x0]
        if under and named(ln["text"] + " " + min(under, key=headings.top)["text"]):
            return True
    return False


def _one_off(read: str, word: str) -> bool:
    """Whether a word was read as `word` or with one letter wrong, lost or added."""
    if read == word:
        return True
    if abs(len(read) - len(word)) > 1:
        return False
    i = next((n for n, (a, b) in enumerate(zip(read, word)) if a != b), min(len(read), len(word)))
    return read[i + 1:] == word[i + 1:] or read[i:] == word[i + 1:] or read[i + 1:] == word[i:]


def _shown(texts: list) -> list:
    """What the page says of the licence: `_status` without the lines it was said on."""
    return [said for _, said in _status(texts)]


def _status(texts: list) -> list:
    """What the page says of the licence, once for each short line that holds the app's status word, with that line: True for
    "BERKUATKUASA" (in force), False for "TIDAK BERKUATKUASA". The word is taken where a short line holds it
    ("Status : Berkuatkuasa", a bullet before it, a letter misread), not in a sentence ("Lesen ini berkuatkuasa
    dari tarikh di atas"), and not beside words that may turn its meaning. "TIDAK" read as a line of its own, at
    the word's left or right over it (a narrow screen wraps the two words), still says the licence is not in force."""
    found = []
    for ln, t in texts:
        if len(t) > 40 or "KUA" not in t:
            continue
        words = re.findall(r"[A-Z0-9]+", re.sub(r"BERKUAT\s+KUASA", _IN_FORCE, t))
        joined = [n for n, w in enumerate(words) if w.startswith(_NOT) and _one_off(w[len(_NOT):], _IN_FORCE)]  # read as one word
        status = joined or [n for n, w in enumerate(words) if _one_off(w, _IN_FORCE)]
        if len(words) > 4 or len(status) != 1:
            continue
        rest = [w for n, w in enumerate(words) if n != status[0]]
        nots = [w for w in rest if _one_off(w, _NOT)]
        if any(w not in _BESIDE_STATUS for w in rest if w not in nots):
            continue
        (x0, x1), top, height = _span(ln), headings.top(ln), _height(ln)
        before = [u for other, u in _level(ln, texts) if _span(other)[0] < x0]
        mine = [other for other, u in _level(ln, texts) if _span(other)[0] < x0]  # the status word's own label: shared by a wrap
        # where the word has its own label ("Status LKM"), a "TIDAK" over it with a label of its own is another
        # row's value ("Senarai Hitam  TIDAK"), not the first half of the word wrapped
        own_label = any(w not in nots for w in rest) or any(not _one_off(re.sub(r"\W", "", u), _NOT) for u in before)
        over = [u for other, u in texts if other is not ln and _mid(other) < top and top - _mid(other) <= 1.5 * height
                and _span(other)[0] < x1 and _span(other)[1] > x0
                and not (own_label and any(_span(o)[0] < _span(other)[0] and o not in mine for o, _ in _level(other, texts)))]
        found.append((ln, not (joined or nots or any(_one_off(re.sub(r"\W", "", u), _NOT) for u in before + over))))
    return found


def _rows(labels: list) -> list:
    """Labels in the order a page is read: row by row, each row from the left, however its lines were given."""
    rows: list = []
    for label in sorted(labels, key=lambda lb: _mid(lb["line"])):
        if rows and abs(_mid(label["line"]) - _mid(rows[-1][0]["line"])) < _height(rows[-1][0]["line"]):
            rows[-1].append(label)
        else:
            rows.append([label])
    return [label for row in rows for label in sorted(row, key=lambda lb: _span(lb["line"])[0])]


def _date_labels(texts: list) -> list:
    """Each "Tarikh Mula" and "Tarikh Luput" of a page with the date that is its own: the one after it on its
    line, or the nearest value beside it. A date further along the row ("Dikemaskini 04/12/2026") is another's.
    A label begins its line: "Sila perbaharui sebelum tarikh luput" is a sentence, and holds no date of its own."""
    labels = []
    for ln, t in texts:
        found = list(_DATE_LABEL.finditer(t))
        if found and re.search(r"\w", t[:found[0].start()]):
            continue
        for m, following in zip(found, found[1:] + [None]):
            own = t[m.end():following.start() if following else len(t)]
            if not re.search(r"\w", own) and following is None:
                value = _value(ln, texts)
                own = value[1] if value else ""
            day = _DATE.search(own)
            labels.append({"line": ln, "text": t, "name": m.lastgroup, "date": _iso(*day.groups()) if day else None})
    return _rows(labels)


def _alone(line: dict, texts: list) -> bool:
    """Whether a line stands as one of its own: nothing at its left on its row, as a value has its label. A line
    at its left counts only where each stands within the other's height (the vehicle's number printed large, or
    set a little off the rows, reaches the row beside it), and a date's label or a date at its left is another
    row's, never the label of a number. Nor is a mark with no word in it (the app's car icon before the number,
    read as "=" or "o"): a label holds a word of two letters at least."""
    mid, height, x0 = _mid(line), _height(line), _span(line)[0]
    return not any(_span(other)[0] < x0 and abs(_mid(other) - mid) < min(height, _height(other))
                   and not _DATE_LABEL.search(u) and not _DATE.search(u) and re.search(r"\w{2}", u)
                   for other, u in texts if other is not line)


def _labelled(texts: list, seen: Optional[list] = None) -> dict:
    """The licence on a screen of labels: "Tarikh Mula" and "Tarikh Luput" each with its date beside it, and the
    owner's name beside "Nama".

    The screen prints such a pair twice: the insurance's, under the insurer's name, and the licence's own, under
    the vehicle's number. The licence's is answered, and only as a pair: half of one is never completed from the
    other, a date of the insurance is never answered (a screenshot cut off above the licence's pair gives no
    date), and a start that is not before its expiry is no pair. Each pair's foot, and whether it is the
    insurance's, is added to `seen` where it is given."""
    labels = _date_labels(texts)
    if not any(lb["date"] for lb in labels):
        return {}
    numbers = [(ln, t) for ln, t in _plates(texts) if len(t.replace(" ", "")) >= 4 and _alone(ln, texts)]
    is_number = {id(ln) for ln, _ in numbers}
    pairs: list = []
    for label in labels:
        last = pairs[-1] if pairs else None
        parted = last is not None and any(_mid(last[0]["line"]) < _mid(n) < _mid(label["line"]) for n, _ in numbers)
        if label["name"] == "expiry_date" and last and len(last) == 1 and last[0]["name"] == "period_start" and not parted:
            last.append(label)
        else:
            pairs.append([label])
    # the lines of the dates' rows; a number of a line of its own that a row's tall print reaches is not one of them
    dated = ({id(lb["line"]) for lb in labels} | {id(o) for lb in labels for o, _ in _level(lb["line"], texts)}) - is_number

    def above(pair: list) -> list:  # what stands over a pair that is no date, the nearest first
        top = min(_mid(lb["line"]) for lb in pair)
        return sorted(((ln, t) for ln, t in texts if id(ln) not in dated and _mid(ln) < top), key=lambda p: -_mid(p[0]))

    def insurances(pair: list) -> bool:  # going up from a pair, the insurer is met before the vehicle's number
        if any(_INSURER.search(lb["text"]) for lb in pair):
            return True
        for ln, t in above(pair):
            if id(ln) in is_number:
                return False
            if _INSURER.search(t):
                return True
        return False

    def under_number(pair: list) -> bool:  # the vehicle's number stands over the pair, with another line between at most
        top = min(_mid(lb["line"]) for lb in pair)
        over = [_mid(n) for n, _ in numbers if _mid(n) < top]
        if not over:
            return False
        number = max(over)
        others = [p for p in own if p is not pair]
        # no other pair between the number and this one, and every other pair above the number: a line between
        # ("PERODUA MYVI") then cannot be an insurer without an insurer's word, heading a pair of its own
        if not all(max(_mid(lb["line"]) for lb in p) < number for p in others):
            return False
        # each pair above the number is headed by a line of its own that is neither the number nor its label's row nor
        # the licence's word: the insurer's name, however it is written
        for p in others:
            over = above(p)
            if not over or id(over[0][0]) in is_number or re.search(r"\bLKM\b|LESEN|KENDERAAN", over[0][1]) \
                    or any(_span(o)[0] < _span(over[0][0])[0] for o, _ in _level(over[0][0], texts)):
                return False
        return True

    own = [pair for pair in pairs if not insurances(pair)]
    if seen is not None:
        seen.extend((max(_mid(lb["line"]) for lb in pair), pair not in own) for pair in pairs)
    numbered = [pair for pair in own if above(pair) and id(above(pair)[0][0]) in is_number]
    if not numbered and len(own) > 1:  # a lone pair is taken as before
        numbered = [pair for pair in own if under_number(pair)]
    chosen = numbered[0] if len(numbered) == 1 else own[0] if len(own) == 1 and not numbered else None
    if chosen is not None and not numbered:
        # a lone pair with the vehicle's number repeated under it is the insurance's, whatever its insurer is called
        foot = max(_mid(lb["line"]) for lb in chosen)
        whole = [t.replace(" ", "") for _, t in texts]
        if any(_mid(n) > foot and sum(t.replace(" ", "") in u for u in whole) >= 2 for n, t in numbers):
            chosen = None
    f = {lb["name"]: lb["date"] for lb in chosen or [] if lb["date"]}
    if len(f) == 2 and f["period_start"] >= f["expiry_date"]:
        f = {}
    if f:  # only where the dates show it is that screen: "Nama" stands on many a paper
        first = min(_mid(lb["line"]) for lb in labels)
        names = [(ln, t) for ln, t in texts if re.fullmatch(r"NAMA(?:\s*PEMILIK)?\s*:?", t) and _mid(ln) < first]
        if names:
            label = min(names, key=lambda p: _mid(p[0]))  # the owner's stands first; the insurer's has a "Nama" too
            value = _value(label[0], texts)
            beside = [u for o, u in _level(label[0], texts) if _NAME.fullmatch(u) and len(u.split()) >= 2]
            headed = any(_INSURER.search(t) for ln, t in texts if _mid(ln) < _mid(label[0]) - _height(label[0]))
            if value and beside == [value[1]] and not headed and not _NO_NAME.match(value[1]) \
                    and not TITLE.search(value[1]) and not _INSURER.search(value[1]):
                f["owner_name"] = " ".join(value[0]["text"].split())  # as the page prints it
    return f


def _licence_shown(texts: list) -> list:
    """`_shown`, without a status word that stands in the insurance's section of a screen of labels: under the
    insurance's pair, with no pair of the licence's between."""
    seen: list = []
    _labelled(texts, seen)
    said = []
    for ln, shown in _status(texts):
        feet = [(foot, insured) for foot, insured in seen if foot < _mid(ln)]
        if not (feet and max(feet)[1]):
            said.append(shown)
    return said


def layout(lines: list[dict]) -> Optional[str]:
    """Which a page is, as one of `LAYOUTS`: the disc's face, or the licence as the MyJPJ app shows
    it. None where the page shows neither. The app's picture of the disc has the disc's shape and
    is known by its status word under it; a screenshot cut off above that word reads as the disc, which
    is why the disc's label does not claim paper. The app's screen of labels is known by its two dates
    under a line of the screen's own ("Semakan ...", "Keputusan Carian"), on a page that is no receipt
    for the fee: a renewal slip and an insurer's cover note print two labelled dates too."""
    texts = _texts(lines)
    disc = any(_PERIOD.search(t) for _, t in texts) or _large(texts)
    screen = any(_SCREEN.fullmatch(t) for _, t in texts)
    # the status word is the app's only beside the disc's marks or the screen's own line: a renewal slip prints a
    # "Status" row too
    if _licence_shown(texts) and (disc or screen):
        return "road_tax_digital"
    if disc:
        return "road_tax_disc"  # the same two marks `parse` reads the disc by
    dates = _labelled(texts)
    if "period_start" in dates and "expiry_date" in dates and screen \
            and not _PAID.search(" ".join(t for _, t in texts)):
        return "road_tax_digital"
    return None


def parse(pages: list[dict], today: Optional[date] = None) -> Optional[dict]:
    """The disc's fields and checks, or None when the pages are not a road tax disc."""
    for page in pages:
        lines = page.get("lines") or []
        whole = " ".join(ln["text"].upper() for ln in lines)
        # the heading is often folded away or cut off: the disc is then known by what only it prints
        if not is_disc(lines) and (not TITLE.search(whole) or _NOT_A_DISC.search(whole)):
            continue
        f: dict = {}
        texts = _texts(lines)
        plates = [ln for ln, _ in _plates(texts)]
        if plates:
            f["plate_number"] = max(plates, key=_height)["text"].upper().replace(" ", "")
        for ln, t in texts:
            m = _PERIOD.search(t)
            if m and "period_start" not in f:
                f["period_start"], f["expiry_date"] = _iso(*m.group(1, 2, 3)), _iso(*m.group(4, 5, 6))
            m = _FEE.search(t)
            if m and "amount" not in f:
                f["amount"], f["currency"] = m.group(1) + "." + m.group(2), "MYR"
                cc = re.match(r"(\d{2,5})\s*[A-Z]", t)
                if cc:
                    f["engine_capacity_cc"] = cc.group(1)
            if t in _REGIONS:
                f["region"] = t
            elif _USES.fullmatch(t):
                f["usage_class"] = t
        printed = _large(texts)
        serials = [t for _, t in texts if re.fullmatch(r"\d{8,10}", t)]
        if serials:
            # the one read most often, then the longest, then the first as the disc is read (not whichever a set gives first)
            f["serial_number"] = max(dict.fromkeys(serials), key=lambda s: (serials.count(s), len(s)))
        if "expiry_date" not in f and not printed:
            labels = _date_labels(texts)
            if labels and not any(_value(lb["line"], texts) or _DATE.search(lb["text"]) for lb in labels) \
                    and any(_DATE.search(u) for lb in labels for o, u in _level(lb["line"], texts) if _span(o)[1] < _span(lb["line"])[0]):
                # no label has a value at its right, and a date stands at the left of one: the page is upside down,
                # and answering None lets the caller read it the other way up
                continue
            f.update(_labelled(texts))  # the licence on a screen of labels
        if not f.get("plate_number") and not f.get("expiry_date") and not printed:
            continue
        checks = []
        if printed and f.get("expiry_date"):
            checks.append({"name": "expiry_matches", "passed": printed == f["expiry_date"],
                           "detail": f"the expiry in large print is {printed}, the period ends {f['expiry_date']}"})
        f.setdefault("expiry_date", printed)
        extra: dict = {}
        if f.get("expiry_date"):
            extra["expired"] = date.fromisoformat(f["expiry_date"]) < (today or date.today())
        shown = set(_licence_shown(texts))
        if len(shown) == 1:  # a page that says both says neither
            extra["shown_in_force"] = shown.pop()
            if "expired" in extra:
                says = "in force" if extra["shown_in_force"] else "not in force"
                checks.append({"name": "status_agrees", "passed": extra["shown_in_force"] != extra["expired"],
                               "detail": f"the page shows the licence as {says}, and its expiry date {f['expiry_date']} "
                                         f"has {'passed' if extra['expired'] else 'not passed'}"})
        return {"fields": f, "checks": checks, "extra": extra, "page": page.get("page", 1)}
    return None
