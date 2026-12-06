"""The vehicle's papers read by their labels (app/vehicle.py): what a checker found the reader still
answered wrongly, each case on a made-up page. A label's letters inside a value, the financier's
claim and its cancellation, the claim's number, the older card's right half, which rules a page is
read by, the insurer's words in a sentence, another paper that quotes the title, a value of three
capitals, and a screen in two columns. Every paper here is made up."""
import math
import random

from app import doctypes, engine, extract, headings, vehicle
from tests.test_extract import CERTIFICATE, _at, _schedule
from tests.test_layouts import _tall, evoc, old_card
from tests.test_naming import cells, page

NORTHWIND, EASTWIND = "NORTHWIND BANK BERHAD", "EASTWIND CREDIT BERHAD"
CLAIM_A = ("HAKMILIK DITUNTUT OLEH :NORTHWIND BANK BERHAD", "NO SIRI :123456789A1234")
CLAIM_B = ("HAKMILIK DITUNTUT OLEH :EASTWIND CREDIT BERHAD", "NO SIRI :223456789B5678")
WITHDRAWN = ("BATAL TUNTUTAN HAKMILIK", "NO SIRI :323456789C9012")  # a cancellation printed as a row of its own
STAMP = "BATAL MELALUI SISTEM FIS"
FIRST_ROW, STEP = 1667, 60  # the office's rows on the made-up card, a line 36 high


def card(lines, w=1920, h=2560, n=1):
    return {"page": n, "width": w, "height": h, "lines": lines, "text": "\n".join(ln["text"] for ln in lines)}


def read(lines, w=1920, h=2560):
    return extract.FORMS["vehicle_registration"]([card(lines, w, h)])


def fields(lines, w=1920, h=2560):
    return read(lines, w, h)["fields"]


def claim_of(lines):
    out = read(lines)
    return out["fields"]["ownership_claim"], out["extra"].get("ownership_claim_cancelled", "absent")


def run(lines, kind="auto", w=1920, h=2560):
    p = card(lines, w, h)
    return extract.run([p], [engine.layout_columns(p["lines"])], kind)


def describe(lines, w=1920, h=2560):
    p = card(lines, w, h)
    return extract.describe([p], [engine.layout_columns(p["lines"])], ["vehicle_registration"])


def certificate(**changed):
    """Today's certificate (tests/test_extract.py CERTIFICATE) with a label's line given another value."""
    table = list(CERTIFICATE)
    for label, value in changed.items():
        start = {"owner": "Nama Pemunya", "address": "Alamat"}[label]
        table = [f"{t.split(' : ')[0]} : {value}" if t.startswith(start) else t for t in table]
    return extract.FORMS["vehicle_registration"]([page(cells(table))])["fields"]


def replaced(lines, old, new):
    return [dict(ln, text=new) if ln["text"] == old else ln for ln in lines]


def without(lines, *texts):
    return [ln for ln in lines if ln["text"] not in texts]


def office_card(rows, stamps=()):
    """The older card with its office part filled row by row, each entry behind its row's number."""
    lines = old_card(claim=None)
    lines = [ln for ln in lines if not (headings.top(ln) >= FIRST_ROW - 1 and ln["text"].endswith("."))]
    for n, row in enumerate(rows):
        y = FIRST_ROW + STEP * n
        lines += [_tall(f"{n + 1}.", 73, y), _tall(row[0], 180, y)] + ([_tall(row[1], 903, y + 3)] if len(row) > 1 else [])
    return lines + list(stamps)


def turned(text, cx, cy, degrees, h=40):
    """A rubber stamp laid across the page at an angle, turned about its own middle."""
    w = 14 * len(text)
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    corners = ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))
    return {"text": text, "confidence": 0.95, "box": [[cx + x * c - y * s, cy + x * s + y * c] for x, y in corners]}


def on_row(row, degrees):
    return turned(STAMP, 590, FIRST_ROW + STEP * row + 18, degrees)


# --- 1. a label's letters or words inside a value ---------------------------------------------------
def test_a_name_that_holds_a_label_s_letters_inside_a_word_is_read_whole():
    for name in ("ARNOLD ANAK JUAN", "REYNOLD BIN MAJID", "SWARNA A/P RAMAN", "NORTHWIND PEMBUATAN SDN BHD"):
        f = certificate(owner=name)
        assert (f["owner_name"], f["colour"], f["make"], f["owner_id_number"]) == (name, None, "PERODUA", "800101145678"), name


def test_a_label_s_whole_word_in_the_middle_of_a_value_is_part_of_the_value():
    f = certificate(owner="SERI WARNA ENTERPRISE")
    assert (f["owner_name"], f["colour"]) == ("SERI WARNA ENTERPRISE", None)
    for address in ("12 JALAN WARNA 3 TAMAN PELANGI", "NO 1D JALAN MERANTI 3", "LOT 5 KAMPUNG BUATAN BARU"):
        f = certificate(address=address)
        assert (f["owner_address"], f["colour"], f["make"], f["owner_id_number"]) == (address, None, "PERODUA", "800101145678")


def test_a_label_s_letters_in_a_name_do_not_fill_the_older_card_s_owner_number():
    lines = replaced(without(old_card(), "850505015432"), "SITI BINTI OMAR", "ARNOLD ANAK JUAN")
    f = fields(lines)
    assert (f["owner_name"], f["owner_id_number"]) == ("ARNOLD ANAK JUAN", None)
    f = fields(replaced(old_card(), "SITI BINTI OMAR", "SERI WARNA ENTERPRISE"))
    assert (f["owner_name"], f["colour"]) == ("SERI WARNA ENTERPRISE", "PERAK")


