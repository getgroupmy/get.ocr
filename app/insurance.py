"""A motor insurance or takaful schedule, cover note or certificate, read by its labels.

Insurers lay their schedules out differently but use one vocabulary: a policy or cover note
number, the insured, the vehicle's registration, chassis and engine numbers, the period, the sum
insured, and a column of premium, discount, tax and stamp duty that ends in a total. Each value is
looked for beside its label, then under it, and is only taken when it has the shape that value
must have (a registration number, an amount, a date). No model is asked.

Whether the cover extends to e-hailing is read too: schedules print it as an extra cover.

The vehicle's year, engine capacity and seats and the financier with a claim on it are read where
the paper prints them. A schedule sets these out as a row of labels over a row of values as often
as side by side, so the value is looked for beside its label up to the next label, then under it."""
from __future__ import annotations

import re
from datetime import date
from typing import Callable, Optional

from . import engine, headings

_KNOWN = re.compile(r"insur|takaful|assurance", re.I)
_SCHEDULE = re.compile(r"schedule|jadual|cover\s*note|nota\s*perlindungan|certificate\s*of\s*insurance|sijil\s*insurans|"
                       r"confirmation\s*of\s*purchase|polisi|policy", re.I)
_CERTIFICATE = re.compile(r"certificate\s*of\s*(?:insurance|takaful)|sijil\s*(?:insurans|takaful)|cover\s*note|nota\s*perlindungan", re.I)
_PREMIUM = re.compile(r"premium|contribution|caruman", re.I)
E_HAILING = re.compile(r"e\s*-?\s*hail|private\s*hire\s*car|kereta\s*sewa\s*persendirian", re.I)
MONTHS = {m: n for n, names in enumerate(
    ("JAN JANUARY JANUARI", "FEB FEBRUARY FEBRUARI", "MAC MAR MARCH", "APR APRIL", "MEI MAY", "JUN JUNE", "JUL JULY JULAI",
     "OGO OGOS AUG AUGUST", "SEP SEPT SEPTEMBER", "OKT OCT OCTOBER OKTOBER", "NOV NOVEMBER", "DIS DEC DECEMBER DISEMBER"), 1)
    for m in names.split()}
_DAY = r"(?<!\d)(\d{1,2})\s*[-/. ]\s*(\d{1,2}|[A-Za-z]{3,9})\s*[-/. ]\s*((?:19|20)\d{2})(?!\d)"
_ISO_DAY = r"(?<!\d)((?:19|20)\d{2})-(\d{2})-(\d{2})(?!\d)"
_MONEY = r"(?<![\d.,])(\d{1,3}(?:[,.]\d{3})+|\d+)[.,](\d{2})(?![\d,.])"
_PLATE = r"\b([A-Z]{1,3}\s?\d{1,4}\s?[A-Z]{0,2})\b"


def _iso(day: str, month: str, year: str) -> Optional[str]:
    month = month.upper()
    number = MONTHS.get(month) if not month.isdigit() else int(month)
    try:
        return date(int(year), int(number), int(day)).isoformat() if number else None
    except (ValueError, TypeError):
        return None


def _money(text: str, last: bool = True) -> Optional[str]:
    found = re.findall(_MONEY, text)
    if not found:
        return None
    whole, cents = found[-1 if last else 0]
    return whole.replace(",", "").replace(".", "") + "." + cents


def _clean(text: str) -> str:
    return re.sub(r"^[\s:;.\-/]+", "", text).strip()


def _number(text: str) -> Optional[str]:  # a policy or cover note number
    for m in re.finditer(r"[A-Z0-9][A-Z0-9/\-]{5,30}", _clean(text)):
        if sum(ch.isdigit() for ch in m.group(0)) >= 4 and not re.fullmatch(r"\d{1,2}[-/]\d{1,2}[-/]\d{2,4}", m.group(0)):
            return m.group(0).strip("-/")
    return None


def _plate(text: str) -> Optional[str]:
    m = re.match(_PLATE + r"(?![\-/\d])", _clean(text).upper())  # the value itself, not a code that starts like one
    v = m.group(1).replace(" ", "") if m else None
    return v if v and any(ch.isdigit() for ch in v) and any(ch.isalpha() for ch in v) else None


