"""The Malaysian vehicle ownership certificate (Sijil Pemilikan Kenderaan, the "geran" issued by
JPJ), read by its labels.

The certificate is a form: a label at the left, a colon, the value at the right. Each value is
taken from the line of its label, so nothing is guessed and no model is asked. Both printings are
read: the one with a label of its own for each value, and the later one that puts two values on a
line ("No. Chasis/No. Enjin : A / B"). Anything else goes to the model as before.

Two papers are read, and `layout` says which a page is: the certificate of today, on paper or as
the MyJPJ app shows it (its heading may then be in English), and the registration card it
replaced (Perakuan Pendaftaran Kenderaan). Only the older card prints the seats and, in the
office's part at its foot, a financier's claim on the vehicle."""
from __future__ import annotations

import difflib
import re
from typing import Optional

from . import engine, headings

# the certificate of today, and the registration card it replaced (Perakuan Pendaftaran Kenderaan)
TITLE = re.compile(r"sijil\s*pemilikan\s*kenderaan|perakuan\s*pendaftaran\s*kenderaan|vehicle\s*ownership\s*certificate", re.I)
# the older card's column of weights at the right (B.D.M/B.G.K, B.T.T., B.G.1 ... B.G.12): labels with nothing to read
_WEIGHTS = re.compile(r"[B8]\s?\.?\s?[DGT]\s?\.?\s?[\dMTKGB./ ]*[:\-– ]*|berat\s*kerb[:\-– ]*", re.I)
# a line that is the document's own heading: insurance schedules print "No. Perakuan Pendaftaran Kenderaan" as a label
_HEADING = re.compile(r"\W*(?:sijil\s*pemilikan\s*kenderaan|perakuan\s*pendaftaran\s*kenderaan|vehicle\s*ownership\s*certificate)\W*",
                      re.I)
_OTHER = re.compile(r"insur|takaful|polis[iy]\b|schedule|jadual", re.I)
# label -> the field, or the two fields of a line that carries two values
LABELS = [
    (r"(?:n[oö0]\.?\s*)?c[h]?as+is\s*/\s*(?:n[oö0]\.?\s*)?enjin", ("chassis_number", "engine_number")),
    (r"buatan\s*/\s*nama\s*model", ("make", "model")),
    (r"jenis\s*badan\s*/\s*tahun\s*dibuat", ("body_type", "year_made")),
    (r"n[oö0]\.?\s*pendaftaran", "plate_number"),
    (r"[nñ][oö0]\.?\s*[il1]\s*d\b", "owner_id_number"),
    (r"na[mn][ae]\s*\w+\s*berdaftar|na[mn][ae]\s*pem\w{3,6}\b", "owner_name"),
    (r"(?:^|(?<=\s\s))berdaftar\b(?=\s\s|$)", "owner_name"),  # the older card breaks its label over two lines
    (r"warna", "colour"),
    (r"status\s*pemunya", "owner_status"),
    (r"n[oö0]\.?\s*s[il1][rn]\w{0,2}(?=[\s:]|$)", "certificate_serial"),
    (r"alamat", "owner_address"),
    (r"n[oö0]\.?\s*c[h]?as+is", "chassis_number"),
    (r"n[oö0]\.?\s*enjin", "engine_number"),
    (r"nama\s*model", "model"),
    (r"buatan", "make"),
    (r"keupayaan\s*enjin", "engine_capacity_cc"),
    (r"bahan\s*bakar", "fuel_type"),
    (r"status\s*asal", "origin_status"),
    (r"kelas\s*kegunaan", "usage_class"),
    (r"jenis\s*badan", "body_type"),
    (r"tahun\s*dibuat", "year_made"),
    (r"tarikh\s*pendaftaran", "registration_date"),
    (r"tarikh\s*cetakan", "print_date"),
    (r"b\.?\s*d\.?\s*m\.?\s*/\s*b\.?\s*g\.?\s*k\.?(?:\s*/\s*b\.?\s*t\.?\s*m\.?)?", "weights"),
    (r"b\.?\s*t\.?\s*m\b\.?", "weights"),
    (r"syarat\s*pendaftaran\s*\d", "registration_conditions"),
    (r"syarat\s*-?\s*syarat\s*pendaftaran", "registration_conditions"),
    (r"muatan\s*tempat(?:\s*duduk)?", "seating_capacity"),  # the older card only, its label over two lines
    (r"(?:^|(?<=\s\s))duduk\b", "seating_capacity"),
]
_LABEL = re.compile("|".join(f"(?P<l{n}>{p})" for n, (p, _) in enumerate(LABELS)), re.I)
_EMPTY = re.compile(r"^[\s:.\-–—_]*$")
FIELDS = ("plate_number", "owner_id_number", "owner_name", "owner_address", "chassis_number", "engine_number", "make",
          "model", "engine_capacity_cc", "fuel_type", "origin_status", "usage_class", "body_type", "year_made",
          "registration_date", "weights", "registration_conditions", "certificate_serial", "print_date", "colour",
          "owner_status", "seating_capacity", "ownership_claim")