def test_a_label_s_letters_in_a_value_on_its_own_line_beside_the_label():
    lines = [ln if ln["text"] != "AHMAD BIN ALI" else dict(ln, text="NORTHWIND PEMBUATAN SDN BHD") for ln in evoc()]
    f = fields(lines, 1600, 1000)
    assert (f["owner_name"], f["make"], f["model"]) == ("NORTHWIND PEMBUATAN SDN BHD", "PERODUA", "MYVI 1.5 AV")
    lines = [ln if ln["text"] != "NO 12 JALAN MERANTI 3" else dict(ln, text="NO 1D JALAN WARNA 3") for ln in evoc()]
    f = fields(lines, 1600, 1000)
    assert f["owner_address"].startswith("NO 1D JALAN WARNA 3, TAMAN MERANTI") and f["colour"] is None


def test_both_printings_are_still_read_label_by_label():
    f = extract.FORMS["vehicle_registration"]([page(cells(CERTIFICATE))])["fields"]
    assert (f["plate_number"], f["owner_id_number"], f["owner_name"], f["owner_address"]) == (
        "WXY1234", "800101145678", "AHMAD BIN ALI", "12 JALAN MERANTI 3")
    assert (f["chassis_number"], f["engine_number"], f["make"], f["model"]) == ("PM2B301S009912345", "1NR7654", "PERODUA", "MYVI 1.5")
    # two labels and two values on a line, each with its colon
    two = ["SIJIL PEMILIKAN KENDERAAN", "No. Pendaftaran : WXY1234 No. ID : 800101145678"] + CERTIFICATE[4:]
    f = extract.FORMS["vehicle_registration"]([page(cells(two))])["fields"]
    assert (f["plate_number"], f["owner_id_number"], f["owner_name"]) == ("WXY1234", "800101145678", "AHMAD BIN ALI")
    for one_line in (False, True):
        f = fields(evoc(one_line=one_line), 1600, 1000)
        assert (f["plate_number"], f["owner_id_number"], f["owner_name"], f["engine_number"]) == (
            "WXY1234", "800101145678", "AHMAD BIN ALI", "1NR7654321")


# --- 2. the claim's state, and whether the office's part was seen ----------------------------------
def test_a_row_that_withdraws_the_last_claim_cancels_it():
    assert claim_of(office_card([CLAIM_A])) == (NORTHWIND, False)
    assert claim_of(office_card([CLAIM_A, WITHDRAWN])) == (None, True)
    assert claim_of(office_card([CLAIM_A, WITHDRAWN, CLAIM_B])) == (EASTWIND, False)
    assert claim_of(office_card([WITHDRAWN, CLAIM_A])) == (NORTHWIND, False)
    assert claim_of(office_card([CLAIM_A, WITHDRAWN, CLAIM_B, WITHDRAWN])) == (None, True)


def test_a_leaning_stamp_counts_for_the_row_its_middle_lies_on_whatever_its_angle():
    for degrees in (0, 9, 12, -12, 20, -20, 30):
        assert claim_of(office_card([CLAIM_A, CLAIM_B], [on_row(0, degrees)])) == (EASTWIND, False), degrees
        assert claim_of(office_card([CLAIM_A, CLAIM_B], [on_row(1, degrees)])) == (None, True), degrees
        assert claim_of(office_card([CLAIM_A], [on_row(0, degrees)])) == (None, True), degrees
    # the same lines in another order give the same answer
    lines = office_card([CLAIM_A, CLAIM_B], [on_row(0, 12)])
    for seed in range(4):
        random.Random(seed).shuffle(lines)
        assert claim_of(lines) == (EASTWIND, False)


def test_a_claim_whose_words_were_misread_by_a_letter_is_still_a_claim():
    for words in ("HAKMlLIK DITUNTUT OLEH", "HAKMILIK DlTUNTUT OLEH", "HAKMILIK DITUNTUI OLEH", "HAKMILIK DI TUNTUT OLEH",
                  "1. HAKMlLIK DITUNTUT OLEH"):
        assert claim_of(old_card(claim=(f"{words} :{NORTHWIND}", "NO SIRI :123456789A1234"))) == (NORTHWIND, False), words


def test_a_stamp_read_with_a_letter_wrong_still_cancels_the_claim():
    for text in ("BATAI MELALUI SISTEM F1S", "8ATAL MELALUI SISTEM FIS", "DIBATAIKAN:123456789", "MELALUI SISTEM"):
        assert claim_of(old_card(stamp=_tall(text, 420, 1706, 56))) == (None, True), text
    for name in ("NORTHWIND BAMELALUI SISTEM", "NORTH8ATAL MELALUI S1STEM"):
        assert claim_of(old_card(claim=("HAKMILIK DITUNTUT OLEH :" + name, "NO SIRI :1"))) == (None, True), name
    # one of the stamp's words in a financier's name is no stamp; nor are the card's notes
    assert claim_of(old_card(claim=("HAKMILIK DITUNTUT OLEH :SISTEM KREDIT NORTHWIND BERHAD", "NO SIRI :1"))) == (
        "SISTEM KREDIT NORTHWIND BERHAD", False)
    lines = old_card(notes=("Pindaan hendaklah dibuat melalui sistem pejabat.",))
    assert claim_of(lines) == (NORTHWIND, False)


def test_the_answer_says_whether_the_office_s_part_was_read():
    out = read(old_card())
    assert out["extra"] == {"ownership_claim_part_read": True, "ownership_claim_cancelled": False}
    # the office's part read and empty: the card shows no claim
    assert read(old_card(claim=None))["extra"] == {"ownership_claim_part_read": True}
    # the photo ends above the office's part: no claim is seen, and that is not "no claim"
    cut = [ln for ln in old_card() if headings.top(ln) < 1500]
    out = read(cut)
    assert out["fields"]["ownership_claim"] is None and out["extra"] == {"ownership_claim_part_read": False}
    # the office's part on a second photo of the card
    full = old_card()
    low = [dict(ln, box=[[x, y - 1450] for x, y in ln["box"]]) for ln in full if headings.top(ln) >= 1500]
    out = extract.FORMS["vehicle_registration"]([card(cut), card(low, n=2)])
    assert out["fields"]["ownership_claim"] == NORTHWIND
    assert out["extra"] == {"ownership_claim_part_read": True, "ownership_claim_cancelled": False}
    # today's certificate has no office part and says nothing of one
    assert extract.FORMS["vehicle_registration"]([page(cells(CERTIFICATE))])["extra"] == {}