def _code(least: int, most: int) -> Callable:
    def check(text: str) -> Optional[str]:
        for token in re.findall(r"[A-Z0-9][A-Z0-9\-]{%d,%d}" % (least - 1, most - 1), _clean(text).upper()):
            if any(ch.isdigit() for ch in token) and sum(ch.isalpha() for ch in token) >= 1:
                return token
        return None
    return check


def _identity(text: str) -> Optional[str]:
    m = re.search(r"(?<!\d)(\d{6})\s?-?\s?(\d{2})\s?-?\s?(\d{4})(?!\d)", text)
    return "".join(m.groups()) if m else None


_NOT_A_NAME = re.compile(r"KENDERAAN|VEHICLE|DRIVER|PEMANDU|JADUAL|SCHEDULE|POLICY|POLISI|INSUR|TAKAFUL|PRIVATE|COMPREHENSIVE|"
                         r"\b(?:TAMAN|JALAN|JLN|KAMPUNG|KG|LORONG|BLOK|BANDAR|TINGKAT|NAME|NAMA|ADDRESS|ALAMAT|DETAILS)\b")


def _name(text: str) -> Optional[str]:
    text = _clean(text)
    return text if re.fullmatch(r"[A-Z][A-Z .'/@&()\-]{4,60}", text) and len(text.split()) >= 2 and not _NOT_A_NAME.search(text) \
        else None


def _words(text: str) -> Optional[str]:
    text = _clean(text)
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9 .,'/&()\-]{2,70}", text) or text.endswith("/") or re.search(r"\bRM\b", text):
        return None  # the end of a label in two languages, not a value
    return text if re.search(r"[A-Z]{3}", text) and not re.fullmatch(r"[A-Z0-9]{11,20}", text) else None


def _percent(text: str) -> Optional[str]:
    m = re.search(r"(\d{1,3}(?:\.\d{1,2})?)\s*%", text)
    return m.group(1) if m else None


# field -> (label, what the value must look like)
LABELS: list[tuple[str, str, Callable]] = [
    ("policy_number", r"policy\s*(?:/\s*endorsement\s*)?n(?:o|umber)\b\.?|no\.?\s*polisi|nombor\s*polisi|no\.?\s*sijil|certificate\s*no\.?|"
                      r"rujukan\s*sijil|certificate\s*ref\.?\s*no\.?", _number),
    ("cover_note_number", r"(?:e-?)?cover\s*note\s*no\.?|no\.?\s*nota(?:\s*perlindungan)?|e-?c/?note\s*no\.?", _number),
    ("insured_name", r"the\s*insured|pemegang\s*polisi|policy\s*holder|insured\s*name|name\s*of\s*insured|participant(?:\s*name)?"
                     r"|\binsured\b|\bpemunya\b|yang\s*diinsuranskan", _name),
    ("id_number", r"i\.?\s?c\.?\s*no\.?|nric(?:\s*no\.?)?|no\.?\s*kad\s*pengenalan|new\s*i/?c\s*no\.?|no\.?\s*k/?p(?:\s*baru)?", _identity),
    ("plate_number", r"veh\w{3,5}(?:/trailer)?\s*reg\w*\.?(?:/trailer)?(?:\s*no\.?)?|reg(?:istration|n)\.?\s*no\.?|"
                     r"no\.?\s*pendaftaran(?:\s*kend\w*)?|vehicle\s*no\.?|index\s*mark", _plate),
    ("chassis_number", r"chassis\s*(?:no|number)\.?|no\.?\s*c[h]?as[ie]s|nombor\s*casis|chassis\b", _code(11, 20)),
    ("engine_number", r"engine(?:/motor)?\s*(?:no|number)\.?|no\.?\s*enjin(?:/motor)?|nombor\s*enjin|engin[ea]\b", _code(5, 16)),
    ("make_model", r"make\s*(?:&|and)\s*(?:type\s*of\s*body|model(?:\s*of\s*vehicle)?)|buatan\s*(?:&|dan)\s*(?:jenis\s*badan|model)|"
                   r"make\s*of\s*vehicle|\bmake\b|\bmodel\b", _words),
    ("cover_type", r"type\s*of\s*cover|jenis\s*perlindungan|cover\s*type|perlindungan\s*yang\s*diberi", _words),
]
# the premium column: label -> field; the amount is the last one on the label's row
AMOUNTS: list[tuple[str, str]] = [
    ("sum_insured", r"sum\s*insured|jumlah\s*diinsuranskan|estimated?\s*(?:of\s*)?value|estimate\s*of\s*value|sum\s*covered|"
                    r"nilai\s*anggaran|jumlah\s*perlindungan|agreed\s*value|market\s*value"),
    ("gross_premium", r"gross\s*premium|premium\s*kasar|gross\s*contribution|total\s*\(excluding\s*sst\)"),
    ("basic_premium", r"basic\s*premium|premium\s*asas|basic\s*contribution|premium\s*/\s*premium|^premium\b|^contribution\b"),
    ("service_tax", r"service\s*tax|cukai\s*perkhidmatan|\bsst\b"),
    ("stamp_duty", r"sta[mn]p\s*dut[yi]i?(?!\s*paid)|duti\s*setem(?!\s*(?:telah|dibayar))"),
    ("total_payable", r"total\s*amount\s*(?:due|payable)|total\s*due(?!\s*\(otc\))|jumlah\s*berbayar(?!\s*di)|total\s*\(after\s*rounded\)|"
                      r"total\s*premium|jumlah\s*premium|payable\s*(?:contribution|premium)|amount\s*payable|total\s*payable|"
                      r"total\s*contribution|jumlah\s*pembayaran|^total\b|^jumlah\b"),
    ("ncd_amount", r"\bncd\b|no\s*claim\s*discount|diskaun\s*tanpa\s*tuntutan"),
]