# the certificate's heading in Malay and, as the MyJPJ app shows the certificate, in English; then the older card's
_CERTIFICATE_TITLES = ("sijilpemilikankenderaan", "vehicleownershipcertificate")
_CARD_TITLES = ("perakuanpendaftarankenderaan",)
TITLES = _CERTIFICATE_TITLES[:1] + _CARD_TITLES + _CERTIFICATE_TITLES[1:]
# which of the two papers a page is, as `document_layout` says it
LAYOUTS = {"vehicle_ownership_certificate": "Vehicle ownership certificate (Sijil Pemilikan Kenderaan, VOC), on paper or as "
                                            "the MyJPJ app shows it",
           "old_vehicle_registration_card": "Registration card issued before the ownership certificate (Perakuan "
                                            "Pendaftaran Kenderaan)"}
_TODAY = re.compile(r"sijil\s*pemilikan|pemilikan\s*ken", re.I)
# the older card's office part: a financier's claim on the vehicle ("HAKMILIK DITUNTUT OLEH : <name>", with the claim's
# own number after it on the line). Once the loan is paid the office stamps the entry ("BATAL MELALUI SISTEM FIS": the
# system the financiers enter and withdraw their claims through; or "DIBATALKAN" with a number), across the name.
_CLAIM = re.compile(r"hak\s*milik\s*dituntut\s*(?P<by>\w{0,5})\s*(?P<colon>[:;])?", re.I)
_CLAIM_NUMBER = re.compile(r"\bn[o0]\.?\s*siri\b", re.I)
# a cancellation stamp's words, standing as a word or run into the name they were stamped over ("BATAL MELALUI
# SISTEM FIS", "DIBATALKAN: <number>"); the letters alone would also be found in a name ("SAHABAT ALAM")
_CANCELLED = re.compile(r"\b(?:DI)?BATAL|DIBATALKAN|BATAL\s*(?:MELALUI|TUNTUTAN)|SISTEM\s*FIS", re.I)
_WITHDRAWN = re.compile(r"batalmelalui|sistemfis|bataltuntutan|tuntutan(?:hakmilik)?dibatal")  # a claim's, wherever it lies
_OVER_NAME = re.compile(r"batal\w?kan|batalmelalui|sistemfis|bataltuntutan")  # the stamp read into the name's letters, one misread
# what the form prints under its heading: three of these make it the form, not a paper that names it
_FORM = (r"na[mn][ae]\s*\w+\s*berdaftar|na[mn][ae]\s*pem\w{3,6}\b", r"c[h]?as+is", r"n[oö0]\.?\s*enjin|/\s*(?:n[oö0]\.?\s*)?enjin",
         r"buatan", r"nama\s*model", r"keupayaan", r"bahan\s*bakar", r"kelas\s*kegunaan", r"jenis\s*badan",
         r"tarikh\s*pendaftaran", r"status\s*(?:asal|pemunya)", r"n[oö0]\.?\s*pendaftaran")
