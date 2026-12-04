"""Two more vehicle papers read by their labels, with no model asked:

- the e-hailing vehicle permit (Permit Kenderaan E-Hailing, issued by APAD): a label at the left,
  the value at the right. Its labels are worded in two ways and both are read: as APAD's own
  permit prints them ("Nombor Pendaftaran Kenderaan", "Tarikh Sahlaku Permit Sehingga") and as
  an operator's app shows its copy ("No. pendaftaran kenderaan", "Tarikh sahlaku permit");
- the Puspakom inspection, as the full report (Laporan Pemeriksaan Kenderaan, two columns of
  label and value) and as the windscreen slip (Perakuan Pemeriksaan), which has almost no labels
  and is read by the shape of what it prints. `inspection_layout` says which of the two a page is."""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

from . import headings
from .insurance import MONTHS

EVP = re.compile(r"permit\s*kenderaan\s*e\s*-?\s*hailing", re.I)
REPORT = re.compile(r"laporan\s*pemeriksaan\s*kenderaan", re.I)
_SLIP = re.compile(r"sah\s*sehingga|valid\s*until|perakuan\s*pemeriksaan", re.I)
_OTHER = re.compile(r"insur|takaful|premium|polis[iy]\b", re.I)
_DAY = re.compile(r"(?<!\d)(\d{1,2})\s*[-/. ]\s*([A-Za-z0]{3,9}|\d{1,2})\W{0,2}[-/. ]\s*((?:19|20)\d{2})")
_PLATE = re.compile(r"[A-Z]{1,3}\s?\d{1,4}\s?[A-Z]{0,2}")


def _box(line: dict) -> tuple:
    xs, ys = [p[0] for p in line["box"]], [p[1] for p in line["box"]]
    return min(xs), min(ys), max(xs), max(ys)


def _iso(day: str, month: str, year: str) -> Optional[str]:
    if month.isdigit():  # 13/10/2023, as APAD's own permit prints its dates
        number = int(month)
    else:
        month = month.upper().replace("0", "O")  # 0CT is OCT
        number = MONTHS.get(month)
        if not number and len(month) == 3:
            # one letter misread: only where every month it could be is the same month ("JUI" is June or July)
            fits = {n for m, n in MONTHS.items() if len(m) == 3 and sum(a == b for a, b in zip(m, month)) >= 2}
            number = fits.pop() if len(fits) == 1 else None
    try:
        return date(int(year), int(number), int(day)).isoformat() if number else None
    except (ValueError, TypeError):
        return None


def _date(text: str) -> Optional[str]:
    m = _DAY.search(text)
    return _iso(*m.groups()) if m else None


def _clean(text: str) -> str:
    return re.sub(r"^[\s:;.#\-]+", "", text).strip()


def _values(lines: list[dict], labels: list[tuple], width: float, shapes: Optional[dict] = None,
            places: Optional[dict] = None) -> dict:
    """The value of each label: what follows it on its own line, or the line standing to its
    right at its level. A line that is itself a label is no value.

    `shapes` gives a label what its value looks like, as a function that answers the value as it
    is to be given, or None for a text that is no such value. A candidate of the wrong shape is
    passed over and the next line that holds the label is tried: the label's words also stand in
    sentences ("... memastikan Nombor Pendaftaran Kenderaan dipamerkan ..."), and a stamp or a
    neighbour's value can stand where the value was not read. `places`, where given, is filled
    with the box of each label taken and of its value (None where the value stands on the
    label's own line)."""
    every = re.compile("|".join(p for _, p in labels), re.I)
    placed = [(ln, _box(ln), " ".join(ln["text"].split())) for ln in lines]
    out: dict = {}
    for name, pattern in labels:
        rx, shape = re.compile(pattern, re.I), (shapes or {}).get(name)
        for ln, box, text in placed:
            m = rx.search(text)
            if not m:
                continue
            value, where = _clean(text[m.end():]), None
            if not value or every.fullmatch(value):
                value = None
                height, level = max(box[3] - box[1], 1), (box[1] + box[3]) / 2
                right = sorted(((b[0], abs((b[1] + b[3]) / 2 - level), t, b) for other, b, t in placed
                                if other is not ln and box[2] - 5 < b[0] < box[2] + 0.42 * width
                                and abs((b[1] + b[3]) / 2 - level) < 0.9 * height), key=lambda found: found[:3])
                for _, _, t, b in right:
                    found = every.search(t)
                    if found and found.start() < 3:
                        break  # the next label on the row: this one has no value
                    if _clean(t):
                        value, where = (_clean(every.split(t)[0]) if found else _clean(t)), b
                        break
            if value and shape:
                value = shape(value)
            if value:
                out[name] = value
                if places is not None:
                    places[name] = (box, where)
                break
    return out