def _year(text: str) -> Optional[str]:
    m = re.fullmatch(r"(?:19[5-9]\d|20[0-4]\d)", text)
    return m.group(0) if m and int(m.group(0)) <= date.today().year + 1 else None


def _cc(text: str) -> Optional[str]:  # "1496", "1,496 CC", "1496.00 cc", "1496SP"
    m = re.fullmatch(r"(\d{1,2},\d{3}|\d{2,5})(?:\.\d{1,2})?\s*(?:c\.?\s?c\.?|s\.?\s?p\.?)?", text, re.I)
    cc = m.group(1).replace(",", "") if m else None
    return cc if cc and 40 <= int(cc) <= 20000 else None


# said of the seats, after the label or after the number: "(including driver)", "termasuk pemandu"
_WITH_DRIVER = r"\(?\s*(?:including|termasuk|incl\.?)\s*(?:the\s*)?(?:driver|pemandu)\s*\)?"


def _seats(text: str) -> Optional[str]:  # "5", "5 seats", "5 (including driver)"
    m = re.fullmatch(r"(\d{1,2})(?:\s*(?:seats?|seaters?|orang|penumpang|persons?|pax))?(?:\s*%s)?" % _WITH_DRIVER, text, re.I)
    return str(int(m.group(1))) if m and 1 <= int(m.group(1)) <= 60 else None


_NONE = re.compile(r"n\W?[/.]?\W?a\W?|nil|tiada|none|not\s*applicable|tidak\s*berkenaan|-+", re.I)
# what the name of a company that finances vehicles holds: a bank, a credit or leasing company, a co-operative
_LENDER = re.compile(r"BANK|BERHAD|\bBHD\b|FINANCE|CREDIT|KREDIT|CAPITAL|LEASING|ISLAMIC|KOPERASI|AMANAH|FINANCIAL|KEWANGAN")


def _financier(text: str) -> Optional[str]:
    """A financier's name: capitals, with a word that the name of a bank or a credit company holds.
    A heading in capitals that happens to stand under the label ("DESCRIPTION OF VEHICLE") is none."""
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9 .,'&()/\-]{3,70}", text) or not _LENDER.search(text):
        return None
    return text if not re.search(r"\bRM\b|\d{4}|SEWA\s*BELI|HIRE\s*PURCHASE|PINJAMAN|\bLOAN\b", text) else None