_INSURER = re.compile(r"insur|takaful|premium|polis[iy]\b|schedule|jadual|cover\s*note", re.I)
_ABOUT_IT = re.compile(r"\W*(?:borang\s*)?(?:permohonan|senarai\s*semak|application|checklist)\b", re.I)


def is_certificate(lines: list[dict]) -> bool:
    """Whether a page is the ownership certificate or the registration card before it, for naming
    it: the heading stands as a line of its own and three of the form's labels stand under it. An
    SSM certificate ("Perakuan Pendaftaran"), a bank's release letter and a workshop's invoice name
    the vehicle's papers or carry a label or two of them; they are not the form."""
    heads, below = headings.under(lines, TITLES)
    if not heads:
        return False
    first = min(headings.top(h) for h in heads)
    # a form ABOUT the certificate prints its name too, under its own heading: an application to transfer it, a checklist
    if any(headings.top(ln) < first and len(ln["text"].split()) <= 8 and _ABOUT_IT.match(ln["text"]) for ln in lines):
        return False
    whole = " ".join(ln["text"] for ln in lines)
    if len({m.lower() for m in _INSURER.findall(whole)}) >= 2:  # a schedule prints the card's name as a label
        return False
    text = "\n".join(ln["text"] for ln in below)
    return sum(1 for label in _FORM if re.search(label, text, re.I)) >= 3


def _todays(lines: list[dict]) -> bool:
    """Whether a page is the certificate of today and not the card before it: its name on a line,
    or its heading with a letter misread, or the English heading the MyJPJ app gives it."""
    return any(_TODAY.search(ln["text"]) or headings.is_title(ln["text"], _CERTIFICATE_TITLES) for ln in lines)


def layout(lines: list[dict]) -> Optional[str]:
    """Which of the two papers a page is, as one of `LAYOUTS`; None where the page does not show
    it. Only a heading that stands as a heading says so, and only one of the two: a page that is
    read by the older card's rules for want of the certificate's name (a look-alike read on the
    caller's word) is not reported as the card, and a page headed as both is neither."""
    today = any(headings.is_title(ln["text"], _CERTIFICATE_TITLES) for ln in lines)
    before = any(headings.is_title(ln["text"], _CARD_TITLES) for ln in lines)
    if today == before:
        return None
    return "vehicle_ownership_certificate" if today else "old_vehicle_registration_card"


def _is_old_card(lines: list[dict]) -> bool:
    """Which rules a page is read by. Its heading says so where it stands as one; else the
    certificate's name on a line does (the older card's notes may speak of "pemilikan kenderaan")."""
    which = layout(lines)
    return which == "old_vehicle_registration_card" if which else not _todays(lines)


def _is_heading(text: str) -> bool:
    """The document's own heading, also with a letter or two misread or its end cut off by the photo."""
    text = text.strip()
    if _HEADING.fullmatch(text):
        return True
    key = re.sub(r"[^a-z]", "", text.lower())
    return 14 <= len(key) <= 30 and any(
        difflib.SequenceMatcher(None, key, part).ratio() >= 0.85
        for t in TITLES
        for part in (t[:len(key) + 1], t[-len(key) - 1:]))  # its start or its end may be cut off or stand on another line


def _value(text: str) -> Optional[str]:
    text = re.sub(r"^[\s:;.]+", "", text).strip()
    return None if _EMPTY.match(text) else " ".join(text.split())


def _left(line: dict) -> float:
    return min(p[0] for p in line["box"])


def parse(pages: list[dict]) -> Optional[dict]:
    """The certificate's fields, or None when the pages are not this certificate. `sources` in the
    answer gives the line each value was taken from."""
    for page in pages:
        lines = page.get("lines") or []
        whole = " ".join(ln["text"] for ln in lines)
        if not is_certificate(lines) and (not any(_is_heading(ln["text"]) for ln in lines) or _OTHER.search(whole)):
            continue
        found = _page(lines, page.get("width") or 0, page.get("laid") or [])
        if found[0].get("plate_number") or sum(1 for v in found[0].values() if v) >= 4:
            # where the older card shows a claim: whether it stands (false) or is stamped as cancelled (true)
            extra = {} if found[2] is None else {"ownership_claim_cancelled": found[2]}
            return {"fields": found[0], "confidence": found[1], "extra": extra, "page": page.get("page", 1)}
    return None


