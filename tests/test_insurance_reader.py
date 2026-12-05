"""The motor insurance reader on the pages its checkers made: a financier that is the insurer or a
sentence, a label's item number, an engine's size in another unit, the year's label taken for the
make's, a plate or a name after a label in two languages, e-hailing that the page says is not
covered, and the value under a label chosen by its place. Every page here is made up."""
from app import extract, insurance
from tests.test_extract import _at, _schedule

VEHICLE = ("year_made", "engine_capacity_cc", "seating_capacity", "financier_name")

# a schedule's top and foot, so that the reader takes the page: an insurer, a policy number, the insured
# and a premium column that ends in a total. The foot stands far under any body: no label above reaches it.
HEAD = [_at("NORTHWIND GENERAL INSURANCE BERHAD", 60, 10), _at("MOTOR POLICY SCHEDULE / JADUAL POLISI MOTOR", 300, 50),
        _at("Policy No. / No. Polisi : JVE4495625", 60, 100), _at("The Insured / Pemegang Polisi : AHMAD BIN ALI", 60, 140)]
FOOT = [_at("Premium / Premium", 700, 1000), _at("589.49", 1250, 1000), _at("Service Tax / Cukai Perkhidmatan 6%", 700, 1040),
        _at("35.37", 1250, 1040), _at("Stamp Duty / Duti Setem", 700, 1080), _at("10.00", 1250, 1080),
        _at("Total Due / Jumlah Berbayar", 700, 1120), _at("634.86", 1250, 1120)] \
    + [_at("Clause %d of the schedule." % n, 60, 1160 + 30 * n) for n in range(4)]


def read(*body, head=HEAD, foot=FOOT):
    lines = head + [_at(*b) for b in body] + foot
    out = extract.FORMS["motor_insurance"]([{"page": 1, "width": 1400, "height": 1300, "lines": lines,
                                              "text": "\n".join(ln["text"] for ln in lines)}])
    assert out is not None
    return out


def fields(*body, **page):
    return read(*body, **page)["fields"]


def vehicle(*body):
    f = fields(*body)
    return {k: f[k] for k in VEHICLE if f.get(k) is not None}


# --- the financier ----------------------------------------------------------------------------------
def test_the_financier_is_never_the_insurer_an_agency_the_insured_or_a_sentence_near_an_empty_label():
    insurer = ("NORTHWIND GENERAL INSURANCE BERHAD", 60, 240)
    for page in ([("Hire Purchase Owner : -", 60, 200), insurer],
                 [("Hire Purchase Owner :", 60, 200), insurer],
                 [("Hire Purchase Owner : NIL", 60, 200), insurer],
                 [("Hire Purchase Owner : TIADA / NIL", 60, 200), ("NORTHWIND AGENCY SDN BHD", 60, 240)],
                 [("Hire Purchase Owner", 60, 200), ("N/A", 560, 200), ("NORTHWIND TRADING SDN BHD", 60, 240)],
                 [("Hire Purchase Owner", 60, 200), ("TIADA / NIL", 560, 200), ("NORTHWIND BANK BERHAD", 60, 240)],
                 [("15 - HIRE PURCHASE", 60, 200), insurer],
                 [("Hire Purchase Owner :", 60, 200), ("Name of Insured", 60, 240), ("NORTHWIND TRADING SDN BHD", 60, 275)],
                 [("Hire Purchase Owner :", 60, 200), ("PAYMENT BY CREDIT CARD", 60, 240)],
                 [("Hire Purchase Owner :", 60, 200), ("REGULATED BY BANK NEGARA MALAYSIA", 60, 240)],
                 [("Hire Purchase Owner / Pemunya Sewa Beli :", 60, 200), ("Issued by / Dikeluarkan oleh", 60, 240),
                  ("NORTHWIND GENERAL INSURANCE BERHAD", 60, 275)],
                 [("Hire Purchase Owner / Pemunya Sewa Beli", 60, 200), ("-", 60, 230), ("Name of Agent / Nama Ejen", 60, 260),
                  ("NORTHWIND MOTOR CREDIT SDN BHD", 60, 290)]):
        assert fields(*page).get("financier_name") is None, page
    # the insured company itself, under an empty label
    head = HEAD[:3] + [_at("The Insured / Pemegang Polisi : NORTHWIND TRADING SDN BHD", 60, 140)]
    assert fields(("Hire Purchase Owner :", 60, 200), ("NORTHWIND TRADING SDN BHD", 60, 240), head=head).get("financier_name") is None