# --- 3. the claim's number is no serial of the card, nor part of the financier's name ---------------
def test_the_claim_s_number_is_not_the_card_s_serial_when_the_lines_that_end_the_card_are_misread():
    lines = without(old_card(), "No.Siri 7654321")
    lines = replaced(replaced(lines, "UNTUK KEGUNAAN PEJABAT", "UNTUK KEGUNAAN PEJA8AT"),
                     "Tandatangan Pemunya Berdaftar", "Tandatangan Pernunya Berdaftar")
    f = fields(lines)
    assert (f["certificate_serial"], f["ownership_claim"]) == (None, NORTHWIND)
    one = replaced(lines, CLAIM_A[0], CLAIM_A[0] + " NO SIRI :123456789A1234")
    assert fields(without(one, CLAIM_A[1]))["certificate_serial"] is None


def test_the_financier_s_name_ends_where_the_claim_s_number_starts_however_its_label_was_read():
    for after in ("NO 5IRI 123456789A1234", "NO S1RI 123456789A1234", "NO SIR1 123456789A1234", "NO 5IRI :123456789A1234",
                  "123456789A1234"):
        assert claim_of(old_card(claim=(f"HAKMILIK DITUNTUT OLEH :{NORTHWIND} {after}",))) == (NORTHWIND, False), after
    # a company's number in brackets is of the name
    with_number = f"{NORTHWIND} (123456-X)"
    assert claim_of(old_card(claim=("HAKMILIK DITUNTUT OLEH :" + with_number, "NO SIRI :1"))) == (with_number, False)


# --- 4. a number beside a weight's label at the right -----------------------------------------------
def test_a_number_beside_a_weight_s_label_is_no_value_of_the_left_column():
    f = fields(old_card() + [_tall("1040", 1450, 610)])
    assert (f["engine_number"], f["owner_address"]) == ("4G15P123456", "NO. 4 LORONG KENANGA, 81200 JOHOR BAHRU JOHOR")
    f = fields(old_card() + [_tall("B.G.1", 1219, 808), _tall("1040 KG", 1450, 808)])
    assert (f["fuel_type"], f["colour"]) == ("PETROL", "PERAK")


# --- 5. the older card's owner's number, by its place -----------------------------------------------
def test_the_older_card_s_owner_number_is_chosen_by_its_place_not_by_the_order_of_the_lines():
    lines = without(old_card(), "No.Siri 7654321") + [_tall("No.Siri", 1385, 257), _tall("7654321", 1500, 257)]
    lines.sort(key=headings.top)
    for seed in range(6):
        f = fields(lines)
        assert (f["owner_id_number"], f["certificate_serial"], f["owner_name"]) == ("850505015432", "7654321", "SITI BINTI OMAR")
        assert f["owner_address"] == "NO. 4 LORONG KENANGA, 81200 JOHOR BAHRU JOHOR"
        random.Random(seed).shuffle(lines)
    f = fields(sorted(old_card() + [_tall("1040KG", 1450, 300)], key=headings.top))
    assert f["owner_id_number"] == "850505015432"


def test_the_claim_s_number_is_not_the_owner_s_when_the_owner_s_was_not_read():
    lines = without(old_card(claim=(CLAIM_A[0], "NO SIRI :")), "850505015432") + [_tall("123456789A1234", 1010, 1730)]
    f = fields(lines)
    assert (f["owner_id_number"], f["certificate_serial"], f["ownership_claim"]) == (None, "7654321", NORTHWIND)


# --- 6. which rules a page is read by --------------------------------------------------------------
def test_an_older_card_whose_heading_is_not_read_is_read_by_its_own_rules_though_a_note_names_today_s_paper():
    lines = old_card(title="PERAKUAN PENDAFTARAN", notes=("Pertukaran pemilikan kenderaan hendaklah dilaporkan dalam tempoh tujuh hari.",))
    out = run(lines, "vehicle_registration")
    assert out["read_by"] == "labels"
    assert (out["fields"]["ownership_claim"], out["fields"].get("ownership_claim_cancelled")) == (NORTHWIND, False)
    assert out["fields"]["owner_name"] == "SITI BINTI OMAR"


# --- 7. the insurer's words in a sentence ----------------------------------------------------------
def test_the_insurer_s_words_in_a_sentence_or_a_value_do_not_make_the_card_a_schedule():
    lines = old_card(notes=("Kenderaan ini hendaklah dilindungi oleh polisi insurans yang sah.",))
    assert vehicle.is_certificate(lines)
    d = describe(lines)
    assert (d["type"], d["named_by"], d["matches_expected"]) == ("vehicle_registration", "form", True)
    assert run(lines)["read_by"] == "labels"
    table = CERTIFICATE[:-1] + ["Syarat Pendaftaran 1 : TERTAKLUK KEPADA POLISI INSURANS YANG SAH"]
    p = page(cells(table))
    assert vehicle.is_certificate(p["lines"])
    d = extract.describe([p], [engine.layout_columns(p["lines"])], ["vehicle_registration"])
    assert (d["type"], d["matches_expected"]) == ("vehicle_registration", True)


def test_a_schedule_that_prints_the_card_s_name_stays_a_schedule():
    sched = _schedule()[0]
    lines = [_at("PERAKUAN PENDAFTARAN KENDERAAN", 200, 70)] + sched["lines"]
    assert not vehicle.is_certificate(lines)
    p = dict(sched, lines=lines)
    assert extract.identify([p], [engine.layout_columns(lines)]) == "motor_insurance"