def _claim(lines: list[dict], laid: list) -> tuple:
    """The financier's claim in the older card's office part: (the line it stands on, the name of
    the financier whose claim stands), and whether the card shows the claim as cancelled: True, False
    for a claim that stands, None where the card shows no claim at all. The rows there are numbered
    in the order they were entered, so the last claim printed is the one that counts. Its
    cancellation is a stamp laid across its own row (`laid`: the lines that lie across the page's
    print), which often hides the name; a stamp over an earlier row withdrew an earlier claim. A
    cancelled claim gives no name: the name is of a claim that stands."""
    claims = []
    for ln in sorted(lines, key=headings.top):
        m = _CLAIM.search(ln["text"])
        if not m:
            continue
        # the name stands after the colon ("OLEH :" before it is often misread, and is then no name)
        rest = ln["text"][m.end():] if m.group("colon") else ""
        number = _CLAIM_NUMBER.search(rest)
        name = _value(rest[:number.start()] if number else rest)
        # a financier's name: capitals with at least one whole word, not a number or a lone mark
        named = bool(name and re.fullmatch(r"[A-Z0-9][A-Z0-9 .,'&()/\-]{2,70}", name) and re.search(r"[A-Z]{3}", name))
        # the stamp was read on the claim's own line: what stands there is then no name
        stamped = bool(name and (_CANCELLED.search(name) or _OVER_NAME.search(headings.key(name))))
        claims.append((ln, name if named else None, stamped))
    stamps = [ln for ln in list(lines) + list(laid) if _CANCELLED.search(ln["text"]) and not _CLAIM.search(ln["text"])]
    if not claims:  # the stamp may hide the whole entry: one that names the financiers' system can only be a claim's
        return None, (True if any(_WITHDRAWN.search(headings.key(ln["text"])) for ln in stamps) else None)
    line, name, stamped = claims[-1]
    y0, y1 = headings.top(line), max(p[1] for p in line["box"])
    across = any(min(y1, max(p[1] for p in st["box"])) - max(y0, headings.top(st)) > 0.3 * (y1 - y0) for st in stamps)
    cancelled = stamped or across
    return (line, None if cancelled else name), cancelled