def test_a_lender_printed_for_the_financier_is_still_read():
    bank = "NORTHWIND BANK BERHAD"
    assert vehicle(("Hire Purchase Owner", 60, 200), (bank, 560, 200)) == {"financier_name": bank}
    assert vehicle(("Hire Purchase Owner /", 60, 200), ("Pemunya Sewa Beli", 60, 228), (bank, 60, 262)) == {"financier_name": bank}
    assert vehicle(("Hire Purchase Owner / Pemilik Sewa Beli : " + bank, 60, 200)) == {"financier_name": bank}


def test_the_label_s_own_words_as_schedules_spell_them_are_never_the_financier():
    bank = "NORTHWIND BANK BERHAD"
    # the Malay word misspelt, the lender on the line under the label
    assert vehicle(("Hire Purchase Owner / Permilik Sewa Beli", 60, 200), (bank, 62, 235)) == {"financier_name": bank}
    # the leasing company's label, the lender beside it
    assert vehicle(("Sewa beli / Syarikat menyewa / Majikan", 60, 200), (bank, 560, 200)) == {"financier_name": bank}
    assert vehicle(("Hire Purchase/Leasing Company/Employer", 60, 200), (bank, 560, 200)) == {"financier_name": bank}
    # the label's words alone still name no financier
    assert vehicle(("Sewa beli / Syarikat menyewa / Majikan", 60, 200), ("NORTHWIND GENERAL INSURANCE BERHAD", 60, 240)) == {}


# --- a label's item number --------------------------------------------------------------------------
def test_the_next_label_s_item_number_is_no_seat_count_nor_engine_size():
    assert vehicle(("15 Cubic Capacity 16 Seating Capacity 17 Year of Make", 60, 200), ("1998 2019", 60, 235)) == {}
    assert vehicle(("3. Seating Capacity", 60, 200), ("4. Cubic Capacity", 500, 200), ("1496", 500, 235)) == {"engine_capacity_cc": "1496"}
    assert vehicle(("3. Seating Capacity 4. Cubic Capacity", 60, 200)) == {}
    assert vehicle(("15 Seating Capacity : 16 Cubic Capacity : 1998", 60, 200)) == {"engine_capacity_cc": "1998"}
    assert vehicle(("45 Cubic Capacity", 60, 200), ("46 Seating Capacity", 500, 200), ("5", 500, 235)) == {"seating_capacity": "5"}


def test_numbered_labels_with_their_values_are_read():
    assert vehicle(("15 Seating Capacity", 60, 200), ("16 Year of Make", 500, 200), ("5", 60, 235), ("2019", 500, 235)) == \
        {"seating_capacity": "5", "year_made": "2019"}
    assert vehicle(("1. Make Year : 2021 2. Seating Capacity : 5 3. Cubic Capacity : 1998", 60, 200)) == \
        {"year_made": "2021", "seating_capacity": "5", "engine_capacity_cc": "1998"}
    # labels that are not numbered keep a small number as their value
    assert vehicle(("Seating Capacity 5 Cubic Capacity 1496", 60, 200)) == {"seating_capacity": "5", "engine_capacity_cc": "1496"}


# --- an engine's size in another unit ---------------------------------------------------------------
def test_an_engine_size_in_watts_horse_power_or_under_a_label_of_several_units_is_no_cc():
    assert vehicle(("Cubic Capacity : 1500 WATT", 60, 200)) == {}
    assert vehicle(("Engine Capacity : 100 HORSE POWER", 60, 200)) == {}
    assert vehicle(("15 Cubic Capacity/ Tonnage", 60, 200), ("Keupayaan Enjin/", 60, 228), ("7500", 60, 262)) == {}
    assert vehicle(("Engine C.C/Horse Power/Tonnage/Watt : 150 KW", 60, 200)) == {}


def test_a_cc_said_as_one_is_read_under_any_label():
    assert vehicle(("Engine C.C/Horse Power/Tonnage/Watt : 1496 CC", 60, 200)) == {"engine_capacity_cc": "1496"}
    assert vehicle(("15 Cubic Capacity/ Tonnage", 60, 200), ("Keupayaan Enjin/", 60, 228), ("1496 CC", 60, 262)) == \
        {"engine_capacity_cc": "1496"}
    assert vehicle(("Cubic Capacity / Keupayaan Enjin (CC) : 1496", 60, 200)) == {"engine_capacity_cc": "1496"}
    assert vehicle(("Cubic Capacity : 1496 CC", 60, 200)) == {"engine_capacity_cc": "1496"}
    # a label in two languages over two lines is no label of several units
    assert vehicle(("Cubic Capacity /", 60, 200), ("Keupayaan Enjin", 60, 228), ("1496", 60, 262)) == {"engine_capacity_cc": "1496"}