# --- 8. another paper that quotes the title --------------------------------------------------------
def test_a_paper_that_quotes_the_title_under_its_own_heading_is_not_the_certificate():
    job = cells(["NORTHWIND AUTO WORKSHOP", "JOB SHEET 0042", "Vehicle Ownership Certificate",
                 ("Nama Pemunya Berdaftar", ": AHMAD BIN ALI"), ("No. Pendaftaran", ": WXY 1234"), ("No. Casis", ": PM2B301S009912345"),
                 ("No. Enjin", ": 1NR7654"), ("Kerja", ": TUKAR MINYAK"), ("Jumlah", ": RM 180.00")])
    under = cells(["SIJIL PEMILIKAN KENDERAAN", "SURAT PELEPASAN HAK MILIK", ("Nama Pemunya Berdaftar", ": AHMAD BIN ALI"),
                   ("No. Pendaftaran", ": WXY 1234"), ("No. Casis", ": PM2B301S009912345"), ("No. Enjin", ": 1NR7654")])
    for lines in (job, under):
        assert not vehicle.is_certificate(lines)
        p = page(lines)
        d = extract.describe([p], [engine.layout_columns(lines)], ["vehicle_registration"])
        assert (d["type"], d["matches_expected"]) == (None, None)
        assert extract.FORMS["vehicle_registration"]([p]) is None
    # three labels are still enough for the certificate itself (a photo with glare shows few)
    few = cells(["SIJIL PEMILIKAN KENDERAAN", "JABATAN PENGANGKUTAN JALAN", ("No. Pendaftaran", ": WXY1234"),
                 ("Nama Pemunya Berdaftar", ": AHMAD BIN ALI"), ("No. Enjin", ": 1NR7654")])
    assert vehicle.is_certificate(few)


# --- 9. a value of three capitals ------------------------------------------------------------------
def test_a_value_of_three_capitals_is_kept_and_the_owner_s_kind_is_not():
    for make in ("BMW", "KIA"):
        f = fields(replaced(old_card(), "PROTON", make))
        assert (f["make"], f["owner_name"]) == (make, "SITI BINTI OMAR")
    assert fields(replaced(old_card(), "MOTOKAR", "MPV"))["body_type"] == "MPV"


# --- 10. a screen in two columns ------------------------------------------------------------------
def screen(lower=0):
    """Labels over their values in two columns, as a screen might show the certificate; `lower` sets the
    right column that much lower, as a photo of a screen does."""
    rows = [("No. Pendaftaran", "No. ID"), ("WXY1234", "800101145678"), ("Nama Pemunya Berdaftar", ""), ("AHMAD BIN ALI", ""),
            ("No. Chasis", "No. Enjin"), ("PM2B301S009912345", "1NR7654"), ("Buatan", "Nama Model"), ("PERODUA", "MYVI 1.5"),
            ("Keupayaan Enjin", "Bahan Bakar"), ("1496", "PETROL"), ("Jenis Badan", "Tahun Dibuat"), ("MOTOKAR", "2021"),
            ("Tarikh Pendaftaran", ""), ("05/03/2021", "")]
    return [_at("Vehicle Ownership Certificate", 400, 60, 40)] + [
        _at(c, x, 200 + 50 * n + dy) for n, row in enumerate(rows) for x, c, dy in zip((60, 700), row, (0, lower)) if c]


def test_a_screen_in_two_columns_is_given_up_not_answered_with_glued_or_swapped_values():
    for lower in (0, 14):
        p = card(screen(lower), 1400, 1200)
        assert extract.FORMS["vehicle_registration"]([p]) is None, lower
        assert extract.FORMS["vehicle_registration"](extract._upside_down([p])) is None, lower


def test_a_page_with_one_odd_value_elsewhere_is_still_read():
    table = [t.replace("MYVI 1.5", "MYVI 1.5 AV 2024 EDISI KHAS 0123456789") for t in CERTIFICATE]
    f = extract.FORMS["vehicle_registration"]([page(cells(table))])["fields"]
    assert (f["plate_number"], f["model"]) == ("WXY1234", "MYVI 1.5 AV 2024 EDISI KHAS 0123456789")
    # the plate need not be read
    f = fields([ln for ln in evoc() if ln["text"] != "WXY1234"], 1600, 1000)
    assert (f["plate_number"], f["owner_name"], f["chassis_number"]) == (None, "AHMAD BIN ALI", "PM2B301S009912345")


# --- second round: what the first fixes made wrong ----------------------------------------------
def test_an_entry_or_a_note_that_says_melalui_sistem_without_batal_or_fis_cancels_no_claim():
    for entry in ("PINDAAN WARNA MELALUI SISTEM", "TUKAR ENJIN MELALUI SISTEM"):  # an amendment in the office's next row
        assert claim_of(old_card() + [_tall(entry, 180, 1787)]) == (NORTHWIND, False), entry
    for note in ("PINDAAN MELALUI SISTEM JPJ", "BAYARAN MELALUI SISTEM FPX", "SEMAKAN MELALUI SISTEM MYJPJ"):
        assert claim_of(old_card(notes=("NOTA PENTING", note))) == (NORTHWIND, False), note
        assert claim_of(old_card(claim=None, notes=("NOTA PENTING", note))) == (None, "absent"), note
    # the stamp's own words still cancel, below the claim or with no claim line read, a letter misread or not
    for entry in ("BATAL MELALUI SISTEM FIS", "BATAI MELALUI SISTEM F1S", "MELALUI SISTEM FIS"):
        assert claim_of(old_card() + [_tall(entry, 180, 1787)]) == (None, True), entry
        assert claim_of(old_card(claim=None) + [_tall(entry, 180, 1727)]) == (None, True), entry
    # laid across the claim's own row, "MELALUI SISTEM" alone is still the stamp
    assert claim_of(old_card(stamp=_tall("MELALUI SISTEM", 420, 1706, 56))) == (None, True)