def _page(lines: list[dict], width: float, laid: Optional[list] = None):  # noqa: ANN202
    fields: dict = {name: None for name in FIELDS}
    sure: dict = {}
    conditions: list[str] = []
    old_card = _is_old_card(lines)
    claim, cancelled = _claim(lines, laid or []) if old_card else (None, None)
    if old_card:
        right = [ln for ln in lines if width and _left(ln) > 0.5 * width]
        lines = [ln for ln in lines if not (ln in right and _WEIGHTS.fullmatch(ln["text"].strip()))]
        for ln in right:  # the owner's number stands at the right of the name, above its kind in brackets: [MAL], [SKT]
            if re.fullmatch(r"[0-9A-Z][0-9A-Z\-]{5,13}", ln["text"].strip()) and any(ch.isdigit() for ch in ln["text"]) \
                    and not re.search(r"siri", ln["text"], re.I) and fields["owner_id_number"] is None:
                fields["owner_id_number"], sure["owner_id_number"] = ln["text"].strip(), ln.get("confidence") or 1.0
        lines = [ln for ln in lines if not re.fullmatch(r"\W?[A-Z]{3}\W?", ln["text"].strip()) and ln["text"].strip() != fields["owner_id_number"]]
    rows = engine._rows(lines)
    first_label = None
    value_column = None  # where the values start: a line there with no label continues the value above
    last: Optional[str] = None
    pending = None  # a label whose value has not been seen yet
    serial = None
    for row in rows:
        text = "  ".join(ln["text"] for ln in row)
        marks = list(_LABEL.finditer(text))
        if TITLE.search(text) or re.search(r"jabatan\s*pengangkutan", text, re.I) or any(_is_heading(ln["text"]) for ln in row):
            for ln in row:  # the certificate's own number stands at the right of the heading
                if width and _left(ln) > 0.7 * width and re.fullmatch(r"[A-Z0-9]{6,12}", ln["text"].strip()):
                    serial = ln
            continue
        if old_card and re.search(r"untuk\s*kegunaan\s*pejabat|nota\s*penting|tandatangan\s*pemunya", text, re.I):
            break  # the office's part and the notes: nothing of the vehicle below
        if not marks:
            if first_label is None:
                for ln in row:
                    if width and _left(ln) > 0.7 * width and re.fullmatch(r"[A-Z0-9]{6,12}", ln["text"].strip()):
                        serial = ln
                continue
            value = _value(text)
            if value is None:
                continue
            if isinstance(pending, str) and fields[pending] is None and pending not in ("weights", "registration_conditions"):
                fields[pending], sure[pending] = value, min((ln.get("confidence") or 1.0) for ln in row)
                pending = None  # the value stood a little lower than its label
            elif fields["owner_id_number"] is None and re.fullmatch(r"\d{12}", value.replace(" ", "")):
                fields["owner_id_number"] = value.replace(" ", "")  # twelve digits whose label "No. ID" was not read
            elif last == "registration_conditions":
                conditions.append(value)
            elif old_card and last == "fuel_type" and fields["colour"] is None and re.fullmatch(r"[A-Z ]{3,20}", value):
                fields["colour"] = value  # the colour stands under the fuel; its label "Warna" is often not read
            elif last == "owner_address" and value_column is not None and _left(row[0]) > value_column - 0.05 * max(width, 1):
                fields[last] = (fields[last] + ", " + value) if fields[last] else value
            continue
        first_label = first_label or row
        low = min((ln.get("confidence") or 1.0) for ln in row)
        for n, m in enumerate(marks):
            target = LABELS[int(m.lastgroup[1:])][1]
            value = _value(text[m.end():marks[n + 1].start() if n + 1 < len(marks) else len(text)])
            last = target if isinstance(target, str) else target[0]
            pending = target if value is None else None
            if value is not None and value_column is None and len(row) > 1:
                value_column = _left(row[1])
            if target == "registration_conditions":
                if value:
                    conditions.append(value)
                continue
            if value is None:
                continue
            if isinstance(target, tuple):  # two values on the line, set apart by a stroke
                parts = [p.strip() or None for p in value.split("/", 1)] + [None]
                for name, part in zip(target, parts):
                    if part and fields[name] is None:
                        fields[name], sure[name] = part, low
            elif target == "owner_name" and fields["owner_name"]:
                fields["owner_name"] += " " + value  # the rest of a long name, on the label's second line
            elif target == "weights" and fields["weights"]:
                fields["weights"] += " / " + value
            elif fields[target] is None:
                fields[target], sure[target] = value, low
    if serial is not None:
        fields["certificate_serial"], sure["certificate_serial"] = serial["text"].strip(), serial.get("confidence") or 1.0
    if conditions:
        fields["registration_conditions"] = "\n".join(conditions)
    if claim is not None and claim[1]:
        fields["ownership_claim"], sure["ownership_claim"] = claim[1], claim[0].get("confidence") or 1.0
    for name in ("engine_capacity_cc", "year_made"):  # "1597 S.P" is 1597
        m = re.match(r"\d{2,5}", fields[name] or "")
        fields[name] = m.group(0) if m else fields[name]
    seats = re.fullmatch(r"(\d{1,2})(?:\s*orang)?", (fields["seating_capacity"] or "").lower())
    fields["seating_capacity"] = seats.group(1) if seats else None  # a number of seats, or nothing: never the next row's words
    for name in ("registration_date", "print_date"):  # the certificate prints day/month/year
        m = re.fullmatch(r"(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{4})", fields[name] or "")
        if m:
            fields[name] = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    for name in ("plate_number", "chassis_number", "engine_number", "owner_id_number"):
        if fields[name]:
            fields[name] = re.sub(r"[\s\-]" if name == "plate_number" else r"\s", "", fields[name]).upper()
    return fields, sure, cancelled