# --- the year's label is not the make's -------------------------------------------------------------
def test_the_year_s_label_does_not_give_a_make_and_make_year_gives_the_year():
    for page in ([("1. No. Pendaftaran Kenderaan / Vehicle Regn. No. 2. Tahun Dibuat / Make Year 3. Ruang Duduk / Seating Capacity", 60, 200),
                  ("WXY 2019 2021 5", 60, 235)],
                 [("YEAR OF MAKE", 60, 200), ("2019", 300, 200), ("SEATING CAPACITY", 500, 200), ("5", 760, 200)],
                 [("Year of Make : 2019", 60, 200), ("PRIVATE USE ONLY", 60, 235)],
                 [("Tahun Dibuat / Make Year", 60, 200), ("2021", 60, 235), ("SALOON", 60, 262)]):
        assert fields(*page).get("make_model") is None, page
    assert vehicle(("Tahun Dibuat / Make Year", 60, 200), ("2021", 60, 235), ("SALOON", 60, 262)) == {"year_made": "2021"}
    assert vehicle(("Tahun Dibuat / Make Year : 2021", 60, 200)) == {"year_made": "2021"}
    # a make is still read beside its own label, and the next label is no make
    assert fields(("Make/Model : PERODUA MYVI", 60, 200))["make_model"] == "PERODUA MYVI"
    assert fields(("Make :", 60, 200), ("TYPE OF BODY", 60, 235)).get("make_model") is None


# --- the plate after a label in two languages -------------------------------------------------------
def test_the_plate_after_a_label_in_two_languages_is_read_and_a_neighbour_is_not():
    label = ("Registration No. / No. Pendaftaran : WXY 1234", 60, 240)
    assert fields(label)["plate_number"] == "WXY1234"
    for neighbour in (("NCD 25 %", 700, 240), ("RM 26,000.00", 700, 240), ("NO 5 JALAN MERANTI", 60, 275)):
        assert fields(label, neighbour)["plate_number"] == "WXY1234", neighbour
    assert fields(("No. Pendaftaran / Reg. No. : WXY 1234", 60, 240), ("NCD 25 %", 700, 240))["plate_number"] == "WXY1234"
    assert fields(("Registration No. :", 60, 240), ("NCD 25 %", 700, 240)).get("plate_number") is None
    assert fields(("Vehicle No : WXY 1234 (PERODUA MYVI)", 60, 240))["plate_number"] == "WXY1234"


# --- the insured ------------------------------------------------------------------------------------
def test_the_insured_is_read_after_a_label_in_two_languages_and_never_from_the_hire_purchase_owner_s_row():
    assert fields(("Hire Purchase Owner / Pemunya Sewa Beli", 60, 670), ("NORTHWIND BANK BERHAD", 500, 670)) \
        == {**fields(), "financier_name": "NORTHWIND BANK BERHAD"}
    assert fields()["insured_name"] == "AHMAD BIN ALI"
    assert fields(("SITI BINTI OMAR", 60, 200))["insured_name"] == "AHMAD BIN ALI"
    assert fields(("ENDORSEMENTS / ENDORSEMEN", 60, 200), ("15 - HIRE PURCHASE", 60, 240))["insured_name"] == "AHMAD BIN ALI"
    # with no label of the insured's own, the hire purchase owner's Malay label gives no insured
    head = HEAD[:3]
    assert fields(("Hire Purchase Owner / Pemunya Sewa Beli", 60, 670), ("NORTHWIND BANK BERHAD", 500, 670),
                  head=head).get("insured_name") is None


# --- e-hailing --------------------------------------------------------------------------------------
def _with(swap):
    page = _schedule()
    page[0]["lines"] = [dict(ln, text=swap.get(ln["text"], ln["text"])) for ln in page[0]["lines"]]
    return insurance.parse(page)["extra"]["e_hailing"]


def test_e_hailing_is_not_true_where_the_page_says_the_cover_does_not_extend_to_it():
    other = {"Private Hire Car / Kereta Sewa Persendirian": "Windscreen / Cermin", "(e-Hailing)": "(RM 500)"}
    assert _with({}) is True  # printed as an extra cover
    assert _with(other) is False  # never named
    assert _with({**other, "Optional Cover": "E-Hailing : NO"}) is None
    assert _with({**other, "Optional Cover": "E-Hailing Cover : NOT COVERED"}) is None
    assert _with({"Optional Cover": "Limitations as to use", "Private Hire Car / Kereta Sewa Persendirian": "Not covered: use as a private hire car",
                  "(e-Hailing)": "or for hire or reward"}) is None
    assert _with({"Optional Cover": "Limitations as to use", "Private Hire Car / Kereta Sewa Persendirian": "Excluding e-hailing use",
                  "(e-Hailing)": "Private use only"}) is None