def test_a_company_s_number_with_its_old_number_in_brackets_is_still_read_by_labels():
    for number in ("201901000005 (1312525-A)", "201901000005(1312525-A)"):
        table = [f"No. ID : {number}" if t.startswith("No. ID") else t for t in CERTIFICATE]
        out = extract.FORMS["vehicle_registration"]([page(cells(table))])
        assert out is not None, number
        f = out["fields"]
        assert (f["plate_number"], f["owner_id_number"], f["owner_name"], f["chassis_number"]) == (
            "WXY1234", "201901000005(1312525-A)", "AHMAD BIN ALI", "PM2B301S009912345"), number
    lines = replaced(evoc(), "800101145678", "201901000005 (1312525-A)")
    f = fields(lines, 1600, 1000)
    assert (f["plate_number"], f["owner_id_number"]) == ("WXY1234", "201901000005(1312525-A)")
    # a number glued to its neighbour's is still out of shape: that value is given up, the rest of the page is read
    lines = replaced(evoc(), "800101145678", "800101145678 201901000005 (1312525-A)")
    f = fields(lines, 1600, 1000)
    assert (f["owner_id_number"], f["owner_id_type"], f["plate_number"], f["chassis_number"]) == (
        None, None, "WXY1234", "PM2B301S009912345")


# --- third round: what the second round's fixes made wrong ----------------------------------------
def test_pembatalan_in_an_entry_or_a_note_is_no_cancellation_stamp():
    for text in ("PEMBATALAN MELALUI SISTEM JPJ", "PEMBATALAN PENDAFTARAN MELALUI SISTEM", "PERMOHONAN PEMBATALAN MELALUI SISTEM"):
        assert claim_of(old_card(notes=("NOTA PENTING", text))) == (NORTHWIND, False), text
        assert claim_of(old_card() + [_tall(text, 180, 1787)]) == (NORTHWIND, False), text
        assert claim_of(old_card(claim=None, notes=("NOTA PENTING", text))) == (None, "absent"), text
    # the stamp's own words across the claim, misread or run together, still cancel; and below it where they name the system
    for text in ("BATAI MELALUI SISTEM F1S", "DIBATAIKAN", "BATALMELALUISISTEMFIS", "DIBATALKAN", "BATAL"):
        assert claim_of(old_card(stamp=_tall(text, 420, 1706, 56))) == (None, True), text
    for text in ("BATAI MELALUI SISTEM F1S", "BATALMELALUISISTEMFIS"):
        assert claim_of(old_card() + [_tall(text, 180, 1787)]) == (None, True), text


def test_a_leaning_stamp_struck_a_little_below_or_above_the_only_claim_cancels_it():
    middle = FIRST_ROW + 18
    for offset in (30, 38, 45, 55, -38, -45):
        for degrees in (12, -12, 20):
            stamp = turned(STAMP, 590, middle + offset, degrees)
            assert claim_of(office_card([CLAIM_A], [stamp])) == (None, True), (offset, degrees)
    # laid level below the claim too
    for offset in (38, 45, 55):
        assert claim_of(office_card([CLAIM_A], [turned(STAMP, 590, middle + offset, 0)])) == (None, True), offset
    # with two claims, a stamp on the earlier one still leaves the later standing
    assert claim_of(office_card([CLAIM_A, CLAIM_B], [turned(STAMP, 590, middle - 38 + STEP, 12)])) == (EASTWIND, False)


def test_a_financier_s_name_that_holds_a_four_digit_number_is_read_whole():
    for name in ("KOPERASI 1958 BERHAD", "TOYOTA CAPITAL 2024 SDN BHD", "NORTHWIND 1999 CREDIT SDN BHD", "SAHABAT 2000 KREDIT BERHAD"):
        assert claim_of(old_card(claim=(f"HAKMILIK DITUNTUT OLEH :{name}", "NO SIRI :123456789A1234"))) == (name, False), name
    # the claim's number after the name is still cut off
    assert claim_of(old_card(claim=(f"HAKMILIK DITUNTUT OLEH :{NORTHWIND} 123456789A1234",))) == (NORTHWIND, False)


def test_a_second_label_on_a_line_whose_colon_was_lost_still_starts_its_own_value():
    table = [t for t in CERTIFICATE if not t.startswith("Status Asal")]
    table = [("Bahan Bakar : PETROL Status Asal PEMASANGAN TEMPATAN" if t.startswith("Bahan Bakar") else t) for t in table]
    f = extract.FORMS["vehicle_registration"]([page(cells(table))])["fields"]
    assert (f["fuel_type"], f["origin_status"]) == ("PETROL", "PEMASANGAN TEMPATAN")
    table = [t for t in CERTIFICATE if not t.startswith("Tarikh Pendaftaran")]
    table = [("Kelas Kegunaan : PERSENDIRIAN Tarikh Pendaftaran 05/03/2021" if t.startswith("Kelas") else t) for t in table]
    f = extract.FORMS["vehicle_registration"]([page(cells(table))])["fields"]
    assert (f["usage_class"], f["registration_date"]) == ("PERSENDIRIAN", "2021-03-05")
    # a label's words in capitals inside a value stay part of it
    f = certificate(owner="NORTHWIND BAHAN BAKAR SDN BHD")
    assert (f["owner_name"], f["fuel_type"]) == ("NORTHWIND BAHAN BAKAR SDN BHD", "PETROL")


def test_a_company_s_numbers_printed_old_number_first_or_with_a_stroke_are_read_by_labels():
    for number, expected in (("1312525-A (201901000005)", "1312525-A(201901000005)"),
                             ("201901000005 / 1312525-A", "201901000005/1312525-A")):
        table = [f"No. ID : {number}" if t.startswith("No. ID") else t for t in CERTIFICATE]
        out = extract.FORMS["vehicle_registration"]([page(cells(table))])
        assert out is not None, number
        f = out["fields"]
        assert (f["plate_number"], f["owner_id_number"], f["chassis_number"]) == ("WXY1234", expected, "PM2B301S009912345")
        assert f["owner_id_type"] == "company"
        f = fields(replaced(evoc(), "800101145678", number), 1600, 1000)
        assert (f["plate_number"], f["owner_id_number"]) == ("WXY1234", expected)