EVP_LABELS = [("holder_name", r"nama\s*pemilik\s*kenderaan"), ("plate_number", r"(?:no\.?|nombor)\s*pendaftaran\s*kenderaan"),
              ("seating_capacity", r"(?:muatan|bilangan)\s*tempat\s*duduk"), ("vehicle_type", r"jenis\s*kenderaan"),
              ("permit_number", r"no\.?\s*rujukan\s*permit\s*\(?\s*induk\s*\)?"),
              ("sub_permit_number", r"no\.?\s*rujukan\s*permit\s*\(?\s*sub\s*\)?"),
              ("issue_date", r"tarikh\s*mula\s*(?:kuat\s*kuasa\s*)?permit"),
              ("expiry_date", r"tarikh\s*sah\s*laku\s*permit(?:\s*sehingga)?"),
              ("id_number", r"nombor\s*mykad\s*/\s*identiti")]
_SEATS = re.compile(r"0?([1-9]\d?)(?:\s*[(\[][^()\[\]\d]*[)\]]?(?:\s+(?:orang|penumpang))?|\s+(?:orang|penumpang|tempat\s*duduk|seats?|termasuk)\b\D*)?[\s.]*", re.I)
_IDENTITY = re.compile(r"(?:(?:NO\.?\s*)?(?:I/?C|K/?P|MYKAD)\s*:?\s*|NO\.?\s*:?\s*)?(\d{6})\s?[- ]?\s?(\d{2})\s?[- ]?\s?(\d{4})(?:\s*\([^()]*\)|\s*/\s*[A-Z ]+)?[\s.]*", re.I)
_NOTE = re.compile(r"\s*\([^()]*\)\s*$")  # a note in brackets at the end of a value: "WXY 1234 (BAHARU)"


def _seats(text: str) -> Optional[str]:
    """ "4 (Termasuk Pemandu)" and "4 orang" are 4. A date, a reference ("2/2023") and a sum ("4+1") are no number of seats."""
    m = _SEATS.fullmatch(text)
    return m.group(1) if m else None


def _identity(text: str) -> Optional[str]:
    """The value wholly a twelve-digit number in the identity card's grouping. A run of twelve digits
    inside a longer value is a telephone or a reference number."""
    m = _IDENTITY.fullmatch(text)
    return "".join(m.groups()) if m else None


def _plate(text: str) -> Optional[str]:
    """A registration number holds a letter and a digit, and nothing but letters and digits."""
    plate = re.sub(r"^\W+|\W+$", "", _NOTE.sub("", text)).replace(" ", "").replace("-", "").upper()
    return plate if re.fullmatch(r"(?=.*\d)(?=.*[A-Z])[A-Z0-9]{2,14}", plate) else None


EVP_SHAPES = {"seating_capacity": _seats, "id_number": _identity, "plate_number": _plate,
              "issue_date": _date, "expiry_date": _date}
# who issued the permit, as its header names it: the agency for the peninsula (in Malay or in English), a board each
# for Sabah and Sarawak. Only a line that wholly is the name says it: a sentence that mentions the agency does not.
_ISSUERS = (r"agensi\s*pengangkutan\s*awam\s*darat|land\s*public\s*transport\s*agency",
            r"lembaga\s*pelesenan\s*kenderaan\s*perdagangan\s*sabah", r"lembaga\s*pelesenan\s*kenderaan\s*perdagangan\s*sarawak")
_ISSUER_NAMES = ("AGENSI PENGANGKUTAN AWAM DARAT", "LEMBAGA PELESENAN KENDERAAN PERDAGANGAN SABAH",
                 "LEMBAGA PELESENAN KENDERAAN PERDAGANGAN SARAWAK")
_ISSUER_LINE = re.compile(r"\W*(" + "|".join("(%s)" % name for name in _ISSUERS) + r")(?:[\s,\-]*\(\s*APAD\s*\)|[\s,\-]*APAD\b|[\s,]+MALAYSIA){0,2}\W*", re.I)
_COMPANY = re.compile(r"\b(?:SDN\.?\s*BH[DO0]|BERHAD|BHD|ENTERPRISE|PLT|TRADING|RESOURCES|SERVICES|HOLDINGS)\b", re.I)