# --- the value under a label, by its place ----------------------------------------------------------
def test_under_a_label_the_piece_nearest_its_left_edge_is_its_value():
    assert vehicle(("Year of Manufacture / Tahun Dibuat", 60, 200), ("Cubic Capacity", 480, 200), ("2019", 60, 235), ("1998", 460, 235)) \
        == {"year_made": "2019", "engine_capacity_cc": "1998"}


# --- the earlier critic's pages ---------------------------------------------------------------------
# each body, what its four fields are, and what else it prints that the reader may take
CRITIC = [
    ("A", [("1. No. Pendaftaran Kenderaan / Vehicle Regn. No.", 60, 200), ("2. Tahun Dibuat / Make Year", 660, 200),
           ("3. Ruang Duduk / Seating Capacity", 1000, 200), ("WXY 2019", 60, 235), ("2021", 660, 235), ("5", 1000, 235),
           ("4. Keupayaan Padu / Cubic Capacity", 60, 290), ("5. Warna / Colour", 660, 290), ("1998", 60, 325), ("PUTIH", 660, 325)],
     {"year_made": "2021", "engine_capacity_cc": "1998", "seating_capacity": "5"}, {"plate_number": "WXY2019"}),
    # the labels read as one line and the values as one: not split by guesswork, so not taken (a lesser fault)
    ("A2", [("1. No. Pendaftaran Kenderaan / Vehicle Regn. No. 2. Tahun Dibuat / Make Year 3. Ruang Duduk / Seating Capacity", 60, 200),
            ("WXY 2019 2021 5", 60, 235), ("4. Keupayaan Padu / Cubic Capacity 5. Warna / Colour", 60, 290), ("1998 PUTIH", 60, 325)],
     {}, {"plate_number": "WXY2019"}),
    ("A3", [("1. Make Year : 2021 2. Seating Capacity : 5 3. Cubic Capacity : 1998", 60, 200)],
     {"year_made": "2021", "engine_capacity_cc": "1998", "seating_capacity": "5"}, {}),
    ("A4", [("15 Cubic Capacity 16 Seating Capacity 17 Year of Make", 60, 200), ("1998 2019", 60, 235)], {}, {}),
    ("B", [("14 Make & Model", 60, 200), ("15 Cubic Capacity/ Tonnage", 500, 200), ("16 Seating Capacity", 940, 200),
           ("Buatan & Model", 60, 228), ("Keupayaan Enjin/", 500, 228), ("Muatan Tempat Duduk", 940, 228), ("PERODUA MYVI", 60, 262),
           ("5", 940, 262), ("17 Year of Make", 60, 320), ("18 Type of Body", 500, 320), ("19 Reg Card No.", 940, 320),
           ("Tahun Diperbuat", 60, 348), ("Jenis Badan", 500, 348), ("No Kad Pendaftaran", 940, 348), ("2019", 60, 382),
           ("HATCHBACK", 500, 382), ("A1234567", 940, 382)],
     {"year_made": "2019", "seating_capacity": "5"}, {"make_model": "PERODUA MYVI"}),
    ("C", [("Cubic Capacity / Keupayaan Enjin :", 60, 200), ("Year of Manufacture / Tahun Diperbuat : 2019", 700, 200)],
     {"year_made": "2019"}, {}),
    ("C2", [("Tahun Di Perbuat / Year of Make : 2019", 60, 200), ("Muatan Tempat Duduk / Seating Capacity :", 700, 200),
            ("No. Pendaftaran / Reg. No. : WXY 1234", 60, 240), ("NCD 25 %", 700, 240)],
     {"year_made": "2019"}, {"plate_number": "WXY1234", "ncd_percent": "25"}),
    ("C3", [("Seating Capacity :", 60, 200), ("Trailer No :", 700, 200), ("12", 700, 235)], {}, {}),
    ("D", [("Make/Model : PERODUA MYVI", 60, 200), ("Cubic Capacity : 1998", 60, 240), ("Seating Capacity :", 60, 280),
           ("Age of Vehicle : 6", 700, 280), ("Year of Make :", 60, 320), ("Cubic Capacity (cc) : 1998", 700, 320)],
     {"engine_capacity_cc": "1998"}, {"make_model": "PERODUA MYVI"}),
    ("E", [("Engine C.C/Horse Power/Tonnage/Watt : 150 KW", 60, 200), ("Seating Capacity : 5", 60, 240)], {"seating_capacity": "5"}, {}),
    ("E2", [("CC / KG / Horse power / CC/KG/Kuasa kuda : 5000 KG", 60, 200)], {}, {}),
    ("E3", [("Engine C.C/Horse Power/Tonnage/Watt : 1496 CC", 60, 200)], {"engine_capacity_cc": "1496"}, {}),
    ("E4", [("Cubic Capacity : 2.5 TON", 60, 200), ("Seating Capacity : 4+1", 60, 240), ("Year of Make : 2019/2020", 60, 280)], {}, {}),
    ("F", [("Hire Purchase Owner / Pemilik Sewa Beli : NORTHWIND BANK BERHAD", 60, 200)], {"financier_name": "NORTHWIND BANK BERHAD"}, {}),
    ("F1", [("Hire Purchase Owner : NOT APPLICABLE", 60, 200)], {}, {}),
    ("F2", [("Hire Purchase Owner / Pemilik Sewa Beli : TIADA / NIL", 60, 200)], {}, {}),
    ("F3", [("Hire Purchase Owner / Pemilik Sewa Beli : NOT APPLICABLE", 60, 200)], {}, {}),
    ("F4", [("Hire Purchase Owner / Pemilik Sewa Beli :", 60, 200), ("Named Driver / Pemandu Dinamakan", 60, 240), ("SITI BINTI OMAR", 60, 275)],
     {}, {}),
    ("F5", [("ENDORSEMENTS / ENDORSEMEN", 60, 200), ("15 - HIRE PURCHASE", 60, 240), ("STRIKE RIOT AND CIVIL COMMOTION", 60, 275),
            ("89 - AGREED VALUE", 60, 310)], {}, {}),
    ("F6", [("Hire Purchase Owner :", 60, 200), ("Authorised Driver", 60, 240), ("ANY PERSON DRIVING WITH THE INSURED'S PERMISSION", 60, 275)],
     {}, {}),
    ("F7", [("Hire Purchase Owner / Pemilik Sewa Beli : AHMAD BIN ALI", 60, 200)], {}, {}),
    ("G", [("Cubic Capacity", 60, 200), ("Year of Manufacture", 500, 200), ("Seating Capacity", 940, 200), ("1998", 60, 235),
           ("2019", 500, 235), ("5", 940, 235)], {"engine_capacity_cc": "1998", "year_made": "2019", "seating_capacity": "5"}, {}),
]
# what every page prints outside its body
PRINTED = {"insurer_name": "NORTHWIND GENERAL INSURANCE BERHAD", "policy_number": "JVE4495625", "insured_name": "AHMAD BIN ALI",
           "basic_premium": "589.49", "gross_premium": "589.49", "service_tax": "35.37", "stamp_duty": "10.00",
           "total_payable": "634.86", "currency": "MYR"}
