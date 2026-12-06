"""The Malaysian vehicle ownership certificate (Sijil Pemilikan Kenderaan, the "geran" issued by
JPJ), read by its labels.

The certificate is a form: a label at the left, a colon, the value at the right. Each value is
taken from the line of its label, so nothing is guessed and no model is asked. Both printings are
read: the one with a label of its own for each value, and the later one that puts two values on a
line ("No. Chasis/No. Enjin : A / B"). Anything else goes to the model as before.

Two papers are read, and `layout` says which a page is: the certificate of today, on paper or as
the MyJPJ app shows it (its heading may then be in English), and the registration card it
replaced (Perakuan Pendaftaran Kenderaan). Only the older card prints the seats and, in the
office's part at its foot, a financier's claim on the vehicle.

A label's word counts as a label only where the form puts one (see `_labels`): names and addresses
hold the same words. A value that breaks its own shape is given up and the rest of the page read; a
page with several such values (read in the wrong order) is given up, not answered."""
from __future__ import annotations

import difflib
import math
import re
import unicodedata
from typing import Optional

from . import engine, headings

# the certificate of today, and the registration card it replaced (Perakuan Pendaftaran Kenderaan)
TITLE = re.compile(r"sijil\s*pemilikan\s*kenderaan|perakuan\s*pendaftaran\s*kenderaan|vehicle\s*ownership\s*certificate", re.I)
# the older card's column of weights at the right (B.D.M/B.G.K, B.T.T., B.G.1 ... B.G.12): labels with nothing to read,
# also where the number beside one was read into its line ("Berat Kerb 1040 KG")
_WEIGHTS = re.compile(r"\.?[B8]\s?\.?\s?[DGT]\s?\.?\s?[\dMTKGB./ ]*[:\-– ]*|berat\s*kerb[:\-– ]*(?:\d[\d,.]*\s*(?:kg)?\.?)?", re.I)
# such a label read into the value beside it on its row ("PETROL .B.T.9", "PETROL Berat Kerb"): cut off the value
_WEIGHTS_TAIL = re.compile(r"\s+(?:\.?[B8]\s?\.\s?[A-Z]\s?\.\s?[A-Z0-9]{1,2}\.?(?=[\s:/\-]|$)|(?:berat\s+)?kerb\b).*$", re.I)
# a chassis and an engine number on one line, set apart by a stroke ("PM2B301S009912345 / 1NR7654"): what the line holds
# after the label's last word; the label before it may be cut short, misread or run into it ("/ No. Enjln :")
_PAIR = re.compile(r"(?:^|(?<=[\s:]))(?P<a>[A-Z0-9][A-Z0-9\-]{5,19})\s*/\s*(?P<b>[A-Z0-9][A-Z0-9\-]{3,19})$", re.I)
# a maker's name and its model on one line, set apart by a stroke with a space beside it ("PERODUA / MYVI 1.5 AV")
_MAKE_MODEL = re.compile(r"(?P<a>[A-Z][A-Z .&\-]{1,24}?)(?:\s+/\s*|\s*/\s+)(?P<b>\S.*)$", re.I)
# a weight as the card prints it beside such a label: "1040", "1,040 KG"
_WEIGHT = re.compile(r"(?:\d{3,6}|\d{1,3}[,.]\d{3})\s*(?:kg)?\.?", re.I)
# a line that is the document's own heading: insurance schedules print "No. Perakuan Pendaftaran Kenderaan" as a label
_HEADING = re.compile(r"\W*(?:sijil\s*pemilikan\s*kenderaan|perakuan\s*pendaftaran\s*kenderaan|vehicle\s*ownership\s*certificate)\W*",
                      re.I)
_OTHER = re.compile(r"insur|takaful|polis[iy]\b|schedule|jadual", re.I)
# the MyJPJ app's own words around the certificate's picture: its buttons and its page's title and tabs, never a value
_APP_WORDS = re.compile(r"\W*(?:back|front|fullscreen\s*view|vehicle\s*information|motor\s*vehicle\s*licen[cs]e)"
                        r"(?:\W+(?:back|front|fullscreen\s*view|vehicle\s*information|motor\s*vehicle\s*licen[cs]e))*\W*", re.I)