def _issuer(lines: list[dict]) -> Optional[str]:
    """Who issued the permit, in its one spelling (Malay or English as printed): the one listed name that stands as a line of
    its own. Two different ones (a board's permit that also prints the agency's name) say nothing."""
    found: dict = {}
    for ln in sorted(lines, key=lambda ln: _box(ln)[1]):
        m = _ISSUER_LINE.fullmatch(" ".join(ln["text"].split()))
        if m:
            n = next(n for n in range(len(_ISSUERS)) if m.group(n + 2))
            # the name in its one spelling: a header printed in small letters or with a space lost is the same issuer
            found.setdefault(n, "LAND PUBLIC TRANSPORT AGENCY" if re.match(r"land", m.group(1), re.I) else _ISSUER_NAMES[n])
    return next(iter(found.values())) if len(found) == 1 else None


def is_permit(lines: list[dict]) -> bool:
    """Whether a page is the e-hailing vehicle permit, for naming it: its heading as a line of its
    own with three of the permit's labels under it. A letter about an application for one is not."""
    heads, below = headings.under(lines, ("permit kenderaan e-hailing",))
    if not heads:
        return False
    text = "\n".join(ln["text"] for ln in below)
    return sum(1 for _, label in EVP_LABELS if re.search(label, text, re.I)) >= 3


def evp(pages: list[dict], today: Optional[date] = None) -> Optional[dict]:
    """The e-hailing vehicle permit's fields, or None when no page is one."""
    for page in pages:
        lines = page.get("lines") or []
        whole = " ".join(ln["text"] for ln in lines)
        # an insurer's words pass a page by only where it is not the permit by its own test: a holder may be a takaful firm
        if not EVP.search(whole) or (_OTHER.search(whole) and not is_permit(lines)):
            continue
        width = page.get("width") or max(_box(ln)[2] for ln in lines)
        f = _values(lines, EVP_LABELS, width, EVP_SHAPES)
        f["permit_type"] = "EVP"
        for name in ("issue_date", "expiry_date"):
            f.setdefault(name, None)
        issuer = _issuer(lines)
        if issuer:
            f["issuer_name"] = issuer
        # the operator the permit is tied to stands under its own heading, with its registration number in brackets.
        # Where the operator's line was not read the holder's own name stands there: a line is the operator only by
        # that number or by a company's word
        ordered = sorted(lines, key=lambda ln: _box(ln)[1])
        for n, ln in enumerate(ordered):
            if re.search(r"pemegang\s*lesen\s*perniagaan\s*pengantaraan", ln["text"], re.I) and n + 1 < len(ordered):
                m = re.match(r"(.+?)\s*(?:\(([\dA-Z\-]{6,14})\))?[\s.,;]*$", " ".join(ordered[n + 1]["text"].split()))
                if m and (m.group(2) or _COMPANY.search(m.group(1))) and not re.search(r"nama\s*pemilik|permit\s*ini", m.group(1), re.I):
                    f["operator_name"], f["operator_registration"] = m.group(1).strip(), m.group(2)
                break
        if not f.get("plate_number") and not f.get("permit_number"):
            continue
        extra = {"expired": date.fromisoformat(f["expiry_date"]) < (today or date.today())} if f.get("expiry_date") else {}
        return {"fields": f, "checks": [], "extra": extra, "page": page.get("page", 1)}
    return None


REPORT_LABELS = [("report_number", r"no\.?\s*keputusan"), ("owner_name", r"\bpemilik\b(?!\s*:?\s*$)|^pemilik"),
                 ("plate_number", r"no\.?\s*pendaftaran"), ("engine_number", r"no\.?\s*enjin(?:\s*/\s*motor)?"),
                 ("chassis_number", r"no\.?\s*casis(?!\s*treler)"), ("make", r"\bbuatan\b"), ("model", r"\bmodel\b"),
                 ("year_made", r"tahun\s*diperbuat"), ("usage_class", r"kategori\s*kenderaan"), ("body_type", r"jenis\s*badan"),
                 ("fuel_type", r"bahan\s*bakar"), ("engine_capacity_cc", r"keupayaan\s*enjin(?:\s*/\s*motor)?"),
                 ("registration_date", r"tarikh\s*pendaftaran"), ("inspection_date", r"tarikh\s*pemeriksaan(?!\s*akhir)"),
                 ("inspection_type", r"jenis\s*pemeriksaan"), ("centre_name", r"kod\s*pusat"),
                 ("expiry_date", r"sah\s*sehingga|valid\s*until|tarikh\s*luput|tarikh\s*tamat"),
                 ("result", r"keputusan\s*pemeriksaan|status\s*pemeriksaan"),
                 # the odometer's own label starts its line: "JENIS ODOMETER : 5" says how many digits the meter shows
                 ("mileage_km", r"^\W*(?:bacaan\s+)?odometer\b(?:\s*\(\s*km\s*\))?"),
                 # labels that are only there so their text is not taken for a neighbour's value
                 ("_", r"alamat\s*pemilik|pembawa|no\.?\s*casis\s*treler|[mn]o\.?\s*treler|status\s*pemunya|kadar\s*lkm|"
                       r"tarikh\s*pemeriksaan\s*akhir|kod\s*pelulus|kod\s*pemeriksa|sijil\s*t1|berat\s*\w+\s*muatan|"
                       r"muatan\s*tempat\s*duduk|jenis\s*odometer")]