# --- the owner's kind: a person or a company -------------------------------------------------------
def test_the_owner_id_type_follows_the_older_card_s_tag():
    assert fields(old_card())["owner_id_type"] == "person"  # [MAL]
    company = replaced(replaced(replaced(old_card(), "[MAL]", "[SKT]"), "SITI BINTI OMAR", "NORTHWIND LOGISTICS SDN BHD"),
                       "850505015432", "201901000005")
    f = fields(company)
    assert (f["owner_id_number"], f["owner_id_type"]) == ("201901000005", "company")
    # the tag says so whatever the number looks like
    assert fields(replaced(old_card(), "[MAL]", "[SKT]"))["owner_id_type"] == "company"
    # with no tag read, the number's shape does
    assert fields(without(old_card(), "[MAL]"))["owner_id_type"] == "person"


def test_the_owner_id_type_follows_the_number_s_shape_on_today_s_certificate():
    def kind(number, name="AHMAD BIN ALI"):
        table = [f"No. ID : {number}" if t.startswith("No. ID") else t for t in CERTIFICATE]
        table = [f"Nama Pemunya Berdaftar : {name}" if t.startswith("Nama Pemunya") else t for t in table]
        return extract.FORMS["vehicle_registration"]([page(cells(table))])["fields"]["owner_id_type"]

    assert kind("800101145678") == "person"
    assert kind("800101-14-5678") == "person"
    assert kind("AS0012345-H", "NORTHWIND TRADING") == "company"
    assert kind("123456-X", "NORTHWIND LOGISTICS SDN BHD") == "company"
    assert kind("201901000005", "NORTHWIND LOGISTICS SDN BHD") == "company"
    # twelve digits beside a company's name that are no SSM number, or SSM's shape beside a person's: not known
    assert kind("201901000005") is None
    assert kind("A1234567") is None
    assert kind("800101145678", "NORTHWIND LOGISTICS SDN BHD") is None
    assert vehicle.owner_id_type(None, "AHMAD BIN ALI") is None


def test_owner_id_type_is_in_the_catalogue():
    assert "owner_id_type" in doctypes.DOCS["vehicle_registration"]["fields"]
    assert "owner_id_type" in vehicle.FIELDS


# --- fourth round: the shapes of real certificates the reader lost (made-up values) -------------
def two_on_a_line(label, value, model=("Buatan / Nama Model", ": PERODUA / MYVI 1.5 AV"), under=False):
    """Today's certificate with the chassis and the engine number on one line under one label, as it is printed."""
    table = [t for t in CERTIFICATE if not t.startswith(("No. Chasis", "Buatan"))]
    at = table.index("Keupayaan Enjin : 1496")
    rows = ([label, ("", value)] if under else [(label, value)]) + [model]
    return extract.FORMS["vehicle_registration"]([page(cells(table[:at] + rows + table[at:]))])


def test_a_chassis_and_an_engine_number_on_one_line_are_split_whatever_became_of_the_label():
    for label, value in (("No. Chasis / No. Enjin", ": PM2BB3012SG123456 / K32A12345678"),
                         ("No. Chasis No. Enjin", ": PM2BB3012SG123456 / K32A12345678"),  # the label's stroke not read
                         ("No. Cbasls/Nn Fnjin", "PM2BB3012SG123456 / K32A123"),  # both its words misread, no colon
                         ("No. Chasis / No. Enjía", ":PM2BB3012SG123456 / K3VE123456")):  # its second word misread
        for under in (False, True):
            out = two_on_a_line(label, value, under=under)
            assert out is not None, (label, under)
            f = out["fields"]
            assert (f["chassis_number"], f["plate_number"], f["owner_name"]) == ("PM2BB3012SG123456", "WXY1234", "AHMAD BIN ALI")
            assert f["engine_number"] == value.split("/ ")[1], (label, under)
            assert (f["make"], f["model"], f["fuel_type"]) == ("PERODUA", "MYVI 1.5 AV", "PETROL"), (label, under)


def test_a_make_and_a_model_on_one_line_are_split_under_or_beside_their_label():
    for model in (("Buatan / Nama Model", ""), ("", ": PERODUA / MYVI 1.5 AV")), (("Buatan Nama Model", ": PERODUA / MYVI 1.5 AV"),), \
            (("Buatan / Nama Mode1", ": PERODUA / MYVI 1.5 AV"),):
        table = [t for t in CERTIFICATE if not t.startswith("Buatan")]
        at = table.index("Keupayaan Enjin : 1496")
        f = extract.FORMS["vehicle_registration"]([page(cells(table[:at] + list(model) + table[at:]))])["fields"]
        assert (f["make"], f["model"], f["chassis_number"]) == ("PERODUA", "MYVI 1.5 AV", "PM2B301S009912345"), model
    # the two numbers under their label on the next line, with make and model there too
    f = two_on_a_line("No. Chasis / No. Enjin", ": PM2BB3012SG123456 / K32A12345678", ("Buatan / Nama Model", ""))["fields"]
    assert (f["chassis_number"], f["engine_number"]) == ("PM2BB3012SG123456", "K32A12345678")


def test_a_weight_s_label_read_into_the_fuel_on_the_older_card_is_cut_off():
    for lines in (replaced(old_card(), "PETROL", "PETROL .B.T.9"), without(old_card(), "B.T.M.") + [_tall(".B.T.9", 1220, 808)],
                  replaced(old_card(), "PETROL", "PETROL Berat Kerb")):
        f = fields(lines)
        assert (f["fuel_type"], f["plate_number"], f["make"], f["engine_number"]) == ("PETROL", "BKV8821", "PROTON", "4G15P123456")