# The vehicle's own details and the financier: field -> (label, what the value must look like). A label stands
# in Malay, in English or in both ("Tahun Dibuat / Year of Manufacture").
VEHICLE: list[tuple[str, str, Callable]] = [
    ("year_made", r"year\s*of\s*(?:manufacture|make|mfg)\.?|tahun\s*di(?:per)?buat\w*|tahun\s*(?:buatan|pembuatan)", _year),
    ("engine_capacity_cc", r"cubic\s*capacity|keupayaan\s*(?:enjin|padu)|isi\s*padu(?:\s*enjin)?|engine\s*capacity", _cc),
    ("seating_capacity", r"seating\s*capacity|muatan\s*tempat\s*duduk|ruang\s*duduk|bil(?:angan|\.)?\s*tempat\s*duduk|"
                         r"n(?:o|umber)\.?\s*of\s*seats?", _seats),
    ("financier_name", r"hire\s*purchase|sewa\s*beli|hak\s*milik\s*dituntut", _financier),
]
# what a label goes on with, in its own or the other language, before its value: "(CC)", "including driver",
# "Owners / (Pemunya Sewa Beli)", "/Employer's Loan"
_LABEL_TAIL = {
    "year_made": r"manufacture|make",
    "engine_capacity_cc": r"\(?\s*c\.?\s?c\.?\s*\)?",
    "seating_capacity": _WITH_DRIVER,
    "financier_name": r"\(?\s*(?:owners?|company|co\b\.?|leasing|pem\w{3,6}|syarikat|employer'?s?|loan|pinjaman|majikan|oleh)\s*\)?",
}
# what else a schedule prints as a label: a value is never looked for past the next label on its row
_MORE_LABELS = (r"\b(?:occupation|pekerjaan|address|alamat|type\s*of\s*body|jenis\s*badan|trade|business|perniagaan|limitations?|"
                r"had\s*penggunaan|authori[sz]ed|named\s*drivers?|pemandu|excess|ekses|ncd|no\s*claim|period|tempoh|effective|expiry|"
                r"dates?|tarikh|premium|sum\s*insured|jumlah|cover|perlindungan|policy|polisi|certificate|sijil|insured|pemegang|"
                r"agent|ejen|endorsements?|endorsemen|use\s*of\s*vehicle|kegunaan|colou?r|warna|fuel|bahan\s*bakar|class|kelas|"
                r"geran|logbook|registration|pendaftaran|chassis|c[h]?asis|engine|enjin|make|buatan|model|year|tahun|capacity|"
                r"keupayaan|seat(?:s|ing)?|tempat\s*duduk|hire\s*purchase|sewa\s*beli|tonnage|horse\s*power|watt|c\.?c)\b\.?")
_A_LABEL = re.compile("|".join(lb for _, lb, _ in VEHICLE) + "|" + _MORE_LABELS, re.I)
# lines whose label only looks like the one wanted
REJECT = {"plate_number": re.compile(r"\bst\s*reg|business|bus\.?\s*reg|card|kad|perniagaan|service\s*tax|perakuan", re.I),
          "id_number": re.compile(r"old\s*i/?c|lama", re.I)}
FIELDS = ("insurer_name", "policy_number", "cover_note_number", "insured_name", "id_number", "plate_number", "chassis_number",
          "engine_number", "make_model", "cover_type", "period_start", "period_end", "sum_insured", "basic_premium",
          "ncd_percent", "ncd_amount", "gross_premium", "service_tax", "stamp_duty", "total_payable", "currency",
          "year_made", "engine_capacity_cc", "seating_capacity", "financier_name")


def _box(line: dict) -> tuple:
    xs, ys = [p[0] for p in line["box"]], [p[1] for p in line["box"]]
    return min(xs), min(ys), max(xs), max(ys)


# a paper about a motor policy that is not the policy itself
_NOT_THE_POLICY = re.compile(r"claim\s*form|borang\s*tuntutan|notification\s*of\s*claim|renewal\s*notice|notis\s*pembaharuan|"
                             r"proposal\s*form|borang\s*cadangan|quotation|sebut\s*harga", re.I)
# the paper's own name, which a schedule, a certificate or a cover note prints as a title
_NAME = re.compile(r"schedule|jadual|cover\s*note|nota\s*perlindungan|certificate\s*of\s*(?:insurance|takaful)|"
                   r"sijil\s*(?:insurans|takaful)|confirmation\s*of\s*purchase|(?:insurance|insurans|takaful)\s*confirmation", re.I)
_POLICY = re.compile(r"polis[iy]\b|policy", re.I)
# another paper's own name: a page that quotes a policy and is headed as one of these is that paper, not the policy
_OTHER_PAPER = re.compile(r"debit\s*note|credit\s*note|nota\s*(?:debit|kredit)|invoice|invois|receipt|resit|statement|penyata|"
                          r"to\s*whom\s*it\s*may\s*concern|kepada\s*sesiapa\s*yang\s*berkenaan|"
                          r"confirmation\s*of\s*(?:ncd|no\s*claim)|pengesahan\s*(?:ncd|diskaun)", re.I)