# the labels only a vehicle's paper prints. A doctor's report of a driver prints "Tarikh Pemeriksaan", "Jenis
# Pemeriksaan", "Keputusan Pemeriksaan", "No. Pendaftaran" and "Sah Sehingga" too
_VEHICLE_LABELS = {"centre_name", "report_number", "mileage_km", "chassis_number", "engine_number", "make", "year_made",
                   "body_type", "fuel_type", "engine_capacity_cc", "usage_class"}
_REPORT_LABEL = [(name, re.compile(label, re.I)) for name, label in REPORT_LABELS if name != "_"]


# which of the two a page is, as `document_layout` says it
INSPECTION_LAYOUTS = {"inspection_report": "Puspakom inspection report (Laporan Pemeriksaan Kenderaan)",
                      "inspection_windscreen_slip": "Puspakom inspection certificate for the windscreen (Perakuan "
                                                    "Pemeriksaan)"}
_REPORT_TITLE = ("laporan pemeriksaan kenderaan",)
_FORM_NUMBER = re.compile(r"\s*\([^()]*\d[^()]*\)\s*")  # "(VR1.PIN2/2019)" after the heading's words

_CHASSIS = re.compile(r"[A-Z0-9]{17}")
_SLIP_MARKS = (r"PUSPA", r"KOD\s*PUSAT", r"SAH\s*SEHINGGA|VALID\s*UNTIL", r"(?:BERKALA|METER\s*TEKSI)\W*\d",
               r"(?:^|\n)[A-Z]\s?\d{9}(?:\n|$)")
# the slip's name is one more mark: its two words, wherever on the page each stands. They are looked for one by
# one: a single pattern for both takes the square of the length of a page that prints the first word many times
_SLIP_NAME = (re.compile(r"\bPERAKUAN\b"), re.compile(r"\bPEMERIKSAAN\b"))
_VALIDITY = re.compile(r"SAH\s*SEHINGGA|VALID\s*UNTIL", re.I)


def _puspakom_mark(text: str) -> bool:
    """A line that is a mark of Puspakom's own: the centre's code or the report's number where the line begins with
    it, or Puspakom's name on a short line as a centre prints it ("PUSPAKOM SHAH ALAM", "J01 PUSPAKOM JOHOR BAHRU",
    "PUSAT PEMERIKSAAN PUSPAKOM SHAH ALAM"). A sentence that mentions Puspakom ("Kenderaan lebih 15 tahun perlu
    laporan PUSPAKOM") or a workshop's check before it ("Pemeriksaan pra-PUSPAKOM") is no mark."""
    if re.match(r"\W*(?:kod\s*pusat|no\.?\s*keputusan)", text, re.I):
        return True
    return bool(re.search(r"\bpuspa", text, re.I) and not re.search(r"\bpr[ae]\W*puspa", text, re.I)
                and len(text.split()) <= 6 and not re.search(r"\b(?:laporan|perlu|sila|rujuk|bawa|untuk|yang|oleh|di|ke|dari)\b", text, re.I))


def _headed(lines: list[dict]) -> list:
    """The lines that are the report's heading: its three words, whole or nearly, or "Laporan Pemeriksaan" alone, as
    one form prints it with its number in brackets after it ("LAPORAN PEMERIKSAAN (VR1.PIN2/2019)"). The number
    is taken off first: a line that holds numbers is no title.

    The two words alone are also an insurer's pre-inspection and a clinic's report of a driver, which print a
    vehicle's labels too, so they stand for the heading only on a page that bears a mark of Puspakom's own: its
    name, the centre's code or the report's number."""
    bare = [(ln, _FORM_NUMBER.sub(" ", ln["text"]).strip()) for ln in lines]
    puspakom = any(_puspakom_mark(ln["text"]) for ln in lines)
    return [ln for ln, text in bare if headings.is_title(text, _REPORT_TITLE) or (puspakom and headings.key(text) == "laporanpemeriksaan")]