# the critic's second set of pages has its own foot: one amount under "Premium" and a total far below
FOOT_TWO = [_at("Premium / Premium", 700, 900), _at("634.86", 1250, 900)] + [_at("Clause %d of the schedule." % n, 60, 960 + 30 * n) for n in range(6)] \
    + [_at("Total Due / Jumlah Berbayar", 700, 1160), _at("634.86", 1250, 1160)]
PRINTED_TWO = {"insurer_name": "NORTHWIND GENERAL INSURANCE BERHAD", "policy_number": "JVE4495625", "insured_name": "AHMAD BIN ALI",
               "basic_premium": "634.86", "total_payable": "634.86", "currency": "MYR"}


def test_the_critic_s_pages_give_no_wrong_value_and_the_four_fields_as_printed():
    for what, body, four, more in CRITIC:
        for foot, printed in ((FOOT, PRINTED), (FOOT_TWO, PRINTED_TWO)):
            f = fields(*body, foot=foot)
            wrong = {k: v for k, v in f.items() if v is not None and {**printed, **more, **four}.get(k) != v}
            assert wrong == {}, what
            assert {k: f[k] for k in VEHICLE if f.get(k) is not None} == four, what
            assert {k: f.get(k) for k in printed} == printed, what
            assert {k: f.get(k) for k in more} == more, what


# --- the second round: what the first round's rules broke or still missed ---------------------------
# the vehicle's rows as a photo shows them: every value a line lower than its label, as the premium column
# of `_schedule(34)` stands
SHIFTED = [("Year of Manufacture / Tahun Dibuat", 60, 800), ("2021", 500, 834), ("Cubic Capacity / Keupayaan Enjin (CC)", 60, 840),
           ("1496", 500, 874), ("Seating Capacity / Muatan Tempat Duduk", 60, 880), ("5", 500, 914)]