# what makes it a MOTOR policy: two different ones of these
_MOTOR = (r"\bmotor\b|kenderaan|\bvehicle", r"private\s*car|kereta|\bteksi\b|\btaxi\b|hire\s*car|motorcycle|motosikal",
          r"chassis|c[h]?asis", r"engine\s*(?:/\s*motor\s*)?n|n[o0]\.?\s*enjin|nombor\s*enjin",
          r"\bncd\b|no\s*claim\s*discount|tanpa\s*tuntutan",
          r"reg(?:istration|n)\.?\s*n|n[o0]\.?\s*pendaftaran|vehicle\s*no|index\s*mark", r"cubic\s*capacity|\bc\.?c\b|seating")
_ENDORSEMENT_WORDS = {"the", "motor", "endorsement", "endorsemen", "pengendorsan", "schedule", "jadual", "application", "slip",
                      "policy", "polisi", "insurance", "insurans", "takaful", "no", "number"}


def is_endorsement(lines: list[dict]) -> bool:
    """Whether a page is an endorsement to a policy: an insurer's paper whose heading says so
    ("MOTOR ENDORSEMENT SCHEDULE", "THE ENDORSEMENT", "JADUAL PENGENDORSAN MOTOR"). A schedule
    that lists which endorsements apply is not one."""
    if not lines or not _KNOWN.search(" ".join(ln["text"] for ln in lines)):
        return False
    foot = max(_box(ln)[3] for ln in lines)
    for ln in lines:
        text = ln["text"].strip()
        words = re.findall(r"[a-z]+", text.lower())
        # a heading stands near the top and is more than the one word: "THE ENDORSEMENT", "ENDORSEMENT 2".
        # The word alone further down is the label of a column that lists which endorsements apply.
        # A label is no heading: a schedule prints "Policy/Endorsement No." over its policy number.
        if headings.is_label(text) or (re.search(r"\bn(?:o|umber)\b", text, re.I) and not any(ch.isdigit() for ch in text)):
            continue
        if 1 <= len(words) <= 5 and any(w in ("endorsement", "endorsemen", "pengendorsan") for w in words) \
                and all(w in _ENDORSEMENT_WORDS for w in words) and text[:1].isupper() \
                and (len(words) >= 2 or any(ch.isdigit() for ch in text)) and _box(ln)[1] < 0.35 * foot:
            return True
    return False


def _says_what_it_is(lines: list[dict], whole: str) -> bool:
    """Whether a page carries the name of an insurer's own paper about a policy: as a title (a short
    line that is no label: "Cover Note No : ..." names nothing), or, on a long page, the word
    policy alone where no line names another paper. An insurer's debit note and receipt, a
    workshop's invoice, a letter about the no-claim discount and a lender's statement all quote a
    policy; each says in its heading what it is."""
    short = [ln["text"] for ln in lines if len(ln["text"].split()) <= 9 and not headings.is_label(ln["text"])]
    if any(_NAME.search(text) for text in short):
        return True
    # a short page has to carry the name itself: "policy" alone stands on many a screen
    return len(lines) >= 12 and bool(_POLICY.search(whole)) and not any(_OTHER_PAPER.search(text) for text in short)


def is_motor(lines: list[dict]) -> bool:
    """Whether a page is a motor insurance or takaful schedule, certificate or cover note, for
    naming it: an insurer's paper of that sort that is about a vehicle. A houseowner's schedule, a
    claim form, a renewal notice, a quotation, an endorsement, and a note, a receipt or a letter
    about a policy are other papers."""
    whole = " ".join(ln["text"] for ln in lines)
    if len(lines) < 5 or not _KNOWN.search(whole) or not _says_what_it_is(lines, whole):
        return False
    if is_endorsement(lines) or any(_NOT_THE_POLICY.search(ln["text"]) and len(ln["text"].split()) <= 6 for ln in lines):
        return False
    return sum(1 for mark in _MOTOR if re.search(mark, whole, re.I)) >= 2