def _has_the_reports_labels(lines: list[dict]) -> bool:
    """Three of the report's labels, one of them a label only a vehicle's paper prints."""
    texts = [ln["text"] for ln in lines]
    found = {name for name, label in _REPORT_LABEL if any(label.search(text) for text in texts)}
    return len(found) >= 3 and bool(found & _VEHICLE_LABELS)


def _names_the_report(lines: list[dict], whole: str) -> bool:
    return bool(REPORT.search(whole) or _headed(lines))


def _is_the_report(lines: list[dict], whole: str) -> bool:
    """The report by its own strict test: its heading as a line of its own over three of its labels, or its name
    anywhere on a page that bears three of them. A page that only names the report (a slip that refers to it, a
    workshop's letter) is not one."""
    heads = _headed(lines)
    if heads:
        first = min(headings.top(h) for h in heads)
        if _has_the_reports_labels([ln for ln in lines if headings.top(ln) > first and not any(ln is h for h in heads)]):
            return True
    return bool(REPORT.search(whole)) and _has_the_reports_labels(lines)


def _marked_report(lines: list[dict]) -> bool:
    """The report with its heading not read: a line that begins with Puspakom's mark (its name, the centre's code,
    the report's number) and four of the report's labels, two of them a vehicle's own. The slip prints hardly a
    label; an insurer's page is left alone."""
    texts = [ln["text"] for ln in lines]
    if _OTHER.search(" ".join(texts)) or not any(_puspakom_mark(t) for t in texts):
        return False
    found = {name for name, label in _REPORT_LABEL if any(label.search(t) for t in texts)}
    return len(found) >= 4 and len(found & _VEHICLE_LABELS) >= 2


def _slip_marks(lines: list[dict]) -> int:
    """How many of the slip's own marks a page bears, counted only where it shows a vehicle's seventeen-character
    chassis number; 0 for a page no slip would be (too many lines, an insurer's words)."""
    if not lines or len(lines) > 60:
        return 0
    texts = [" ".join(ln["text"].upper().split()) for ln in lines]
    whole = "\n".join(texts)
    if _OTHER.search(whole):
        return 0
    if not any(_CHASSIS.fullmatch(t) and any(ch.isalpha() for ch in t) and any(ch.isdigit() for ch in t) for t in texts):
        return 0
    return sum(1 for mark in _SLIP_MARKS if re.search(mark, whole)) + all(word.search(whole) for word in _SLIP_NAME)


def _paper(lines: list[dict]) -> Optional[str]:
    """Which Puspakom paper a page is by its own strict test, as one of `INSPECTION_LAYOUTS`, or None. The name, the
    layout and the rules a page is read by all come from this one answer: a page named by one test and read by
    another was given a layout it is not, or not read at all.

    The report first. Then the slip: the chassis number with two of the slip's marks. A page that names the
    report without being one (a slip that says "Rujuk Laporan Pemeriksaan Kenderaan") is the slip only where its
    validity line is among those marks."""
    whole = " ".join(ln["text"] for ln in lines)
    if _is_the_report(lines, whole):
        return "inspection_report"
    if _marked_report(lines):
        return "inspection_report"
    if _slip_marks(lines) >= 2:
        upper = "\n".join(" ".join(ln["text"].upper().split()) for ln in lines)
        if not _names_the_report(lines, whole) or re.search(_SLIP_MARKS[2], upper) or re.search(_SLIP_MARKS[3], upper):
            return "inspection_windscreen_slip"
    return None


def is_inspection(lines: list[dict]) -> bool:
    """Whether a page is a Puspakom inspection, for naming it. The report: its heading as a line
    of its own over three of its labels, one of them a label only a vehicle's paper prints (a
    doctor's report of a driver prints the others too). The windscreen slip, which prints hardly
    a label: the vehicle's seventeen-character chassis number with two of the slip's own marks
    (Puspakom's name, "Perakuan" and "Pemeriksaan", the centre's code, what it is valid until, a
    serial number). "Valid until" beside a number plate alone is a season pass, a compound or a
    voucher."""
    return _paper(lines) is not None


def inspection_layout(lines: list[dict]) -> Optional[str]:
    """Which Puspakom paper a page is, as one of `INSPECTION_LAYOUTS`; None where the page does not
    show it. The same test as `is_inspection`: a page that merely names the report, or says only
    what it is valid until, shows neither."""
    return _paper(lines)