def test_one_value_out_of_its_shape_is_given_up_and_the_rest_of_the_page_is_read():
    # the chassis's value line not read, the next row glued in its place
    f = fields(replaced(old_card(), "PL1C22SNL8B123456", "PROTONSAGAXL1MOTOKAR1.3AUTO/M"))
    assert (f["chassis_number"], f["plate_number"], f["engine_number"], f["make"], f["owner_name"]) == (
        None, "BKV8821", "4G15P123456", "PROTON", "SITI BINTI OMAR")
    # a fuel that holds a biodiesel's grade is a fuel
    f = extract.FORMS["vehicle_registration"]([page(cells([t.replace("PETROL", "BIODIESEL B10") for t in CERTIFICATE]))])["fields"]
    assert (f["fuel_type"], f["plate_number"]) == ("BIODIESEL B10", "WXY1234")


def test_a_label_s_word_inside_a_value_in_small_letters_stays_in_the_value():
    f = certificate(address="12 Jalan Warna 3, Taman Model")
    assert (f["owner_address"], f["colour"]) == ("12 Jalan Warna 3, Taman Model", None)
    # a label in small letters after a value in capitals still starts its own value where its colon was lost
    table = [t for t in CERTIFICATE if not t.startswith("Status Asal")]
    table = [("Keupayaan Enjin : 1496 Status Asal IMPORT (CBU)" if t.startswith("Keupayaan") else t) for t in table]
    f = extract.FORMS["vehicle_registration"]([page(cells(table))])["fields"]
    assert (f["engine_capacity_cc"], f["origin_status"]) == ("1496", "IMPORT (CBU)")


def test_a_number_with_a_trailing_letter_beside_a_person_s_name_is_not_a_company_s():
    assert vehicle.owner_id_type("T1234567A", "AHMAD BIN ALI") is None
    assert vehicle.owner_id_type("12345678A", "AHMAD BIN ALI") is None
    assert vehicle.owner_id_type("123456-X", "AHMAD BIN ALI") == "company"  # its stroke says so
    assert vehicle.owner_id_type("123456X", "NORTHWIND LOGISTICS SDN BHD") == "company"
    assert vehicle.owner_id_type("800101-14-5678", "AHMAD BIN ALI") == "person"


def test_a_bare_number_after_the_financier_s_name_is_the_claim_s_number():
    assert claim_of(old_card(claim=(f"HAKMILIK DITUNTUT OLEH :{NORTHWIND} 1234567",))) == (NORTHWIND, False)
    assert claim_of(old_card(claim=("HAKMILIK DITUNTUT OLEH :BANK RAKYAT 1954",))) == ("BANK RAKYAT 1954", False)


# --- fifth round: what the merged reader still gets wrong on real certificates (made-up values) -------
def test_the_serial_s_line_beside_the_plate_s_label_is_no_plate():
    # the plate's value not read; the card's serial, its label misread and run into its seven digits, on the plate's row
    for serial in ("NO.SIRI1234567", "Na.Sirl 1234567"):
        lines = without(old_card(), "No.Siri 7654321", "NO. PENDAFTARAN:BKV8821") \
            + [_tall("NO. PENDAFTARAN", 158, 297), _tall(serial, 1385, 300)]
        f = fields(lines)
        assert (f["plate_number"], f["certificate_serial"], f["owner_name"]) == (None, "1234567", "SITI BINTI OMAR"), serial
    # beside a plate that was read, the plate is kept and the serial taken
    table = [("No. Pendaftaran", ": WXY1234", "NO.SIRI1234567") if t.startswith("No. Pendaftaran") else t for t in CERTIFICATE]
    f = extract.FORMS["vehicle_registration"]([page(cells(table))])["fields"]
    assert (f["plate_number"], f["certificate_serial"]) == ("WXY1234", "1234567")


def test_a_plate_glued_to_another_value_is_held_to_a_plate_s_shape():
    for value, plate in ((": WXY12345ABCD6789", None), (": WXY1234 5ABCD6789", "WXY1234")):
        table = [("No. Pendaftaran", value) if t.startswith("No. Pendaftaran") else t for t in CERTIFICATE]
        f = extract.FORMS["vehicle_registration"]([page(cells(table))])["fields"]
        assert (f["plate_number"], f["owner_name"], f["chassis_number"]) == (plate, "AHMAD BIN ALI", "PM2B301S009912345"), value
    # a plate of the special series keeps its shape
    table = [("No. Pendaftaran", ": PUTRAJAYA 1234") if t.startswith("No. Pendaftaran") else t for t in CERTIFICATE]
    assert extract.FORMS["vehicle_registration"]([page(cells(table))])["fields"]["plate_number"] == "PUTRAJAYA1234"


def test_a_company_s_number_after_its_name_is_cut_off_not_the_name_dropped():
    f = certificate(owner="NORTHWIND LOGISTICS SDN BHD 123456-A")
    assert (f["owner_name"], f["plate_number"]) == ("NORTHWIND LOGISTICS SDN BHD", "WXY1234")
    assert certificate(owner="AHMAD BIN ALI")["owner_name"] == "AHMAD BIN ALI"


def test_a_make_and_model_beside_their_label_whose_first_word_was_misread_are_split():
    for value, make, model in (("PERODUA / MYVI 1.5 AV", "PERODUA", "MYVI 1.5 AV"), ("BMW X 5 / SERIES)", "BMW X 5", "SERIES)")):
        f = two_on_a_line("No. Chasis / No. Enjin", ": PM2BB3012SG123456 / K32A12345678", ("Buatn / Nama Model", value))["fields"]
        assert (f["make"], f["model"], f["chassis_number"]) == (make, model, "PM2BB3012SG123456"), value