def is_schedule(lines: list[dict]) -> bool:
    whole = " ".join(ln["text"] for ln in lines)
    if len(lines) < 12 or not _KNOWN.search(whole):
        return False
    # a schedule prints a premium column; a certificate of insurance or takaful and a cover note need not
    return bool((_SCHEDULE.search(whole) and _PREMIUM.search(whole) and re.search(_MONEY, whole)) or _CERTIFICATE.search(whole))


def parse(pages: list[dict], today: Optional[date] = None) -> Optional[dict]:
    """The schedule's fields and checks, or None when no page is one."""
    for page in pages:
        lines = page.get("lines") or []
        if not is_schedule(lines) and not is_motor(lines):
            continue
        f = _page(lines, page.get("width") or max(_box(ln)[2] for ln in lines))
        if sum(1 for k in ("policy_number", "cover_note_number", "plate_number", "total_payable", "period_end") if f.get(k)) < 2:
            continue
        whole = " ".join(ln["text"] for ln in lines)
        extra = {"e_hailing": bool(E_HAILING.search(whole))}
        if f.get("period_end"):
            extra["expired"] = date.fromisoformat(f["period_end"]) < (today or date.today())
        return {"fields": f, "checks": [], "extra": extra, "page": page.get("page", 1)}
    return None


def _adds_up(f: dict) -> Optional[bool]:
    try:
        return abs(float(f["gross_premium"]) + float(f["service_tax"]) + float(f["stamp_duty"]) - float(f["total_payable"])) < 0.06
    except (KeyError, ValueError):
        return None


def _settle(f: dict, amounts: list[float]) -> None:
    """The premium column by its arithmetic. A photographed page seldom keeps a label and its
    amount on one level, so the amounts are also found by what they must satisfy: the gross
    premium, the service tax on it (6% or 8%) and the stamp duty (RM 10) come to the total. When
    the amounts read beside their labels do not add up and no such set is on the page, the ones
    that cannot be confirmed are left out."""
    if _adds_up(f):
        return
    seen = sorted(set(round(a, 2) for a in amounts))

    def on_page(v: float) -> bool:
        return any(abs(v - s) < 0.011 for s in seen)
    totals = [float(f["total_payable"])] if f.get("total_payable") else sorted((s for s in seen if s > 50), reverse=True)[:5]
    for total in totals:
        for gross in sorted(seen, reverse=True):
            for stamp in (10.0, 0.0):
                tax = round(total - gross - stamp, 2)
                if gross > 20 and tax > 0 and on_page(tax) and min(abs(tax - 0.06 * gross), abs(tax - 0.08 * gross)) < 0.06 \
                        and (stamp == 0 or on_page(stamp)):
                    f.update(gross_premium="%.2f" % gross, service_tax="%.2f" % tax, stamp_duty="%.2f" % stamp,
                             total_payable="%.2f" % total)
                    return
    if "gross_premium" not in f and all(k in f for k in ("total_payable", "service_tax", "stamp_duty")):
        gross = float(f["total_payable"]) - float(f["service_tax"]) - float(f["stamp_duty"])
        if gross > 0 and min(abs(float(f["service_tax"]) - 0.06 * gross), abs(float(f["service_tax"]) - 0.08 * gross)) < 0.06:
            f["gross_premium"] = "%.2f" % gross  # not printed: what is left of the total without tax and stamp duty


_LEAD = " \t:;./-\uff1a"  # what stands between a label and its value; a scanned colon is often read as the wide one


def _own_value(text: str, own) -> tuple:  # noqa: ANN001
    """What follows a label, as far as the next label: (the value, whether another label starts it).
    What the label itself goes on with is passed over first: the same label in the other language
    and its tail ("Tahun Dibuat / Year of Manufacture : 2019", "Seating Capacity (including driver) 5")."""
    text = text.strip(_LEAD)
    while True:
        m = own.match(text)
        if not m or not m.end():
            break
        text = text[m.end():].strip(_LEAD)
    m = _A_LABEL.search(text)
    return (text[:m.start()] if m else text).strip(_LEAD), bool(m and not text[:m.start()].strip(_LEAD))