def _read_as(lines: list[dict], whole: str) -> Optional[str]:
    """Which rules a page is read by once the caller has said it is an inspection: what it is by its own strict
    test, else, loosely, the report where it names the report (also with a letter of its heading misread: the
    slip's reader would take the day of the inspection for the day the report runs out), else the slip where it
    bears the slip's words. A page with an insurer's words is left alone unless the strict test names it: a report's
    model may be a "PREMIUM" and its owner a takaful firm."""
    strict = _paper(lines)
    if strict or _OTHER.search(whole):
        return strict
    if REPORT.search(whole) or headings.under(lines, _REPORT_TITLE)[0]:
        return "inspection_report"
    if _SLIP.search(whole) or (re.search(r"\bPERAKUAN\b", whole) and re.search(r"\bPEMERIKSAAN\b", whole)):
        return "inspection_windscreen_slip"
    return None


_KM = re.compile(r"(\d{1,3}([ ,.])\d{3}(?:\2\d{3})?|\d{1,7})\s*(?:km\b(?!\s*/)|$)", re.I)


def _mileage(text: str, place: tuple, places: dict, width: float) -> Optional[str]:
    """The odometer's reading as a number of kilometres: "123,456 KM" is 123456. At most seven digits with one
    kind of separator; "100 KM/J" is a speed and a label with words after it is no reading. A value on a line
    of its own must stand where the values of the labels above and below the odometer's stand: a stamp's year
    or a neighbour's number further along the row is not the reading."""
    km = _KM.match(text)
    digits = re.sub(r"\D", "", km.group(1)) if km else ""
    if not digits or len(digits) > 7:
        return None
    label, value = place
    if value is not None and width:
        column = [v[0] for name, (other, v) in places.items()
                  if name != "mileage_km" and v is not None and abs(other[0] - label[0]) <= 0.04 * width]
        if column and min(abs(value[0] - left) for left in column) > 0.04 * width:
            return None
    return digits


_VERDICT = r"TIDAK\s+LULUS|LULUS|GAGAL|PASS(?:ED)?|FAIL(?:ED)?"
_WHOLLY_VERDICT = re.compile(r"\W*(" + _VERDICT + r")\W*", re.I)
_VERDICT_LABEL = re.compile(r"^\W*(?:keputu[s5]an(?:\s*pemeriksaan)?|status\s*pemeriksaan|(?:inspection\s*)?result(?=\s*:))\b(?:\s*/\s*(?:inspection\s*)?result\b)?(.*)$", re.I)


_VERDICT_WORD = re.compile(r"(?<![A-Za-z])(" + _VERDICT + r")(?![A-Za-z])", re.I)


def _verdict_in_row(box: tuple, others: list, width: float) -> Optional[str]:
    """The verdict of a lone label read into one line with another cell of its row ("24-DEC-2023 LULUS"): the one
    verdict word of a line right of the label and at most two line heights lower, the word itself standing right of
    the label. A legend's key ("A LULUS", "L = LULUS"), an item's verdict after a colon, a line with two verdict
    words and a sentence are none."""
    height, level = max(box[3] - box[1], 1), (box[1] + box[3]) / 2
    found = []
    for b, t in others:
        if not (level <= (b[1] + b[3]) / 2 and b[1] < box[3] + 2 * height and b[2] > box[2]) or _VERDICT_LABEL.match(t):
            continue
        words = list(_VERDICT_WORD.finditer(t))
        if len(words) != 1 or len(t.split()) > 5:  # a sentence about vehicles that fail is no cell
            continue
        m = words[0]
        x = b[0] + (b[2] - b[0]) * m.start() / max(len(t), 1)  # where the word stands, by its place in the line
        if not box[2] - 5 <= x < box[2] + 0.42 * width or re.search(r"(?:[=:]|(?:^|\s)[A-Za-z]\W*)\s*$", t[:m.start()]):
            continue
        found.append((b[1], x, " ".join(m.group(1).upper().split())))
    return min(found)[2] if found else None