def test_a_chassis_and_engine_number_behind_a_label_whose_stroke_was_read_as_a_digit_are_split():
    # "No. Chasis/No. Enjin" read as "No. Chasis 1No. Enjin", the two numbers beside it with no space at their stroke
    f = two_on_a_line("No. Chasis 1No. Enjin", "PM2BB3012SG123456/K32A12A")["fields"]
    assert (f["chassis_number"], f["engine_number"], f["make"], f["model"]) == ("PM2BB3012SG123456", "K32A12A", "PERODUA", "MYVI 1.5 AV")


# --- the MyJPJ app's screenshots of the certificate: upright in the app's page, and turned ("fullscreen view") ---------
ADDRESS = "NO 12 JALAN MERANTI 3, TAMAN MERANTI, 43000 KAJANG, SELANGOR, MALAYSIA"


def test_the_app_s_buttons_under_the_certificate_and_the_phone_s_battery_are_no_registration_conditions():
    # upright: the app's buttons under the picture, below the last condition's label
    f = fields(evoc() + [_at("BACK", 300, 900), _at("FULLSCREEN VIEW", 300, 940)], 1600, 1000)
    assert (f["registration_conditions"], f["owner_address"]) == (None, ADDRESS)
    f = fields(evoc() + [_at("BACK FULLSCREEN VIEW", 300, 900), _at("Vehicle Information", 300, 940)], 1600, 1000)
    assert f["registration_conditions"] is None
    # turned: the status bar along the side, its battery level level with a condition's label
    f = fields(evoc() + [_at("59", 1500, 800)], 1600, 1000)
    assert (f["registration_conditions"], f["owner_address"]) == (None, ADDRESS)
    # a condition in words is still read
    f = fields(evoc() + [_at("TERTAKLUK KEPADA SYARAT KHAS", 620, 760), _at("59", 1500, 800)], 1600, 1000)
    assert f["registration_conditions"] == "TERTAKLUK KEPADA SYARAT KHAS"
    # a sign and digits, or a stamp's date and time, beside a condition's label are no condition either
    for mark in ("+12", "12/03/2024 10:15", "1234"):
        assert fields(evoc() + [_at(mark, 620, 760)], 1600, 1000)["registration_conditions"] is None, mark


def test_the_english_sub_heading_on_the_row_of_an_address_line_does_not_take_the_line_with_it():
    f = fields(evoc() + [_at("(VEHICLE OWNERSHIP CERTIFICATE)", 900, 280)], 1600, 1000)
    assert (f["owner_address"], f["plate_number"], f["owner_name"]) == (ADDRESS, "WXY1234", "AHMAD BIN ALI")


def test_the_app_s_watermark_word_in_small_letters_is_dropped_from_a_line_of_capitals():
    lines = replaced(replaced(evoc(), "SELANGOR", "SELANGOR Di"), "AHMAD BIN ALI", "AHMAD BIN ALI MyJPJ")
    f = fields(lines, 1600, 1000)
    assert (f["owner_address"], f["owner_name"]) == (ADDRESS, "AHMAD BIN ALI")
    # the watermark cut short by the photo's edge: "My" of "MyJPJ"
    assert fields(replaced(evoc(), "SELANGOR", "SELANGOR My"), 1600, 1000)["owner_address"] == ADDRESS


def test_an_accent_ocr_put_on_a_plain_capital_of_the_name_or_address_is_folded_away():
    lines = replaced(replaced(evoc(), "TAMAN MERANTI", "TAMAN MÉRANTI"), "AHMAD BIN ALI", "AHMAD BIN ÀLI")
    f = fields(lines, 1600, 1000)
    assert (f["owner_address"], f["owner_name"]) == (ADDRESS, "AHMAD BIN ALI")


def test_a_word_in_small_letters_that_is_no_word_of_the_app_s_watermark_is_kept():
    # the older card: a capital OCR read small, and a word printed in small letters
    assert fields(replaced(old_card(), "SITI BINTI OMAR", "SITl BINTI OMAR"))["owner_name"] == "SITl BINTI OMAR"
    f = fields(replaced(replaced(old_card(), "81200 JOHOR BAHRU JOHOR", "81200 JOHOR BAhRU JOHOR"),
                        "NO. 4 LORONG KENANGA", "No. 4 LORONG KENANGA"))
    assert f["owner_address"] == "No. 4 LORONG KENANGA, 81200 JOHOR BAhRU JOHOR"
    # the paper certificate: names and addresses with words in small letters
    assert certificate(owner="MUHAMMAD bin ABDULLAH")["owner_name"] == "MUHAMMAD bin ABDULLAH"
    assert certificate(owner="RAJU a/l MUTHU")["owner_name"] == "RAJU a/l MUTHU"
    assert certificate(address="LOT 5 Kg BARU SUNGAI BULOH")["owner_address"] == "LOT 5 Kg BARU SUNGAI BULOH"
    assert certificate(address="No 12 Jalan Meranti 3, 43000 KAJANG")["owner_address"] == "No 12 Jalan Meranti 3, 43000 KAJANG"
    # the app's certificate: a company's name
    assert fields(replaced(evoc(), "AHMAD BIN ALI", "NORTHWIND Sdn Bhd"), 1600, 1000)["owner_name"] == "NORTHWIND Sdn Bhd"


def test_a_heading_on_a_footer_row_below_the_conditions_gives_no_condition():
    y = [ln for ln in evoc() if ln["text"] == "Syarat Pendaftaran 3"][0]["box"][0][1] + 40
    for other, heading in (("12/03/2024", "JABATAN PENGANGKUTAN JALAN MALAYSIA"), ("KETUA PENGARAH", "SIJIL PEMILIKAN KENDERAAN")):
        f = fields(evoc() + [_at(other, 620, y), _at(heading, 1000, y)], 1600, 1000)
        assert (f["registration_conditions"], f["owner_address"]) == (None, ADDRESS)