def _on_schedule(*extra, shift=0):
    page = _schedule(shift)
    lines = page[0]["lines"] + [_at(*e) for e in extra]
    page[0].update(lines=lines, height=1300, text="\n".join(ln["text"] for ln in lines))
    out = extract.FORMS["motor_insurance"](page)
    assert out is not None
    return out


def test_values_a_line_lower_than_their_labels_never_give_the_year_as_the_engine_size():
    for body, shift in ((SHIFTED, 0), (SHIFTED, 34), (SHIFTED + [("Hire Purchase Owner / Pemunya Sewa Beli", 60, 920),
                                                                 ("NORTHWIND BANK BERHAD", 500, 954)], 34)):
        f = _on_schedule(*body, shift=shift)["fields"]
        assert f.get("engine_capacity_cc") in (None, "1496"), body
        assert f.get("year_made") in (None, "2021") and f.get("seating_capacity") == "5", body
    # level with their labels, all three are read
    f = _on_schedule(*[(t, x, y - 34 if x == 500 else y) for t, x, y in SHIFTED])["fields"]
    assert (f["year_made"], f["engine_capacity_cc"], f["seating_capacity"]) == ("2021", "1496", "5")


def test_a_cc_label_or_a_unit_label_after_a_value_ends_it():
    assert vehicle(("Year of Make : 2019 CC 1496", 60, 200)) == {"year_made": "2019"}
    assert vehicle(("Cubic Capacity : 2494 Tonnage : 1.5", 60, 200)) == {"engine_capacity_cc": "2494"}
    assert vehicle(("Cubic Capacity : 1496   Horse Power : 108", 60, 200)) == {"engine_capacity_cc": "1496"}
    assert vehicle(("Seating Capacity : 5 Watt : -", 60, 200)) == {"seating_capacity": "5"}
    # a unit with no colon after it is the value's own and still fails it
    assert vehicle(("Cubic Capacity : 1500 WATT", 60, 200)) == {}
    assert vehicle(("Cubic Capacity : 1496 CC", 60, 200)) == {"engine_capacity_cc": "1496"}


def test_the_financier_label_s_other_line_is_passed_over_to_the_lender():
    for other in ("Financier", "Syarikat Kewangan", "(Bank/Finance Company)", "Pemunya Sewa Beli"):
        assert vehicle(("Hire Purchase Owner /", 60, 200), (other, 60, 228), ("NORTHWIND BANK BERHAD", 60, 260)) == \
            {"financier_name": "NORTHWIND BANK BERHAD"}, other


def test_e_hailing_bought_with_a_premium_is_true_whatever_else_stands_on_its_row():
    # "No" before a number is a number's: the endorsement that gives the cover
    assert _with({"Optional Cover": "Endorsement No 112 - Private Hire Car (E-Hailing)", "Private Hire Car / Kereta Sewa Persendirian": "-",
                  "(e-Hailing)": "-"}) is True
    # the cell beside denies the cover only when it says so whole; "N/A" or a dash in the sum's column, with the
    # premium after it on the row, is no denial
    for cell, premium, want in (("N/A", "150.00", True), ("No excess", None, True), ("N/A", None, None), ("-", None, None),
                                ("NOT COVERED", None, None), ("NO", "0.00", None)):
        body = [("Private Hire Car (E-Hailing)", 60, 620), (cell, 600, 620)] + ([(premium, 900, 620)] if premium else [])
        assert read(*body)["extra"]["e_hailing"] is want, (cell, premium)


def test_a_plate_followed_by_a_comma_and_words_is_read_and_an_amount_is_not():
    assert fields(("Registration No. : WXY 1234, PERODUA MYVI", 60, 240))["plate_number"] == "WXY1234"
    assert fields(("Vehicle No. : WXY 1234, PERODUA MYVI", 60, 240))["plate_number"] == "WXY1234"
    assert fields(("Registration No. :", 60, 240), ("RM 26,000.00", 700, 240)).get("plate_number") is None


# --- the third round: what the independent check left ------------------------------------------------
def test_short_labels_whose_values_a_photo_moved_a_line_lower_never_give_the_year_as_the_engine_size():
    short = [("Year of Manufacture", 60, 800), ("2021", 500, 834), ("Cubic Capacity", 60, 840), ("1496", 500, 874),
             ("Seating Capacity", 60, 880), ("5", 500, 914)]
    for body in (short, short[:4]):
        f = _on_schedule(*body)["fields"]
        assert f.get("engine_capacity_cc") in (None, "1496") and f.get("year_made") in (None, "2021"), body
    # level with their labels, all three are read; a year left empty does not take the engine size printed level with its own label
    f = _on_schedule(*[(t, x, y - 34 if x == 500 else y) for t, x, y in short])["fields"]
    assert (f["year_made"], f["engine_capacity_cc"], f["seating_capacity"]) == ("2021", "1496", "5")
    assert vehicle(("Year of Manufacture", 60, 800), ("Cubic Capacity", 60, 840), ("1998", 500, 840)) == {"engine_capacity_cc": "1998"}