def _verdict(lines: list[dict], width: float) -> Optional[str]:
    """Whether the vehicle passed, as the report says it: the word after KEPUTUSAN or STATUS PEMERIKSAAN on a line
    that begins with it ("NO. KEPUTUSAN" is the report's number), else on the nearest line beside or under that
    label. A report lists each item with a verdict of its own, prints a legend ("L = LULUS  G = GAGAL") and
    sentences about vehicles that fail, so no word is taken out of a line: two labelled verdicts that differ say
    nothing, and where none is labelled only a line that wholly is a verdict counts (the word alone, as a stamp
    prints it, with no label before it on its row), and only where all such lines agree.

    The label may be printed in both languages ("KEPUTUSAN / RESULT"), and so may the verdict ("LULUS / PASS",
    where the two agree). After a label, the verdict may also be followed by a dash and the item it failed on
    ("GAGAL - TAYAR"); a stamp is the word alone."""
    def said(text: str, labelled: bool = False) -> Optional[str]:
        m = _WHOLLY_VERDICT.fullmatch(text)
        if m:
            return " ".join(m.group(1).upper().split())
        # the verdict in both languages, in either order; the Malay word is given
        pair = re.fullmatch(r"\W*(LULUS|GAGAL)\s*[/(]\s*(PASS|FAIL)\W*", text, re.I)
        swapped = re.fullmatch(r"\W*(PASS|FAIL)\s*[/(]\s*(LULUS|GAGAL)\W*", text, re.I)
        malay, english = (pair.group(1), pair.group(2)) if pair else (swapped.group(2), swapped.group(1)) if swapped else (None, None)
        if malay and (malay.upper() == "LULUS") == (english.upper() == "PASS"):
            return malay.upper()
        # a labelled verdict with what it failed on after a dash; words that hold another verdict say nothing
        noted = re.fullmatch(r"\W*(" + _VERDICT + r")\s*[-\u2013]\s*([A-Za-z0-9][A-Za-z0-9 ,/&]*)\W*", text, re.I)
        # a verdict qualified after the dash ("LULUS - BERSYARAT") is not the bare verdict, as "LULUS BERSYARAT" is not
        if labelled and noted and not re.search(r"\b(?:" + _VERDICT + r"|BERSYARAT|SYARAT|TIDAK(?!\s+BERKENAAN))\b", noted.group(2), re.I):
            return " ".join(noted.group(1).upper().split())
        return None

    placed = [(ln, _box(ln), " ".join(ln["text"].split())) for ln in lines]
    labelled, alone = [], []
    for ln, box, text in placed:
        height, level = max(box[3] - box[1], 1), (box[1] + box[3]) / 2
        others = [(b, t) for other, b, t in placed if other is not ln]
        m = _VERDICT_LABEL.match(text)
        if m:
            if _clean(m.group(1)):
                labelled.append(said(m.group(1), labelled=True))
                continue
            beside = min(((b[0], t) for b, t in others if _clean(t) and box[2] - 5 < b[0] < box[2] + 0.42 * width
                          and abs((b[1] + b[3]) / 2 - level) < 0.9 * height), default=None)
            under = min(((b[1], t) for b, t in others if level + 0.5 * height < (b[1] + b[3]) / 2 < box[3] + 2.5 * height
                         and b[0] < box[2] and b[2] > box[0]
                         # a cell of a row whose item stands to its left is that item's verdict: the label heads a column
                         and not any(c[2] <= b[0] + 5 and abs((c[1] + c[3]) / 2 - (b[1] + b[3]) / 2) < 0.9 * height for c, _ in others)),
                        default=None)
            # a stamp printed right of the label and a little lower, clear of its column: the word wholly a verdict,
            # whatever stands far to its left on its own row (a legend further down is out of reach)
            lower = min(((b[1], t) for b, t in others if box[2] - 5 <= b[0] < box[2] + 0.42 * width
                         and level <= (b[1] + b[3]) / 2 and b[1] < box[3] + 2.5 * height and _WHOLLY_VERDICT.fullmatch(t)),
                        default=None)
            verdict = next((said(found[1]) for found in (beside, under, lower) if found and said(found[1])), None)
            if not verdict:
                verdict = _verdict_in_row(box, others, width)
            labelled.append(verdict)
        elif said(text) and not any(b[2] <= box[0] + 5 and abs((b[1] + b[3]) / 2 - level) < 0.9 * height
                                    and not (_VERDICT_LABEL.match(t) and not _clean(_VERDICT_LABEL.match(t).group(1))) for b, t in others):
            alone.append(said(text))
    found = {verdict for verdict in labelled if verdict} or set(alone)
    return found.pop() if len(found) == 1 else None