def _vehicle(placed: list, row_of: dict, width: float) -> dict:
    """The values of `VEHICLE`. A schedule prints these side by side (label, value) or as a grid
    (the label, on one line or several, over its value), and in a grid a neighbouring column's
    value often stands level with a label. So a value is taken where it follows its label on the
    label's own line; else from the piece to the label's right or the piece under it, whichever
    has the shape the value must have. Where both have it and they differ, nothing is taken."""
    f: dict = {}
    for name, label, shape in VEHICLE:
        own = re.compile("(?:%s|%s)" % (label, _LABEL_TAIL[name]), re.I)
        for ln, box, text in placed:
            m = re.search(label, text, re.I)
            if not m or name in f:
                continue
            value, ends = _own_value(text[m.end():], own)
            if value or ends:  # the label's own line carries its value, or goes on with another label
                found = shape(value) if value else None
                if found is not None:
                    f[name] = found
                if name != "financier_name" or found is not None or _NONE.fullmatch(value):
                    continue
            height = max(box[3] - box[1], 1)
            beside = [t for _, t in sorted((b[0], t) for other, b, t in placed
                                           if row_of[id(other)] == row_of[id(ln)] and b[0] > box[0] and other is not ln)]
            under = [t for _, t in sorted((b[1], t) for other, b, t in placed
                                          if box[3] - 0.3 * height < b[1] < box[3] + 4.6 * height and other is not ln
                                          and (abs(b[0] - box[0]) < 0.06 * width or (b[0] < box[2] and b[2] > box[0])))]
            found = []
            for pieces in (beside[:3], under[:4]):
                got = None
                for piece in pieces:
                    value, ends = _own_value(piece, own)
                    if not value and not ends:
                        continue  # the label going on, or a colon of its own
                    got = shape(value) if value else None
                    # a financier's name is told from any heading by the words it holds, so what else stands
                    # there is passed over; "NIL" says there is none. Any other value is the first piece or nothing
                    if got is not None or ends or name != "financier_name" or _NONE.fullmatch(value):
                        break
                found.append(got)
            values = {v for v in found if v is not None}
            if len(values) == 1:
                f[name] = values.pop()
    return f