def test_a_financier_label_s_own_words_are_passed_over_to_the_lender():
    bank = "NORTHWIND BANK BERHAD"
    for second in ("(if any)", "(jika ada)", "Name of Financier", "(Nama Syarikat)"):
        assert vehicle(("Hire Purchase Owner", 60, 800), (second, 60, 828), (bank, 60, 860)) == {"financier_name": bank}, second
        assert vehicle(("Hire Purchase Owner", 60, 800), (second, 330, 800), (bank, 600, 800)) == {"financier_name": bank}, second
    assert vehicle(("Hire Purchase Owner (if any) : " + bank, 60, 800)) == {"financier_name": bank}
    # "CO" at the head of a lender's name is the name's, not the label's "Co."
    assert vehicle(("Hire Purchase : CO-OPBANK PERTAMA MALAYSIA BERHAD", 60, 800)) == {"financier_name": "CO-OPBANK PERTAMA MALAYSIA BERHAD"}


def test_an_address_under_an_empty_financier_label_is_no_lender():
    assert vehicle(("Hire Purchase Owner :", 60, 200), ("MENARA NORTHWIND BANK", 60, 240), ("JALAN AMPANG", 60, 270)) == {}
    assert vehicle(("Hire Purchase Owner :", 60, 200), ("NORTHWIND BANK BERHAD", 60, 240)) == {"financier_name": "NORTHWIND BANK BERHAD"}


def test_e_hailing_with_no_excess_or_a_limit_on_its_period_is_still_bought():
    for cell in ("NIL", "NO", "Tiada"):
        assert read(("Private Hire Car (E-Hailing)", 60, 620), (cell, 600, 620), ("150.00", 900, 620))["extra"]["e_hailing"] is True, cell
        # with nothing paid for it, the same cell denies it
        assert read(("Private Hire Car (E-Hailing)", 60, 620), (cell, 600, 620), ("0.00", 900, 620))["extra"]["e_hailing"] is None, cell
    for line in ("E-Hailing cover without excess", "Private Hire Car (E-Hailing) - no excess",
                 "E-Hailing extension, not exceeding the period of insurance"):
        assert read((line, 60, 620), ("150.00", 900, 620))["extra"]["e_hailing"] is True, line
    for cell in ("NOT COVERED", "Tidak", "Excluded"):  # these deny it whatever follows
        assert read(("Private Hire Car (E-Hailing)", 60, 620), (cell, 600, 620), ("150.00", 900, 620))["extra"]["e_hailing"] is None, cell


def test_a_number_before_an_unnumbered_label_is_a_value_not_its_item_number():
    assert vehicle(("12. Seating Capacity : 5 Cubic Capacity : 1496", 60, 200)) == {"seating_capacity": "5", "engine_capacity_cc": "1496"}
    assert vehicle(("12. Seating Capacity : 13. Cubic Capacity : 1496", 60, 200)) == {"engine_capacity_cc": "1496"}


def test_the_insured_after_a_malay_label_on_one_line_and_short_cover_note_labels_are_read():
    for label in ("Name of Insured / Nama Yang Diinsuranskan", "Insured Name / Nama Diinsuranskan"):
        head = HEAD[:3] + [_at(label + " : AHMAD BIN ALI", 60, 140)]
        assert fields(head=head)["insured_name"] == "AHMAD BIN ALI", label
    assert vehicle(("C.C. : 1496", 60, 200), ("Seats : 5", 60, 240)) == {"engine_capacity_cc": "1496", "seating_capacity": "5"}
    # "CC" or "seats" not at a line's head with a colon stays what it was
    assert vehicle(("Cubic Capacity : 1496 CC", 60, 200), ("5 seats", 60, 240)) == {"engine_capacity_cc": "1496"}