def inspection(pages: list[dict], today: Optional[date] = None) -> Optional[dict]:
    """The Puspakom inspection report or windscreen slip, or None when no page is one."""
    for page in pages:
        lines = page.get("lines") or []
        whole = " ".join(ln["text"] for ln in lines)
        kind = _read_as(lines, whole)
        width = page.get("width") or (max(_box(ln)[2] for ln in lines) if lines else 0)
        if kind == "inspection_report":
            places: dict = {}
            f = {k: v for k, v in _values(lines, REPORT_LABELS, width, places=places).items() if k != "_"}
            for name in ("inspection_date", "registration_date", "expiry_date"):
                if name in f:
                    f[name] = _date(f[name])
            for name in ("year_made", "engine_capacity_cc"):
                m = re.search(r"\d{2,5}", f.get(name) or "")
                f[name] = m.group(0) if m else None
            for name in ("plate_number", "chassis_number", "engine_number"):
                if f.get(name):
                    f[name] = f[name].replace(" ", "").upper()
            if "mileage_km" in f:
                f["mileage_km"] = _mileage(f["mileage_km"], places["mileage_km"], places, width)
            f.pop("result", None)  # what stands after the label is the result only where it is a verdict
            verdict = _verdict(lines, width)
            if verdict:
                f["result"] = verdict
        elif kind == "inspection_windscreen_slip":
            f = _slip(lines)
        else:
            continue
        if not f.get("plate_number") and not f.get("chassis_number"):
            continue
        f.setdefault("centre_name", "PUSPAKOM" if re.search(r"puspa", whole, re.I) else None)
        extra = {"expired": date.fromisoformat(f["expiry_date"]) < (today or date.today())} if f.get("expiry_date") else {}
        return {"fields": f, "checks": [], "extra": extra, "page": page.get("page", 1)}
    return None


def _slip(lines: list[dict]) -> dict:
    """The windscreen slip: a serial number, the registration number, what each inspection is
    valid until ("BERKALA-05-NOV-2023", "METER TEKSI-28-OCT-2028"), the fee, the engine and the
    chassis number. Hardly a label is printed, so each is known by its shape.

    A date with no word before it is the day the slip runs out or the day of the inspection,
    which the slip prints at its foot. It is the expiry only where the slip says so: on the line
    "SAH SEHINGGA / VALID UNTIL" itself, as the first dated line under those words (within three
    line heights), or as the later of two such dates. A single date elsewhere is the day of the
    inspection: taken for the expiry it would say of a slip in force that it has run out."""
    f: dict = {}
    dates: list[tuple] = []  # the dates with no word before them, each with its line's box
    dated: list[tuple] = []  # every line that holds a date
    validity: list[tuple] = []
    stated: Optional[str] = None
    for ln in sorted(lines, key=lambda ln: _box(ln)[1]):
        text = " ".join(ln["text"].split()).upper()
        day = _date(text)
        valid = re.match(r"(BERKALA|METER\s*TEKSI|KHAS|AWALAN|TUKAR\s*MILIK)\W", text)
        words = _VALIDITY.search(text)
        if words:
            validity.append(_box(ln))
        if day:
            dated.append((_box(ln), day))
        if valid and day:
            name = "meter_expiry_date" if "METER" in valid.group(1) else "expiry_date"
            f.setdefault(name, day)
            if name == "expiry_date":
                f["inspection_type"] = valid.group(1)
        elif words and _date(text[words.end():]):
            stated = stated or _date(text[words.end():])
        elif day:
            dates.append((_box(ln), day))
        elif re.fullmatch(r"[A-Z]\s?\d{9}", text):
            f.setdefault("report_number", text.replace(" ", ""))
        elif re.fullmatch(r"RM\s*\d+[.,]\d{2}", text):
            f.setdefault("fee", re.sub(r"[^\d.]", "", text.replace(",", ".")))
        elif re.fullmatch(r"[A-Z0-9]{17}", text) and any(ch.isalpha() for ch in text):
            f.setdefault("chassis_number", text)
        elif _PLATE.fullmatch(text) and any(ch.isdigit() for ch in text):
            f.setdefault("plate_number", text.replace(" ", ""))
        elif re.fullmatch(r"[A-Z0-9]{6,14}", text) and any(ch.isdigit() for ch in text) and sum(ch.isalpha() for ch in text) >= 2:
            f.setdefault("engine_number", text)
    if "expiry_date" not in f and stated:
        f["expiry_date"] = stated
    if "expiry_date" not in f and validity:  # a slip that prints its date large, with no word before it, under the words
        words = validity[0]
        height = max(words[3] - words[1], 1)
        under = sorted((box[1], n) for n, (box, _) in enumerate(dated)
                       if box != words and (box[1] > words[1] + 0.5 * height or (box[0] >= words[2] - 5 and box[3] > words[1])))
        first = dated[under[0][1]] if under else None
        if first in dates and first[0][1] - words[3] <= 3 * height:
            f["expiry_date"] = first[1]
            dates.remove(first)
    days = [day for _, day in dates]
    if "expiry_date" not in f and len(days) >= 2:  # two dates: the later is the expiry, the earlier the inspection's
        f["expiry_date"] = max(days)
        days.remove(f["expiry_date"])
    earlier = [d for d in days if d < (f.get("expiry_date") or "9999")]
    if earlier:
        f["inspection_date"] = max(earlier)
    return f