def _page(lines: list[dict], width: float) -> dict:
    f: dict = {}
    rows = engine._rows(lines)
    placed = [(ln, _box(ln), " ".join(ln["text"].split())) for row in rows for ln in row]
    row_of = {id(ln): n for n, row in enumerate(rows) for ln in row}

    def beside_and_below(ln: dict, box: tuple, rest: str) -> list[str]:
        """Where a label's value can stand: after it on its line, to its right on the row, then under it."""
        height = max(box[3] - box[1], 1)
        right = [t for other, b, t in placed if row_of[id(other)] == row_of[id(ln)] and b[0] > box[0] and other is not ln]
        below = sorted(((b[1], t) for other, b, t in placed if box[3] - 0.3 * height < b[1] < box[3] + 2.6 * height
                        and abs(b[0] - box[0]) < 0.06 * width and other is not ln))
        return [rest] + right[:3] + [t for _, t in below[:2]]

    for name, label, shape in LABELS:
        pattern = re.compile(label, re.I)
        for ln, box, text in placed:
            m = pattern.search(text)
            if not m or name in f or (name in REJECT and REJECT[name].search(text)):
                continue
            for candidate in beside_and_below(ln, box, text[m.end():]):
                if re.compile("|".join(lb for _, lb, _ in LABELS), re.I).fullmatch(_clean(candidate).rstrip(" :./")):
                    continue  # another label, or the same one in the other language
                value = shape(candidate)
                if value:
                    f[name] = value
                    break
    f.update(_vehicle(placed, row_of, width))
    loose: set = set()
    for name, label in AMOUNTS:
        pattern = re.compile(label, re.I)
        for row in rows:
            texts = [" ".join(ln["text"].split()) for ln in row]
            at = next((n for n, t in enumerate(texts) if pattern.search(t)), None)
            if at is None or name in f:
                continue
            m = pattern.search(texts[at])
            after = texts[at][m.end():] + "  " + "  ".join(texts[at + 1:])
            amount = _money(after)
            if amount is None and name == "sum_insured":
                whole_number = re.search(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{4,7})(?![\d,.])", after)  # 31,300 with no cents
                amount = whole_number.group(1).replace(",", "") + ".00" if whole_number else None
            if amount is not None and name == "sum_insured" and float(amount) < 1000 and float(amount) != 0:
                amount = None  # a vehicle's value, not a premium that happens to stand on the label's level
            if amount is not None and name in ("gross_premium", "service_tax", "stamp_duty", "total_payable"):
                lb = _box(row[at])
                holder = next((ln for ln in reversed(row[at:]) if _money(ln["text"]) == amount), row[at])
                hb = _box(holder)
                if abs((hb[1] + hb[3]) / 2 - (lb[1] + lb[3]) / 2) > 0.5 * (lb[3] - lb[1]):
                    loose.add(name)  # the amount does not stand level with the label: it may be a neighbour's
            if name == "ncd_amount":
                percent = _percent(after)
                if percent is not None:
                    f["ncd_percent"] = percent
            if amount:
                f[name] = amount
    # the period: two dates with "to" between them
    joined = ["  ".join(" ".join(ln["text"].split()) for ln in row) for row in rows]
    for n, text in enumerate(joined):
        if not re.search(r"\bperiod\b|\btempoh\b|\bfrom\b|\bdari\b|effective\s*date|expiry\s*date|inception|commencement|"
                         r"\bmula\b", text, re.I):
            continue
        # the two dates may stand on separate lines, with the other language between them, and the
        # line that names the period may come after the first of them
        window = "  ".join(joined[max(n - 1, 0):n + 5])
        days = [d for d in ([_iso(*m) for m in re.findall(_DAY, window)]
                            + [_iso(d, m, y) for y, m, d in re.findall(_ISO_DAY, window)]) if d]
        pairs = [(a, b, (date.fromisoformat(b) - date.fromisoformat(a)).days) for a in days for b in days if a < b]
        whole_terms = [p for p in pairs if any(abs(p[2] - t) <= 1 for t in (365, 364, 182, 183, 90, 91, 730))]
        pair = (whole_terms or [p for p in pairs if 25 <= p[2] <= 800] or [None])[0]
        if pair:
            f["period_start"], f["period_end"] = pair[0], pair[1]
            break
    if "sum_insured" not in f:  # some schedules print the sum under its label, not beside it
        pattern = re.compile(AMOUNTS[0][1], re.I)
        for ln, box, text in placed:
            if pattern.search(text):
                under = [_money(t) for other, b, t in placed if box[3] < b[1] < box[3] + 5 * (box[3] - box[1])
                         and abs(b[0] - box[0]) < 0.12 * width and _money(t) and float(_money(t)) >= 1000]
                if under:
                    f["sum_insured"] = under[0]
                    break
    if "insured_name" not in f and f.get("policy_number"):
        # the insured in an address window: the name stands under the policy number, above the address
        for ln, box, text in placed:
            if text.replace(" ", "") == f["policy_number"].replace(" ", ""):
                under = [t for other, b, t in placed if box[3] - 3 < b[1] < box[3] + 2.5 * (box[3] - box[1])
                         and abs(b[0] - box[0]) < 0.05 * width and _name(t)]
                if under:
                    f["insured_name"] = under[0]
                    break
    if "plate_number" not in f:
        # a table whose values the photo has moved off their labels: the registration number is then
        # the one line on the page that is nothing but a registration number
        alone = {t.replace(" ", "") for _, _, t in placed if re.fullmatch(_PLATE.strip(r"\b"), t) and any(ch.isdigit() for ch in t)
                 and len(t.replace(" ", "")) >= 4}
        if len(alone) == 1:
            f["plate_number"] = alone.pop()
    insurer = next((t for _, _, t in placed if re.search(r"(insurance|insurans|takaful|assurance).{0,30}(berhad|bhd)|motor\s*insurance\s*pool",
                                                         t, re.I)), None)
    if insurer:
        f["insurer_name"] = re.sub(r"\s*[\d(].*$", "", insurer).strip() or insurer
    _settle(f, [float(_money(t)) for _, _, t in placed for t in re.findall(r"\S+", t) if _money(t)])
    if not _adds_up(f):
        for name in loose:  # not confirmed by the arithmetic: better left out than wrong
            f.pop(name, None)
        gross, tax = f.get("gross_premium"), f.get("service_tax")
        if tax is not None and (gross is None or min(abs(float(tax) - 0.06 * float(gross)),
                                                     abs(float(tax) - 0.08 * float(gross))) > 0.06):
            f.pop("service_tax")  # a tax that is not 6% or 8% of the gross premium is another line's amount
        if f.get("stamp_duty") not in (None, "10.00", "0.00"):
            f.pop("stamp_duty")
    if any(k in f for k in ("total_payable", "gross_premium", "basic_premium")):
        f["currency"] = "MYR"
    return f