def test_a_lender_far_right_of_a_financier_label_with_no_colon_is_read_past_the_cells_between():
    # the shape of real schedules: the label with its other language in brackets and no colon, the lender alone
    # far to its right, sometimes after ": ", with a premium column's short cells and amounts between
    bank = "NORTHWIND ISLAMIC BANK BERHAD"
    for label in ("Hire Purchase Owner / (Pemilik Sewa Beli)", "Hire Purchase Owner / (Milik Sewa Beli)",
                  "Hire Purchase Owner (Pemilik Sewa Beli)", "Hire Purchase Owner / Leasing"):
        for lead in ("", ": "):
            for between in ([], [("1,234.00", 700)], [("Basic Premium", 600), ("1,234.00", 900)], [("Loading", 600), ("0.00", 900)]):
                body = [(label, 94, 600)] + [(t, x, 600) for t, x in between] + [(lead + bank, 1240, 600)]
                assert vehicle(*body) == {"financier_name": bank}, body
    # a lender is never taken past another label and its value, nor past a cell that says there is none
    assert vehicle(("Hire Purchase Owner (Pemilik Sewa Beli)", 94, 600), ("Name of Insured : NORTHWIND TRADING", 500, 600),
                   (bank, 1240, 600)) == {}
    assert vehicle(("Hire Purchase Owner (Pemilik Sewa Beli)", 94, 600), ("NIL", 600, 600), (bank, 1240, 600)) == {}
    # the label's bracketed tails that were read before still are
    assert vehicle(("Hire Purchase Owner (Bank/Finance Company) : " + bank, 94, 600)) == {"financier_name": bank}
    assert vehicle(("Hire Purchase Owner (if any)", 94, 600), (bank, 1240, 600)) == {"financier_name": bank}


def test_a_denied_e_hailing_cell_stays_denied_by_an_amount_of_another_label_on_its_row():
    for row in ([("E-Hailing :", 60, 620), ("NO", 300, 620), ("Gross Premium / Premium Kasar", 700, 620), ("589.49", 1250, 620)],
                [("Private Hire Car (E-Hailing)", 60, 620), ("Tiada", 400, 620), ("Stamp Duty", 700, 620), ("10.00", 1250, 620)],
                [("E-Hailing", 60, 620), ("NIL", 400, 620), ("Sum Insured (RM)", 700, 620), ("26,000.00", 1250, 620)],
                [("E-Hailing", 60, 620), ("N/A", 400, 620), ("Sum Insured (RM)", 700, 620), ("26,000.00", 1250, 620)]):
        assert read(*row)["extra"]["e_hailing"] is None, row
    # an amount straight after the cell is the cover's premium, also with RM before it
    for premium in ("150.00", "RM 150.00"):
        assert read(("E-Hailing", 60, 620), ("NIL", 400, 620), (premium, 900, 620))["extra"]["e_hailing"] is True, premium


def test_a_dash_on_the_next_label_s_row_under_a_long_label_does_not_cancel_its_value():
    # the shape of real schedules: a label in two languages long enough to reach over the value column, its value to its
    # right, and on the next row another label whose value is a dash or "NIL" standing under the long label. That dash
    # is the next label's: the lender and the engine's size beside their own labels are still read
    for bank in ("NORTHWIND BANK BHD", "NORTHWIND ISLAMIC BERHAD"):
        for nxt in ([("Excess / (Ekses)", 94, 640), ("-", 400, 640)], [("Named Driver", 94, 640), ("NIL", 300, 640)]):
            for between in ([], [("1,234.00", 700, 600)]):
                body = [("Hire Purchase Owner / (Pemilik Sewa Beli)", 94, 600)] + between + [(bank, 1240, 600)] + nxt
                assert vehicle(*body) == {"financier_name": bank}, body
    for nxt in ([("Tonnage :", 60, 240), ("-", 450, 237)], [("Hire Purchase Owner :", 60, 240), ("-", 450, 240)],
                [("Kuasa Kuda :", 60, 240), ("N/A", 400, 242)]):
        body = [("Cubic Capacity / Keupayaan Enjin :", 60, 200), ("1998", 450, 196)] + nxt
        assert vehicle(*body) == {"engine_capacity_cc": "1998"}, body
    # a dash beside the label itself still says there is none
    assert vehicle(("Hire Purchase Owner / (Pemilik Sewa Beli)", 94, 600), ("-", 700, 600), ("NORTHWIND BANK BHD", 94, 640)) == {}


def test_a_label_in_two_languages_over_two_lines_keeps_the_value_set_between_them():
    # "Cubic Capacity" over "Keupayaan Enjin", the value a little higher than the second line, a premium column beside
    assert vehicle(("Cubic Capacity", 60, 400), ("Keupayaan Enjin", 60, 431), ("1496 CC", 530, 422),
                   ("Year of Manufacture", 60, 470), ("2019", 530, 470)) == {"engine_capacity_cc": "1496", "year_made": "2019"}