# label -> the field, or the two fields of a line that carries two values
LABELS = [
    (r"(?:n[oö0]\.?\s*)?c[h]?as+is\s*/\s*(?:n[oö0]\.?\s*)?enjin", ("chassis_number", "engine_number")),
    # its first word may be misread ("Buatn / Nama Model"): the stroke and "Nama Model" after it say it is this label
    (r"(?:buatan|[a-z]\w{3,6})\s*/\s*nama\s*model", ("make", "model")),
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
# every label is held to a word's edge: the letters of "No ID" stand in ARNOLD, of "Warna" in SWARNA, of "Buatan" in PEMBUATAN
_LABEL = re.compile("|".join(f"(?P<l{n}>(?<![A-Za-z0-9])(?:{p})(?![A-Za-z]))" for n, (p, _) in enumerate(LABELS)), re.I)
_EMPTY = re.compile(r"^[\s:.\-–—_]*$")
FIELDS = ("plate_number", "owner_id_number", "owner_id_type", "owner_name", "owner_address", "chassis_number", "engine_number", "make",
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
_CLAIM_WORDS = "hakmilikdituntut"  # the same words as letters, for a line on which one of them was misread
# where the claim's name ends: at its number's label ("NO SIRI", also with a letter misread: "NO 5IRI", "NO SIR1"), or at
# the number itself where the label was not read (four digits in a row; a company's number in brackets is of the name)
_CLAIM_NUMBER = re.compile(r"\bn[o0]\.?\s*siri\b|\bn[o0]\.?\s*[a-z0-9]{3,5}\b\s*[:.]?\s*(?=[a-z0-9/\-]*\d{4})"
                           r"|(?<![(\w])(?=[a-z0-9/\-]{8,}(?:\s|$))(?=[a-z0-9/\-]*\d{4})|(?<![(\w\-])\d{5,7}\s*$", re.I)
# a cancellation stamp's words, standing as a word or run into the name they were stamped over ("BATAL MELALUI
# SISTEM FIS", "DIBATALKAN: <number>"); the letters alone would also be found in a name ("SAHABAT ALAM")
_CANCELLED = re.compile(r"\b(?:DI)?BATAL|DIBATALKAN|BATAL\s*(?:MELALUI|TUNTUTAN)|SISTEM\s*FIS", re.I)
# the same words with a letter misread (I as 1 or l, B as 8, L as I): two of the four are the stamp, one alone is a word
_STAMP_WORDS = tuple(re.compile(w, re.I) for w in (r"\b(?:D[I1L])?[B8]ATA[LI1](?:KAN)?\b|(?<![A-Z])BATAL(?=MELALUI|TUNTUTAN|[^A-Z]|$)", r"MELALU[I1L]", r"S[I1L]STEM", r"\bF[I1L]S\b"))
_CANCELLED_MISREAD = re.compile(r"D[I1L][B8]ATA[LI1]KAN", re.I)
_WITHDRAWN = re.compile(r"batalmelalui|sistemfis|bataltuntutan|tuntutan(?:hakmilik)?dibatal")  # a claim's, wherever it lies
_OVER_NAME = re.compile(r"batal\w?kan|batalmelalui|sistemfis|bataltuntutan")  # the stamp read into the name's letters, one misread
# the office's part of the older card: its heading and the heading of its rows; then the lines that end the vehicle's
# part with them (the owner's signature above the office's part, the notes below it)
_OFFICE = ("untukkegunaanpejabat", "pindaanbutiran")
_FOOT = _OFFICE + ("tandatanganpemunyaberdaftar", "notapenting")
_OFFICE_HEADING = re.compile(r"untuk\s*kegunaan\s*pejabat|pindaan\s*butiran", re.I)
_STOP = re.compile(r"untuk\s*kegunaan\s*pejabat|nota\s*penting|tandatangan\s*pemunya", re.I)
# what only the older card prints beside its office part: the seats, the kerb weight, the owner's kind in brackets
_CARD_ONLY = re.compile(r"\W*(?:muatan\s*tempat|berat\s*kerb)", re.I)
_BRACKETED = re.compile(r"[\[({][A-Z]{3}[\])}]")
_KIND = re.compile(r"\W?[A-Z]{3}\W?")  # the owner's kind under the owner's number: [MAL], [SKT]
_OWNER = re.compile(r"\W*na[mn][ae]\s*(?:\w+\s*berdaftar|pem\w{3,6}\b)", re.I)  # the owner's label where it starts a line
_OWNERS_NUMBER = re.compile(r"[0-9A-Z][0-9A-Z\-]{5,13}")
# the owner's kind as the older card tags it: a person (warganegara Malaysia) or a company (syarikat)
_KINDS = {"MAL": "person", "SKT": "company"}
# a company's registration number: the older one with its check letter ("123456-X", "AS0012345-H"); the twelve digits
# SSM gives since 2019 start with the year and the entity's code ("201901000005")
_COMPANY_NUMBER = re.compile(r"(?:[A-Z]{2,3})?\d{1,7}-[A-Z]")
_COMPANY_NUMBER_BARE = re.compile(r"(?:[A-Z]{2,3})?\d{1,7}[A-Z]")  # its stroke not read: a company's only beside a company's name
_SSM_NUMBER = re.compile(r"(?:19|20)\d{2}0[1-6]\d{6}")
# a name that is a company's, not a person's
_COMPANY_NAME = re.compile(r"\b(?:SDN\.?\s*BHD|BHD|BERHAD|PLT|LTD|LIMITED|ENTERPRISE|TRADING|CORPORATION|CORP|HOLDINGS|"
                           r"RESOURCES|INDUSTRIES|SERVICES|KOPERASI|SYARIKAT|COMPANY|AGENCY|TRAVEL|TRANSPORT|MOTOR)\b", re.I)
# what the form prints under its heading: three of these make it the form, not a paper that names it
_FORM = (r"na[mn][ae]\s*\w+\s*berdaftar|na[mn][ae]\s*pem\w{3,6}\b", r"c[h]?as+is", r"n[oö0]\.?\s*enjin|/\s*(?:n[oö0]\.?\s*)?enjin",
         r"buatan", r"nama\s*model", r"keupayaan", r"bahan\s*bakar", r"kelas\s*kegunaan", r"jenis\s*badan",
         r"tarikh\s*pendaftaran", r"status\s*(?:asal|pemunya)", r"n[oö0]\.?\s*pendaftaran")
_INSURER = re.compile(r"insur|takaful|premium|polis[iy]\b|schedule|jadual|cover\s*note", re.I)
# another paper's own heading: a form about the certificate, a letter, a workshop's or a shop's paper
_ABOUT_IT = re.compile(r"\W*(?:borang\s*)?(?:permohonan|senarai\s*semak|application|check\s*list|surat|letter|job\s*sheet|work\s*order|"
                       r"arahan\s*kerja|(?:tax\s*|cash\s*)?invoice|invois|resit|(?:official\s*)?receipt|sebut\s*harga|quotation)\b", re.I)


def _printed(lines: list[dict], words: re.Pattern) -> set:
    """Which of an insurer's words a page prints the way a schedule does: in a heading or a label,
    that is on a short line and before its colon. A card's note ("Kenderaan ini hendaklah dilindungi
    oleh polisi insurans yang sah.") and a condition of registration hold the same words in a
    sentence or a value, and are no schedule for it."""
    found: set = set()
    for ln in lines:
        head = re.split(r"[:;]", ln["text"], maxsplit=1)[0].strip()
        # at most five words, and not a short sentence either: one ends in a full stop after a whole word ("No." does not)
        if len(re.findall(r"[^\W\d_]+", head)) <= 5 and not re.search(r"[^\W\d_]{3}\.$", head):
            found |= {m.lower() for m in words.findall(head)}
    return found


def _quotes(lines: list[dict]) -> bool:
    """Whether a page only quotes the certificate's or the card's name: another paper's own heading
    stands above the name, or is the line next under it. A workshop's job sheet, an application to
    transfer the vehicle, a checklist and a bank's letter print the name over a few of the form's
    labels; they are papers about it."""
    heads, below = headings.under(lines, TITLES)
    if not heads:
        return False
    first = min(headings.top(h) for h in heads)
    near = [ln for ln in lines if headings.top(ln) < first] + sorted(below, key=headings.top)[:1]
    return any(len(ln["text"].split()) <= 8 and _ABOUT_IT.match(ln["text"]) for ln in near)


def is_certificate(lines: list[dict]) -> bool:
    """Whether a page is the ownership certificate or the registration card before it, for naming
    it: the heading stands as a line of its own and three of the form's labels stand under it. An
    SSM certificate ("Perakuan Pendaftaran"), a bank's release letter and a workshop's invoice name
    the vehicle's papers or carry a label or two of them; they are not the form."""
    heads, below = headings.under(lines, TITLES)
    # a paper ABOUT the certificate prints its name too, under its own heading: an application to transfer it, a job sheet
    if not heads or _quotes(lines):
        return False
    if len(_printed(lines, _INSURER)) >= 2:  # a schedule prints the card's name as a label
        return False
    text = "\n".join(ln["text"] for ln in below)
    return sum(1 for label in _FORM if re.search(label, text, re.I)) >= 3


def _todays(lines: list[dict]) -> bool:
    """Whether a page is the certificate of today and not the card before it: its name on a short
    line (a heading or a label; a sentence of the older card's notes speaks of "pemilikan kenderaan"
    too), or its heading with a letter misread, or the English heading the MyJPJ app gives it."""
    return any((_TODAY.search(ln["text"]) and len(ln["text"].split()) <= 5) or headings.is_title(ln["text"], _CERTIFICATE_TITLES)
               for ln in lines)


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


def _office_heading(text: str) -> bool:
    """The heading of the older card's office part ("UNTUK KEGUNAAN PEJABAT") or of its rows
    ("PINDAAN BUTIRAN"), also with a letter misread or its end cut off."""
    return headings.is_title(text, _OFFICE) or (len(text.split()) <= 6 and bool(_OFFICE_HEADING.search(text)))


def _claim_words(text: str) -> Optional[tuple]:
    """Where a claim's words end on a line ("HAKMILIK DITUNTUT OLEH :") and whether their colon
    was read; None for a line that is no claim. A letter or two of the words may be misread
    ("HAKMlLIK", "DITUNTUI", "DI TUNTUT"): a claim not known for one would be answered as no claim
    at all, which is the opposite of what the card shows."""
    m = _CLAIM.search(text)
    if m:
        return m.end(), bool(m.group("colon"))
    # the line starts with the words, behind its row's number: "2. HAKMlLIK DITUNTUT OLEH :"
    m = re.match(r"\s*(?:\d{1,2}\s*[.)]\s*)?(?P<words>[^:;]*)(?P<colon>[:;])?", text)
    key = headings.key(m.group("words"))
    if len(key) < len(_CLAIM_WORDS) - 2 or difflib.SequenceMatcher(None, key[:len(_CLAIM_WORDS)], _CLAIM_WORDS).ratio() < 0.85:
        return None
    # the words and "OLEH" alone stand before the colon; with more there, or no colon, what follows is no name
    named = bool(m.group("colon")) and len(key) <= len(_CLAIM_WORDS) + 6
    return (m.end(), True) if named else (len(text), False)


def _card_marks(lines: list[dict]) -> bool:
    """Whether a page shows what only the older card prints: the office's part or a claim in it,
    the seats, the kerb weight, the owner's kind in brackets."""
    return any(_office_heading(ln["text"]) or _claim_words(ln["text"]) is not None or _CARD_ONLY.match(ln["text"])
               or _BRACKETED.fullmatch(ln["text"].strip()) for ln in lines)


def _is_old_card(lines: list[dict]) -> bool:
    """Which rules a page is read by. Its heading says so where it stands as one; else what only
    the older card prints does (its heading may be cut off, and its notes speak of "pemilikan
    kenderaan"); else the certificate's name on a short line says it is today's paper."""
    which = layout(lines)
    if which:
        return which == "old_vehicle_registration_card"
    return _card_marks(lines) or not _todays(lines)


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


# a word of the MyJPJ app's diagonal watermark ("Di MyJPJ ...") as OCR reads it into a line of the certificate
_WATERMARK = re.compile(r"\W*(?:Di|My(?:[JI]P[JI]?)?)\W*")  # "MyJPJ", also cut short by the photo ("My", "MyJP")


def _plain(text: str, old_card: bool = False) -> str:
    """A line of the owner's name or address as printed: the accents OCR put on plain capitals folded away
    ("\u00c9" is E), and on the app's certificate a word of its watermark ("Di", "MyJPJ") read into a line printed
    in capitals dropped. Any other word with a small letter is the owner's own ("bin", "a/l", "Sdn Bhd", "Kg") or a
    capital OCR read small ("SITl"), and is kept."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    if old_card:
        return text
    words = text.split()
    mark = [w for w in words if _WATERMARK.fullmatch(w)]
    rest = [w for w in words if w not in mark]
    if mark and any(re.search(r"[A-Z]", w) for w in rest) and not any(re.search(r"[a-z]", w) for w in rest):
        text = " ".join(rest)
    return text


def _condition(value: Optional[str]) -> bool:
    """A registration condition holds words: digits, a sign or a stamp's date and time alone beside its label are the
    phone's battery or clock, or a mark on the paper ("59", "+12", "12/03/2024 10:15")."""
    return bool(value) and re.search(r"[A-Za-z]{2,}", value) is not None


def _left(line: dict) -> float:
    return min(p[0] for p in line["box"])


def _bottom(line: dict) -> float:
    return max(p[1] for p in line["box"])


def _middle(line: dict) -> float:
    return (headings.top(line) + _bottom(line)) / 2


def _level(a: dict, b: dict) -> bool:
    """Whether two lines stand on one level, as `engine._rows` joins them into a row."""
    return abs(_middle(a) - _middle(b)) < 0.5 * max(_bottom(a) - headings.top(a), _bottom(b) - headings.top(b))


def _out_of_shape(fields: dict) -> list:
    """The values taken that break their own shape: an owner's number of more than 14 characters (a
    company's old number in brackets after it not counted), an engine or a chassis number of more
    than 20, a chassis number with no digit (the maker's serial ends it), a fuel that holds a digit
    (a biodiesel's grade, "B10", aside), a name that holds a number, a year or an engine size with
    no digit. One such value is a misread or two values glued: it is given up and the rest of the page
    is read (`parse`). Two or more are what a screen that sets labels and values in two columns gives
    when read row by row (values glued, or each under its neighbour's label), or a page read upside
    down (the owner's name under the chassis's label): then the page is given up."""
    bad = []
    chassis = fields["chassis_number"] or ""
    # a company's number is printed with its old number in brackets after it ("201901000005 (1312525-A)"), which is
    # still one value
    owner = re.sub(r"\s*[(/]\s*(?:\d{12}|\d{1,7}-?[A-Z])\)?$", "", fields["owner_id_number"] or "")
    if len(owner) > 14:
        bad.append("owner_id_number")
    if len(fields["engine_number"] or "") > 20:
        bad.append("engine_number")
    if len(chassis) > 20 or (chassis and not any(ch.isdigit() for ch in chassis)):
        bad.append("chassis_number")
    if re.search(r"\d", re.sub(r"\bB\d{1,2}\b", "", fields["fuel_type"] or "")):
        bad.append("fuel_type")
    if len(re.findall(r"\d", fields["owner_name"] or "")) >= 6:
        bad.append("owner_name")
    bad += [name for name in ("year_made", "engine_capacity_cc") if fields[name] and not re.search(r"\d", fields[name])]
    return bad


def _mykad(digits: str) -> bool:
    """Twelve digits that are an identity card's: the holder's birth date first (YYMMDD)."""
    return bool(re.fullmatch(r"\d{12}", digits)) and 1 <= int(digits[2:4]) <= 12 and 1 <= int(digits[4:6]) <= 31


def owner_id_type(number: Optional[str], name: Optional[str], tag: Optional[str] = None) -> Optional[str]:
    """Whether the owner is a person or a company: "person", "company", or None where that is not
    known. The older card's tag under the owner's number says so ([MAL] a person, [SKT] a company);
    else the number's shape: a company's registration number with its check letter, or SSM's twelve
    digits beside a company's name, is a company's; twelve digits of a birth date, beside a name that
    is not a company's, are an identity card's."""
    if tag in _KINDS:
        return _KINDS[tag]
    number = re.sub(r"\s", "", number or "").upper()  # the stroke of a company's "123456-X" is kept: it is what says so
    if not number:
        return None
    company_name = bool(_COMPANY_NAME.search(name or ""))
    # a company's number may carry its other number in brackets or after a stroke: "201901000005(1312525-A)"
    parts = [p for p in re.split(r"[()/]", number) if p]
    if len(parts) > 1:
        return "company" if any(_COMPANY_NUMBER.fullmatch(p) or _SSM_NUMBER.fullmatch(p) for p in parts) else None
    if _COMPANY_NUMBER.fullmatch(number) or (_COMPANY_NUMBER_BARE.fullmatch(number) and company_name):
        return "company"
    digits = number.replace("-", "")
    if _SSM_NUMBER.fullmatch(digits) and company_name:
        return "company"
    if _mykad(digits) and not company_name:
        return "person"
    return None


def parse(pages: list[dict]) -> Optional[dict]:
    """The certificate's fields, or None when the pages are not this certificate. `sources` in the
    answer gives the line each value was taken from. For the older card `extra` says what was seen
    of a financier's claim: `ownership_claim_cancelled` where a claim is shown, and
    `ownership_claim_part_read`, whether the office's part it stands in was read at all."""
    for page in pages:
        lines = page.get("lines") or []
        if _quotes(lines):  # another paper that prints the certificate's name: not read, whatever the caller took it for
            continue
        if not is_certificate(lines) and (not any(_is_heading(ln["text"]) for ln in lines) or _printed(lines, _OTHER)):
            continue
        old_card, laid = _is_old_card(lines), page.get("laid") or []
        fields, sure, cancelled, swapped = _page(lines, page.get("width") or 0, laid, old_card)
        # several values out of their shape are a page read in the wrong order (`_out_of_shape`): left to the model
        if swapped or not (fields.get("plate_number") or sum(1 for v in fields.values() if v) >= 4):
            continue
        extra: dict = {}
        # a page read by the older card's rules for want of a heading is not known to be the card: only one that shows
        # it is says whether its office part was seen
        if old_card and (layout(lines) == "old_vehicle_registration_card" or _card_marks(lines)):
            seen = cancelled is not None or _office_part(lines, laid)
            if not seen:  # the foot of the card may be a photo of its own: a page with the office's part and no heading
                apart = [p for p in pages if p is not page and not any(_is_heading(ln["text"]) for ln in p.get("lines") or [])
                         and _office_part(p.get("lines") or [], p.get("laid") or [])]
                if apart:
                    claim, cancelled = _claim(apart[0].get("lines") or [], apart[0].get("laid") or [])
                    if claim is not None and claim[1]:
                        fields["ownership_claim"], sure["ownership_claim"] = claim[1], claim[0].get("confidence") or 1.0
                    seen = True
            # false: the claim's place is not on the pages read, which is not the same as a card that shows no claim
            extra["ownership_claim_part_read"] = seen
        if cancelled is not None:  # where the older card shows a claim: whether it stands (false) or is cancelled (true)
            extra["ownership_claim_cancelled"] = cancelled
        return {"fields": fields, "confidence": sure, "extra": extra, "page": page.get("page", 1)}
    return None


def _stamp_words(text: str) -> int:
    """How many of the four words of the office's stamp a text holds, a letter of each misread or not."""
    return sum(1 for word in _STAMP_WORDS if word.search(text))


def _short_capitals(text: str, most: int) -> bool:
    """A stamp or an entry of the office: a few words in capitals, not a sentence of the card's notes."""
    return len(text.split()) <= most and not re.search(r"[a-z]", text)


def _is_stamp(text: str) -> bool:
    """Whether a text is, or holds, a cancellation's stamp: its words as printed, or two of them
    with a letter misread ("BATAI MELALUI SISTEM F1S", "DIBATAIKAN"). Read loosely they count only
    in a few capitals: the notes say "melalui sistem" in a sentence."""
    if _CANCELLED.search(text):
        return True
    return _short_capitals(text, 6) and (_stamp_words(text) >= 2 or bool(_CANCELLED_MISREAD.search(text)))


def _says_withdrawn(text: str) -> bool:
    """Whether a stamp or an entry names the financiers' system or the claim it withdraws: that can
    only be a claim's cancellation, where "BATAL" or "DIBATALKAN" alone may cancel anything. Read
    loosely (two of the stamp's words, a letter of each misread or not) it must hold "BATAL" or
    "FIS": "MELALUI SISTEM" alone is said by an ordinary amendment ("PINDAAN WARNA MELALUI
    SISTEM") or a note ("BAYARAN MELALUI SISTEM FPX"), which withdraw nothing."""
    if _WITHDRAWN.search(headings.key(text)):
        return True
    return _short_capitals(text, 6) and _stamp_words(text) >= 2 \
        and bool(_STAMP_WORDS[0].search(text) or _STAMP_WORDS[3].search(text))


def _office_part(lines: list[dict], laid: list) -> bool:
    """Whether the office's part of the older card was read at all: its heading, a claim, or a
    cancellation's stamp or entry. A photo that ends above it shows no claim and says nothing about
    one; a card whose office part is empty says there is none."""
    return any(_office_heading(ln["text"]) or _claim_words(ln["text"]) is not None for ln in lines) \
        or any(_is_stamp(ln["text"]) and len(ln["text"].split()) <= 10 for ln in list(lines) + list(laid))


def _off(line: dict, other: dict) -> float:
    """How far under the line `line` is written along the middle of `other` lies (over it: below
    zero). Measured across the line and not down the picture, so that a card photographed leaning
    is judged as a level one."""
    box = line["box"]
    cx, cy = (sum(p[n] for p in box) / len(box) for n in (0, 1))
    ox, oy = (sum(p[n] for p in other["box"]) / len(other["box"]) for n in (0, 1))
    ax, ay = box[1][0] - box[0][0], box[1][1] - box[0][1]
    bx, by = box[3][0] - box[0][0], box[3][1] - box[0][1]
    if math.hypot(bx, by) > math.hypot(ax, ay):  # written along the longer side of its box
        ax, ay = bx, by
    length = math.hypot(ax, ay)
    if not length:
        return oy - cy
    nx, ny = -ay / length, ax / length
    return ((ox - cx) * nx + (oy - cy) * ny) * (1 if ny >= 0 else -1)


def _breadth(line: dict) -> float:
    """A line's height across its own writing: the shorter side of its box."""
    box = line["box"]
    return min(math.hypot(box[1][0] - box[0][0], box[1][1] - box[0][1]), math.hypot(box[3][0] - box[0][0], box[3][1] - box[0][1]))


def _claim(lines: list[dict], laid: list) -> tuple:
    """The financier's claim in the older card's office part: (the line it stands on, the name of
    the financier whose claim stands), and whether the card shows the claim as cancelled: True, False
    for a claim that stands, None where the card shows no claim at all. The rows there are numbered
    in the order they were entered, so the last claim printed is the one that counts. Its
    cancellation is a stamp laid across its own row (`laid`: the lines that lie across the page's
    print), which often hides the name, or an entry of its own under it; a stamp over an earlier
    row withdrew an earlier claim. A cancelled claim gives no name: the name is of a claim that stands."""
    claims = []
    for ln in sorted(lines, key=headings.top):
        words = _claim_words(ln["text"])
        if words is None:
            continue
        # the name stands after the colon ("OLEH :" before it is often misread, and is then no name)
        rest = ln["text"][words[0]:] if words[1] else ""
        number = _CLAIM_NUMBER.search(rest)
        name = _value(rest[:number.start()] if number else rest)
        # a financier's name: capitals with at least one whole word, not a number or a lone mark
        named = bool(name and re.fullmatch(r"[A-Z0-9][A-Z0-9 .,'&()/\-]{2,70}", name) and re.search(r"[A-Z]{3}", name))
        # the stamp was read on the claim's own line: what stands there is then no name
        stamped = bool(name and (_is_stamp(name) or _stamp_words(name) >= 2 or _OVER_NAME.search(headings.key(name))))
        claims.append((ln, name if named else None, stamped))
    ours = {id(c[0]) for c in claims}
    stamps = [ln for ln in list(lines) + list(laid) if id(ln) not in ours and _is_stamp(ln["text"])]
    if not claims:  # the stamp may hide the whole entry: one that names the financiers' system can only be a claim's
        return None, (True if any(_says_withdrawn(ln["text"]) for ln in stamps) else None)
    line, name, stamped = claims[-1]
    own = {id(ln) for ln in lines}
    across = False
    for st in stamps:
        # a stamp is of the claim its own middle lies nearest to (of the earlier one where it lies between two), and
        # only within a line's height of it: laid at an angle over an earlier row, its upright box reaches into the next
        nearest = min(claims, key=lambda c: abs(_off(c[0], st)))[0]
        under = _off(line, st)
        if nearest is line and abs(under) <= _breadth(line):
            across = True
        # an entry of its own under the last claim, in the page's own print, that says a claim is withdrawn
        # (or a stamp below the last claim, wherever it lies: it cannot be of an earlier one)
        elif under > 0 and (id(st) in own or nearest is line) and _short_capitals(st["text"], 10) and _says_withdrawn(st["text"]):
            across = True
        # a stamp struck a little high over the only claim, leaning so that its box reaches into the claim's row: there is
        # no other claim above for it to withdraw
        elif len(claims) == 1 and -2 * _breadth(line) <= under < 0 and _bottom(st) > headings.top(line) \
                and _short_capitals(st["text"], 10) and _says_withdrawn(st["text"]):
            across = True
    cancelled = stamped or across
    return (line, None if cancelled else name), cancelled


def _owners_number(lines: list[dict], right: list, foot: Optional[float]) -> Optional[dict]:
    """The line that holds the owner's number on the older card, or None. The card prints no label
    for it: it stands at the right of the owner's name, over the owner's kind in brackets ([MAL],
    [SKT]). It is known by that place, not by being the first number in the right half, where the
    card's own serial, a weight and the claim's number stand as well. Twelve digits, an identity
    card's number, are preferred. Where neither the name's label nor the kind was read the place is
    not known, and only twelve digits standing alone between the first label and the office's part
    (`foot`: where that starts) are taken."""
    def above_foot(ln: dict) -> bool:
        return foot is None or headings.top(ln) < foot

    def twelve(ln: dict) -> bool:
        return bool(re.fullmatch(r"\d{12}", re.sub(r"-", "", ln["text"].strip())))

    shaped = [ln for ln in right if above_foot(ln) and _OWNERS_NUMBER.fullmatch(ln["text"].strip())
              and any(ch.isdigit() for ch in ln["text"]) and not re.search(r"siri", ln["text"], re.I)]
    labels = [ln for ln in lines if above_foot(ln) and _OWNER.match(ln["text"])]
    kinds = [ln for ln in right if above_foot(ln) and _KIND.fullmatch(ln["text"].strip())]
    placed = []
    if labels:  # beside the name's label, which the card breaks over two lines: "Nama Pemunya" over "Berdaftar"
        name = min(labels, key=headings.top)
        height = (_bottom(name) - headings.top(name)) or 1.0
        second = [ln for ln in lines if re.fullmatch(r"\W*berdaftar\W*", ln["text"], re.I)
                  and 0 < headings.top(ln) - headings.top(name) < 2.5 * height]
        low = max(_bottom(ln) for ln in [name] + second)
        placed += [ln for ln in shaped if headings.top(name) - height <= _middle(ln) <= low + height]
    for kind in kinds:  # directly over the owner's kind
        placed += [ln for ln in shaped if 0 < _middle(kind) - _middle(ln) <= 2.5 * max(_bottom(ln) - headings.top(ln), 1.0)
                   and min(max(p[0] for p in ln["box"]), max(p[0] for p in kind["box"])) > max(_left(ln), _left(kind))]
    if placed:
        return min(placed, key=lambda ln: (not twelve(ln), headings.top(ln), _left(ln)))
    if labels or kinds:
        return None  # its place is known and nothing stands there: it was not read
    first = [headings.top(ln) for ln in lines for m in [_LABEL.match(ln["text"].strip())]
             if m and LABELS[int(m.lastgroup[1:])][1] != "certificate_serial"]
    alone = [ln for ln in shaped if twelve(ln) and first and headings.top(ln) > min(first)]
    return alone[0] if len(alone) == 1 else None


def _labels(row: list[dict]) -> tuple:
    """A row's text and the labels on it. A label's word is a label only where the form puts one:

    - with its colon after it, wherever it stands ("No. Pendaftaran : BKV 8821 No. ID : 850505015432");
    - or at the start of a line of the row, where it is all the line holds, or no label stands
      before it on the row, or the label before it has its value already (two labels and two
      values on a row, each read as a line of its own).

    Anywhere else it is a word of a value: "SERI WARNA ENTERPRISE", "12 JALAN WARNA 3", and
    "NO 1D JALAN MERANTI" behind "Alamat :" whether it was read into the label's line or as a line
    of its own. The one label that counts without any of this is the owner's number behind the
    plate's label, where the older printing sets it: a plate holds no such words."""
    starts, text = [], ""
    for n, ln in enumerate(row):
        text += "  " if n else ""
        starts.append(len(text))
        text += ln["text"]
    kept: list = []
    for m in _LABEL.finditer(text):
        at = max(s for s in starts if s <= m.start())  # where the line it stands on starts
        end = min([s - 2 for s in starts if s >= m.end()] + [len(text)])  # and where the line it ends on ends
        first = not re.search(r"[A-Za-z0-9]", text[at:m.start()])
        alone = first and not re.search(r"[A-Za-z0-9]", text[m.end():end])
        before = kept[-1] if kept else None
        waiting = before is not None and _value(text[before.end():m.start()]) is None
        beside_plate = before is not None and LABELS[int(m.lastgroup[1:])][1] == "owner_id_number" \
            and LABELS[int(before.lastgroup[1:])][1] == "plate_number"
        # a label printed in small letters after a label that has its value: its colon may be lost, and values are capitals
        # (a value in small letters, "12 Jalan Warna 3", holds the label's word as a word of its own)
        lettered = bool(re.search(r"[a-z]", m.group(0))) and before is not None and not waiting \
            and not re.search(r"[a-z]", text[before.end():m.start()])
        if re.match(r"\s*[:;]", text[m.end():]) or alone or beside_plate or (first and not waiting) or lettered:
            kept.append(m)
    return text, kept


def _numbers(value: str, loose: bool = False) -> Optional[tuple]:
    """A chassis and an engine number printed on one line, "A / B" (the chassis first), or None. What
    stands before them is the end of a label that was cut short or misread ("/ No. Enjln :"), so it
    must start with the label's stroke or end at its colon; with `loose` (a line on which no label was
    read at all) it may be any label's words starting with "No". The chassis holds letters and digits
    (a maker's serial), the engine a digit: an owner's number "1312525-A / 201901000005" is neither."""
    m = _PAIR.search(value.strip())
    if not m:
        return None
    a, b = m.group("a"), m.group("b")
    head = value.strip()[:m.start()].strip()
    # or it is the label's second half, its stroke misread as a letter or a digit and run into it ("1No. Enjin")
    second = re.fullmatch(r"[/1lI|]?\s*n[oö0]\.?\s*enj\w{1,3}\W*", head, re.I)
    if head and not (head.startswith("/") or head.endswith((":", ";")) or second
                     or (loose and re.match(r"\W*n[o0]\b", head, re.I))):
        return None
    if len(re.findall(r"[A-Z]", a, re.I)) < 2 or len(re.findall(r"\d", a)) < 3 or not re.search(r"\d", b):
        return None
    return a, b


def _make_model(value: str) -> Optional[tuple]:
    """A maker's name and its model on one line, "PERODUA / MYVI 1.5 AV", behind what is left of a
    label cut short at its stroke ("/ Nama Model : "); None where the line is no such pair."""
    value = value.strip()
    if value.startswith("/"):
        if ":" not in value:
            return None
        value = value.split(":", 1)[1].strip()
    m = _MAKE_MODEL.fullmatch(value)
    return (m.group("a").strip(), m.group("b").strip()) if m else None


def _two(target: tuple, value: str) -> tuple:
    """The two values of a line under a label that names two, set apart by a stroke."""
    if target == ("chassis_number", "engine_number") and _numbers(value):
        return _numbers(value)
    if target == ("make", "model") and _make_model(value):
        return _make_model(value)
    return tuple((p.strip() or None) for p in value.split("/", 1)) + (None,)


def _put(fields: dict, sure: dict, target: tuple, parts: tuple, row: list) -> None:
    low = min((ln.get("confidence") or 1.0) for ln in row)
    for name, part in zip(target, parts):
        part = _value(part or "")
        if part and fields[name] is None:
            fields[name], sure[name] = part, low


def _page(lines: list[dict], width: float, laid: Optional[list] = None, old_card: Optional[bool] = None):  # noqa: ANN202
    fields: dict = {name: None for name in FIELDS}
    sure: dict = {}
    conditions: list[str] = []
    old_card = _is_old_card(lines) if old_card is None else old_card
    claim, cancelled = _claim(lines, laid or []) if old_card else (None, None)
    foot: set = set()  # the lines the vehicle's part ends at: the office's part, a claim in it, the notes
    tag = None  # the older card's tag of the owner's kind under the owner's number
    if old_card:
        ends = [ln for ln in lines if headings.is_title(ln["text"], _FOOT) or _claim_words(ln["text"]) is not None]
        foot = {id(ln) for ln in ends}
        right = [ln for ln in lines if width and _left(ln) > 0.5 * width]
        at_right = {id(ln) for ln in right}
        weights = [ln for ln in right if _WEIGHTS.fullmatch(ln["text"].strip())]
        gone = {id(ln) for ln in weights}
        # the owner's number stands at the right of the name, above its kind in brackets: [MAL], [SKT]
        office = min((headings.top(ln) for ln in ends), default=None)
        number = _owners_number(lines, right, office)
        if number is not None:
            fields["owner_id_number"], sure["owner_id_number"] = number["text"].strip(), number.get("confidence") or 1.0
            gone.add(id(number))
        # the owner's kind under the number ([MAL], [SKT]): the one under the number, else the only one the card shows
        tags = [ln for ln in lines if _KIND.fullmatch(ln["text"].strip()) and re.sub(r"\W", "", ln["text"]) in _KINDS
                and (id(ln) in at_right or re.search(r"[\[\](){}]", ln["text"])) and (office is None or headings.top(ln) < office)]
        if number is not None and tags:
            under = [ln for ln in tags if _middle(ln) > _middle(number)]
            tags = [min(under or tags, key=lambda ln: abs(_middle(ln) - _middle(number)))]
        kinds = {re.sub(r"\W", "", ln["text"]) for ln in tags}
        if len(kinds) == 1:
            tag = (kinds.pop(), tags[0].get("confidence") or 1.0)
        # a weight beside its label is no value of the left column: left in, it joins the row it is level with
        gone |= {id(ln) for ln in right if _WEIGHT.fullmatch(ln["text"].strip())
                 and any(_level(ln, w) and _left(ln) > _left(w) for w in weights)}
        # the owner's kind; a value of three capitals (BMW, KIA, MPV) stands at the left and carries no bracket
        gone |= {id(ln) for ln in lines if _KIND.fullmatch(ln["text"].strip())
                 and (id(ln) in at_right or re.search(r"[\[\](){}]", ln["text"]))}
        lines = [ln for ln in lines if id(ln) not in gone]
    lines = [ln for ln in lines if not _APP_WORDS.fullmatch(ln["text"])]
    rows = engine._rows(lines)
    first_label = None
    value_column = None  # where the values start: a line there with no label continues the value above
    last: Optional[str] = None
    pending = None  # a label whose value has not been seen yet
    serial = None
    for row in rows:
        text, marks = _labels(row)
        if TITLE.search(text) or re.search(r"jabatan\s*pengangkutan", text, re.I) or any(_is_heading(ln["text"]) for ln in row):
            for ln in row:  # the certificate's own number stands at the right of the heading
                if width and _left(ln) > 0.7 * width and re.fullmatch(r"[A-Z0-9]{6,12}", ln["text"].strip()):
                    serial = ln
            # below the labels the heading is a line of its own on the row of a value it does not belong to (the
            # English sub-heading beside the postcode on a turned screenshot): only the heading's line is dropped
            row = [ln for ln in row if ln is not serial and not (TITLE.search(ln["text"]) or _is_heading(ln["text"])
                                                                  or re.search(r"jabatan\s*pengangkutan", ln["text"], re.I))]
            # only the address runs on past such a row: a footer's date or signature beside the heading is no condition
            if first_label is None or not row or "owner_address" not in (last, pending):
                continue
            text, marks = _labels(row)
        if old_card and (_STOP.search(text) or any(id(ln) in foot for ln in row)):
            break  # the office's part and the notes: nothing of the vehicle below, and a claim's number is no serial of the card
        if not marks:
            if first_label is None:
                for ln in row:
                    if width and _left(ln) > 0.7 * width and re.fullmatch(r"[A-Z0-9]{6,12}", ln["text"].strip()):
                        serial = ln
                continue
            value = _value(text)
            if value is None:
                continue
            if pending in ("owner_name", "owner_address") or last in ("owner_name", "owner_address"):
                value = _plain(value, bool(old_card))
            # what stands under the chassis's or the engine's label may be the rest of the label ("No. Enjin", "/ No. Enjía"),
            # its digits on the next line: no number yet
            open_ = [n for n in ("chassis_number", "engine_number") if fields[n] is None or not re.search(r"\d", fields[n])]
            pair = _numbers(value, loose=True) if len(open_) == 2 else None
            if pair:
                for n in open_:
                    fields[n] = None
            if isinstance(pending, str) and fields[pending] is None and pending not in ("weights", "registration_conditions") \
                    and not (pair and pending not in ("chassis_number", "engine_number")):
                if pending in ("chassis_number", "engine_number") and pair:
                    _put(fields, sure, ("chassis_number", "engine_number"), pair, row)
                else:
                    fields[pending], sure[pending] = value, min((ln.get("confidence") or 1.0) for ln in row)
                pending = None  # the value stood a little lower than its label
            elif isinstance(pending, tuple):  # two values under a label that names both: "Buatan / Nama Model" over "A / B"
                _put(fields, sure, pending, _two(pending, value), row)
                pending = None
            elif pair:  # a chassis and an engine number behind a label not read, or misread
                _put(fields, sure, ("chassis_number", "engine_number"), pair, row)
            elif fields["owner_id_number"] is None and re.fullmatch(r"\d{12}", value.replace(" ", "")):
                fields["owner_id_number"] = value.replace(" ", "")  # twelve digits whose label "No. ID" was not read
            elif last == "registration_conditions":
                if _condition(value):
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
            if value is not None and target in ("owner_name", "owner_address"):
                value = _plain(value, bool(old_card))
            # the card's own number stands apart at the top right, its value there too: no edge of the values' column
            if value is not None and value_column is None and len(row) > 1 and target != "certificate_serial":
                value_column = _left(row[1])
            if target == "registration_conditions":
                if _condition(value):
                    conditions.append(value)
                continue
            if value is None:
                continue
            if target == "certificate_serial" and old_card and _says_withdrawn(text):
                continue  # the number of an entry that withdraws a claim, its heading above it not read
            if isinstance(target, tuple):  # two values on the line, set apart by a stroke
                _put(fields, sure, target, _two(target, value), row)
            elif target in ("chassis_number", "engine_number") and _numbers(value):
                # "No. Chasis No. Enjin : A / B", the label's stroke or one of its words not read: the chassis first
                _put(fields, sure, ("chassis_number", "engine_number"), _numbers(value), row)
            elif target in ("make", "model") and fields["make" if target == "model" else "model"] is None and _make_model(value):
                _put(fields, sure, ("make", "model"), _make_model(value), row)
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
    for name in FIELDS:  # a weight's label at the right read into a value on its row: "PETROL .B.T.9"
        if fields[name] and name not in ("owner_name", "owner_address", "weights", "registration_conditions"):
            fields[name] = _WEIGHTS_TAIL.sub("", fields[name]).strip() or None
    for name in ("engine_capacity_cc", "year_made"):  # "1597 S.P" is 1597
        m = re.match(r"\d{2,5}", fields[name] or "")
        fields[name] = m.group(0) if m else fields[name]
    seats = re.fullmatch(r"(\d{1,2})(?:\s*orang)?", (fields["seating_capacity"] or "").lower())
    fields["seating_capacity"] = seats.group(1) if seats else None  # a number of seats, or nothing: never the next row's words
    for name in ("registration_date", "print_date"):  # the certificate prints day/month/year
        m = re.fullmatch(r"(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{4})", fields[name] or "")
        if m:
            fields[name] = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    # a plate is letters and at most four digits, never a stop between letters: "NO.SIRI1234567" beside the plate's label
    # is the card's serial, its label misread and run into its seven digits. Out of that shape the plate is the first
    # piece that has it, or none
    plate = fields["plate_number"]
    if plate and re.search(r"\.|\d{5}", re.sub(r"[\s\-]", "", plate)):
        number = re.search(r"(?:^|\s)[A-Za-z]{1,3}\.?\s*[A-Za-z]{3,5}\s*(\d{7})$", plate)
        if number and fields["certificate_serial"] is None:
            fields["certificate_serial"], sure["certificate_serial"] = number.group(1), sure.get("plate_number", 1.0)
        first = re.match(r"([A-Z]{1,3}\s?\d{1,4}\s?[A-Z]?)\s", plate)
        fields["plate_number"] = first.group(1) if first else None
        if not first:
            sure.pop("plate_number", None)
    # a company's name with its registration number run onto its end ("... SDN BHD 123456-A"): the number is the owner's
    owner = re.fullmatch(r"(?P<name>.+?)\s*[(\[]?(?:(?:[A-Z]{2,3})?\d{1,7}\s?-\s?[A-Z]|(?:19|20)\d{10})[)\]]?", fields["owner_name"] or "")
    if owner and _COMPANY_NAME.search(owner.group("name")):
        fields["owner_name"] = owner.group("name")
    for name in ("plate_number", "chassis_number", "engine_number", "owner_id_number"):
        if fields[name]:
            fields[name] = re.sub(r"[\s\-]" if name == "plate_number" else r"\s", "", fields[name]).upper()
    # a value out of its own shape is given up, the rest of the page kept; several are a page read in the wrong order
    bad = _out_of_shape(fields)
    for name in bad:
        fields[name] = None
        sure.pop(name, None)
    fields["owner_id_type"] = owner_id_type(fields["owner_id_number"], fields["owner_name"], tag[0] if tag else None)
    if fields["owner_id_type"]:
        sure["owner_id_type"] = tag[1] if tag else sure.get("owner_id_number", 1.0)
    return fields, sure, cancelled, len(bad) > 1
