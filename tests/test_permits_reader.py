"""The permit and inspection reader (app/permits.py): which Puspakom paper a page is, given as one answer for
its name, its layout and the rules it is read by, and the values of the inspection and of the e-hailing
vehicle permit, each taken only where it has its own shape. Every paper here is made up."""
from datetime import date

from app import permits
from tests.test_extract import PERMIT, _at
from tests.test_layouts import REPORT, SLIP
from tests.test_naming import cells
from tests.test_ride_documents import APAD

REPORT_CODE, SLIP_CODE = "inspection_report", "inspection_windscreen_slip"


def inspected(lines, width=1920, today=None):
    return permits.inspection([{"page": 1, "width": width, "lines": lines}], today=today)


def permit(lines, today=None):
    return permits.evp([{"page": 1, "width": 1800, "lines": lines}], today=today)


def replaced(lines, old, *new):
    """`lines` with the line that reads `old` taken out and `new` put in its place."""
    n = next(n for n, ln in enumerate(lines) if ln["text"] == old)
    return lines[:n] + list(new) + lines[n + 1:]


# --- which Puspakom paper a page is ---------------------------------------------------------------
def test_a_slip_that_names_the_report_is_the_slip_and_is_read_as_one():
    for last in ("Rujuk Laporan Pemeriksaan Kenderaan", "LAPORAN PEMERIKSAAN KENDERAAN"):
        slip = SLIP + [_at(last, 20, 495)]
        assert permits.is_inspection(slip) and permits.inspection_layout(slip) == SLIP_CODE
        f = inspected(slip, 480, today=date(2024, 1, 1))["fields"]
        assert (f["plate_number"], f["expiry_date"], f["inspection_date"], f["report_number"]) == \
            ("WXY1234", "2024-11-05", "2023-10-28", "W031683303")
    # a workshop's letter that names the report is still neither
    assert permits.inspection_layout(cells(["NORTHWIND WORKSHOP", "Sila rujuk Laporan Pemeriksaan Kenderaan yang dilampirkan."])) is None


FORM_NUMBERED = [_at("LAPORAN PEMERIKSAAN (VR1.PIN2/2019)", 400, 90, 40), _at("PUSPAKOM SHAH ALAM", 170, 200),
                 _at("NO PENDAFTARAN", 167, 335), _at("WXY1234", 456, 332), _at("NO. ENJIN/MOTOR #", 167, 376), _at("S4PHVK6058", 457, 374),
                 _at("NO. CASIS #", 167, 418), _at("PL1BH6STRJG032754", 457, 415), _at("BUATAN", 1024, 365), _at("PROTON", 1337, 361),
                 _at("TAHUN DIPERBUAT", 1026, 446), _at("2017", 1340, 442), _at("ODOMETER", 167, 500), _at("123456", 457, 498),
                 _at("TARIKH PEMERIKSAAN", 1030, 507), _at("24-DEC-2023", 1344, 500), _at("KEPUTUSAN: LULUS", 170, 900),
                 _at("PERAKUAN PEMERIKSAAN SAH SEHINGGA", 170, 1000), _at("23-JUN-2024", 760, 1000)]


def test_a_report_whose_heading_carries_its_form_number_is_the_report_and_read_by_its_labels():
    without_certificate = FORM_NUMBERED[:-2]
    named = [_at("LAPORAN PEMERIKSAAN KENDERAAN (VR1.PIN2/2019)", 400, 90, 40)] + FORM_NUMBERED[1:]
    for lines in (FORM_NUMBERED, without_certificate, named):
        assert permits.is_inspection(lines) and permits.inspection_layout(lines) == REPORT_CODE
        f = inspected(lines)["fields"]
        assert (f["mileage_km"], f["make"], f["year_made"], f["result"], f["inspection_date"]) == \
            ("123456", "PROTON", "2017", "LULUS", "2023-12-24")
    assert inspected(FORM_NUMBERED)["fields"]["expiry_date"] == "2024-06-23"


MEDICAL = [("Tarikh Pemeriksaan", "12/03/2026"), ("Jenis Pemeriksaan", "PSV / E-HAILING"), ("Keputusan Pemeriksaan", "LAYAK MEMANDU"),
           ("Pengamal Perubatan", "Dr LIM AH KOW"), ("No. Pendaftaran", "MMC 45678"), ("Sah Sehingga", "11/03/2027")]


def test_a_doctor_s_report_is_no_inspection_report_for_want_of_a_vehicle_s_own_label():
    # a driver's medical report prints the dates, the kind and the result of an examination, a registration number and
    # what it is valid until: none of them is a label only a vehicle's paper prints
    mentions = cells(["KLINIK NORTHWIND", "LAPORAN PEMERIKSAAN KESIHATAN", ("Nama", "TAN MEI LING")] + MEDICAL
                     + ["Laporan ini bukan Laporan Pemeriksaan Kenderaan."])
    headed = cells(["KLINIK NORTHWIND", "LAPORAN PEMERIKSAAN", ("Nama", "TAN MEI LING")] + MEDICAL)
    for lines in (mentions, headed):
        assert not permits.is_inspection(lines) and permits.inspection_layout(lines) is None
    # the tests' report still is one, by the same rule
    assert permits.is_inspection(REPORT) and permits.inspection_layout(REPORT) == REPORT_CODE


def test_a_report_with_an_insurer_s_word_in_a_value_is_still_read_by_its_labels():
    for old, new in (("PERSONA 1.6L CVT", "SAGA 1.3 PREMIUM S"), ("AHMAD BIN ALI", "NORTHWIND TAKAFUL BERHAD")):
        lines = [ln if ln["text"] != old else {**ln, "text": new} for ln in REPORT]
        assert permits.inspection_layout(lines) == REPORT_CODE
        f = inspected(lines)["fields"]
        assert (f["plate_number"], f["mileage_km"], f["result"]) == ("WXY1234", "86412", "LULUS")
    assert inspected([ln if ln["text"] != "PERSONA 1.6L CVT" else {**ln, "text": "SAGA 1.3 PREMIUM S"} for ln in REPORT]) \
        ["fields"]["model"] == "SAGA 1.3 PREMIUM S"
    # the permit too: its holder may be a takaful firm
    lines = [ln if ln["text"] != "AHMAD BIN ALI" else {**ln, "text": "NORTHWIND TAKAFUL BERHAD"} for ln in APAD]
    f = permit(lines, today=date(2024, 1, 1))["fields"]
    assert (f["holder_name"], f["plate_number"]) == ("NORTHWIND TAKAFUL BERHAD", "WXY1234")
    # a page that is no permit by its own test and speaks of insurance is still passed by
    assert permits.evp([{"page": 1, "width": 800, "lines": [_at("E-HAILING INSURANCE PREMIUM", 10, 10)]}]) is None


def test_a_page_the_caller_says_is_an_inspection_is_still_read_loosely():
    # a slip with few marks and no chassis number: no inspection by the strict test, read on the caller's word
    few = [_at("PERAKUAN PEMERIKSAAN", 30, 100), _at("WXY1234", 30, 150), _at("SAH SEHINGGA 01/01/2027", 30, 200)]
    assert not permits.is_inspection(few)
    f = inspected(few, 480)["fields"]
    assert (f["plate_number"], f["expiry_date"]) == ("WXY1234", "2027-01-01")
    # read loosely, it is still read by the slip's own rules: a lone date at its foot is the day of the inspection
    foot = [_at("PERAKUAN PEMERIKSAAN", 30, 100), _at("WXY1234", 30, 150), _at("SAH SEHINGGA/VALID UNTIL", 30, 200),
            _at("28-OCT-2023", 30, 420)]
    assert not permits.is_inspection(foot)
    out = inspected(foot, 480, today=date(2024, 1, 1))
    assert (out["fields"].get("expiry_date"), out["fields"]["inspection_date"], out["extra"]) == (None, "2023-10-28", {})



def test_laporan_pemeriksaan_alone_is_the_report_s_heading_only_on_a_page_that_bears_puspakom_s_mark():
    # an insurer's pre-inspection and a clinic's report of a driver print the two words and a vehicle's labels too
    insurer = cells(["NORTHWIND TAKAFUL BERHAD", "LAPORAN PEMERIKSAAN", ("No. Polisi", "P/23/000123"), ("No. Pendaftaran", "WXY1234"),
                     ("No. Casis", "PL1BH6STRJG032754"), ("No. Enjin", "S4PHVK6058"), ("Buatan", "PROTON"), ("Tahun Diperbuat", "2008")])
    medical = cells(["KLINIK NORTHWIND", "LAPORAN PEMERIKSAAN", ("Nama", "TAN MEI LING"), ("Tarikh Pemeriksaan", "12/03/2026"),
                     ("Jenis Pemeriksaan", "PSV / E-HAILING"), ("Kategori Kenderaan", "KERETA (E-HAILING)"),
                     ("Keputusan Pemeriksaan", "LAYAK MEMANDU"), ("Sah Sehingga", "11/03/2027")])
    for lines in (insurer, medical):
        assert not permits.is_inspection(lines) and permits.inspection_layout(lines) is None
        assert inspected(lines, 1400) is None
    # Puspakom's own form with its number after the two words is still the report
    assert permits.inspection_layout(FORM_NUMBERED) == REPORT_CODE and inspected(FORM_NUMBERED)["fields"]["make"] == "PROTON"

# --- the inspection's values ------------------------------------------------------------------------
def result(*more, without=("KEPUTUSAN: LULUS",)):
    lines = [ln for ln in REPORT if ln["text"] not in without] + list(more)
    return inspected(lines)["fields"].get("result")


def test_the_result_is_the_labelled_verdict_and_never_a_word_out_of_another_line():
    assert result(_at("KEPUTUSAN: TIDAK LULUS", 170, 1300)) == "TIDAK LULUS"
    assert result(_at("BREK : LULUS", 170, 1100), _at("LAMPU : GAGAL", 170, 1150), _at("KEPUTUSAN: GAGAL", 170, 1300)) == "GAGAL"
    assert result(_at("L = LULUS   G = GAGAL", 170, 1100), _at("KEPUTUSAN: GAGAL", 170, 1300)) == "GAGAL"
    assert result(_at("Kenderaan yang GAGAL perlu diperiksa semula dalam 30 hari", 170, 1200), _at("KEPUTUSAN: LULUS", 170, 1300)) == "LULUS"
    assert result(_at("Kenderaan yang LULUS akan diberi perakuan", 170, 1200), _at("KEPUTUSAN: GAGAL", 170, 1300)) == "GAGAL"
    assert result(_at("LULUS / GAGAL", 170, 1250), _at("KEPUTUSAN: GAGAL", 170, 1300)) == "GAGAL"
    assert result(_at("PASS TOL TIDAK DISERTAKAN", 170, 1300)) is None
    # the verdict beside its label, or on the line under it
    assert result(_at("BREK : LULUS", 170, 1100), _at("KEPUTUSAN", 170, 1300), _at("GAGAL", 170, 1340)) == "GAGAL"
    assert result(_at("KEPUTUSAN PEMERIKSAAN", 170, 1300), _at("GAGAL", 600, 1300)) == "GAGAL"
    # the label with its value not read: nothing, not the brake's verdict
    assert result(_at("BREK : LULUS", 170, 1100), _at("KEPUTUSAN PEMERIKSAAN", 170, 1300)) is None
    # a model's name that holds the word is no verdict
    assert result(_at("KEPUTUSAN: GAGAL", 170, 1300), without=("KEPUTUSAN: LULUS", "PERSONA 1.6L CVT")) == "GAGAL"
    lines = [ln if ln["text"] != "PERSONA 1.6L CVT" else {**ln, "text": "X PASS VAN"} for ln in REPORT if ln["text"] != "KEPUTUSAN: LULUS"]
    assert inspected(lines)["fields"].get("result") is None
    # two labelled verdicts that differ say nothing
    assert result(_at("KEPUTUSAN: LULUS", 170, 1300), _at("STATUS PEMERIKSAAN: GAGAL", 170, 1350)) is None
    # with no label: a stamp that is wholly the word, where all such lines agree
    assert result(_at("LULUS", 1400, 1400, 60)) == "LULUS"
    assert result(_at("LULUS", 1400, 1400, 60), _at("GAGAL", 1400, 1500, 60)) is None
    # "NO. KEPUTUSAN" is the report's number, and the report's own verdict is still read
    assert result(without=()) == "LULUS"



def test_the_verdict_is_read_in_both_languages_with_a_misread_letter_and_with_the_item_it_failed_on():
    item = _at("BREK : GAGAL", 170, 1100)  # an item's verdict above the overall one is never the result
    for text in ("KEPUTUSAN / RESULT : LULUS", "KEPUTUSAN/RESULT: LULUS", "KEPUTUSAN: LULUS / PASS", "KEPUTUSAN: LULUS (PASS)",
                 "KEPUTUSAN PEMERIKSAAN / INSPECTION RESULT : LULUS", "KEPUTU5AN: LULUS"):
        assert result(item, _at(text, 170, 1300)) == "LULUS", text
    assert result(item, _at("KEPUTUSAN", 170, 1300), _at("LULUS / PASS", 600, 1300)) == "LULUS"
    assert result(_at("BREK : LULUS", 170, 1100), _at("KEPUTUSAN: GAGAL - TAYAR", 170, 1300)) == "GAGAL"
    # the two languages disagreeing, or a second verdict after the dash, say nothing
    assert result(item, _at("KEPUTUSAN: LULUS / FAIL", 170, 1300)) is None
    assert result(item, _at("KEPUTUSAN: LULUS - GAGAL", 170, 1300)) is None
    # a stamp is the word alone: "GAGAL - TAYAR" standing by itself is no verdict
    assert result(_at("GAGAL - TAYAR", 1400, 1400, 60)) is None


def test_the_verdict_beside_its_label_is_read_past_a_colon_read_as_a_box_of_its_own():
    assert result(_at("BREK : GAGAL", 170, 1100), _at("KEPUTUSAN", 170, 1300), _at(":", 300, 1300), _at("LULUS", 330, 1300)) == "LULUS"


def test_a_keputusan_column_over_the_item_table_gives_no_item_s_verdict_for_the_result():
    table = [_at("PERKARA", 170, 1100), _at("KEPUTUSAN", 900, 1100), _at("BREK", 170, 1140), _at("LULUS", 900, 1140),
             _at("TAYAR", 170, 1180), _at("GAGAL", 900, 1180)]
    assert result(*table, _at("KEPUTUSAN PEMERIKSAAN: GAGAL", 170, 1300)) == "GAGAL"
    assert result(*table, _at("KEPUTUSAN: GAGAL", 170, 1300)) == "GAGAL"
    assert result(*table, _at("GAGAL", 1400, 1400, 60)) == "GAGAL"
    assert result(*table) is None
    # the verdict on the line under a label that stands alone on its row is still read
    assert result(_at("KEPUTUSAN", 170, 1300), _at("LULUS", 170, 1340)) == "LULUS"

def slip_with(*more, without=("BERKALA-05-NOV-2024",), today=date(2024, 1, 1)):
    lines = [ln for ln in SLIP if ln["text"] not in without] + list(more)
    return inspected(lines, 480, today=today)


def test_the_slip_s_date_at_its_foot_is_the_day_of_the_inspection_unless_the_slip_says_it_is_the_expiry():
    for more in ((), (_at("BERKALA-05-NOV", 65, 311),), (_at("METER TEKSI-28-OCT-2028", 65, 311),)):
        out = slip_with(*more, today=date(2026, 12, 4))
        assert (out["fields"].get("expiry_date"), out["fields"]["inspection_date"], out["extra"]) == (None, "2023-10-28", {})
    assert slip_with(_at("METER TEKSI-28-OCT-2028", 65, 311))["fields"]["meter_expiry_date"] == "2028-10-28"
    # one large date right under "SAH SEHINGGA / VALID UNTIL": the expiry
    out = slip_with(_at("05-NOV-2024", 65, 311, 60))
    assert (out["fields"]["expiry_date"], out["fields"]["inspection_date"], out["extra"]) == ("2024-11-05", "2023-10-28", {"expired": False})
    # two dates with no word before them: the later is the expiry
    out = slip_with(_at("05-NOV-2024", 65, 600))
    assert (out["fields"]["expiry_date"], out["fields"]["inspection_date"]) == ("2024-11-05", "2023-10-28")
    # the slip as printed, as before
    f = slip_with(without=())["fields"]
    assert (f["expiry_date"], f["inspection_date"], f["inspection_type"]) == ("2024-11-05", "2023-10-28", "BERKALA")


def test_a_month_with_a_letter_misread_is_read_only_where_one_month_fits():
    assert [permits._date("05-%s-2024" % m) for m in ("JUI", "JVN", "MAV", "JUH", "JUM", "MAK")] == [None] * 6
    assert [permits._date("05-%s-2024" % m) for m in ("0CT", "OCI", "DFC", "NDV", "SFP", "JAM", "MFI")] == \
        ["2024-10-05", "2024-10-05", "2024-12-05", "2024-11-05", "2024-09-05", "2024-01-05", "2024-05-05"]
    out = slip_with(_at("BERKALA-05-JUI-2024", 65, 311), today=date(2024, 6, 20))
    assert out["fields"].get("expiry_date") is None and "expired" not in out["extra"]
    out = permit(replaced(PERMIT, "12-Oct-2024", _at("12-Jui-2024", 730, 998)), today=date(2024, 6, 20))
    assert out["fields"]["expiry_date"] is None and out["extra"] == {}


def km(*new, label=None, width=1920):
    lines = [ln for ln in REPORT if ln["text"] != "86,412 KM"] + list(new)
    if label:
        lines = replaced(lines, "ODOMETER", _at(label, 167, 790))
    return inspected(lines, width)["fields"].get("mileage_km")


def test_the_odometer_is_its_own_label_a_reading_of_its_shape_standing_in_the_column_of_values():
    assert km(_at("86,412 KM", 457, 788)) == "86412"
    assert km(_at("86,412 KM", 457, 788), label="BACAAN ODOMETER") == "86412"
    # how many digits the meter shows is no reading, and no odometer label
    assert km(_at("5", 457, 788), label="JENIS ODOMETER : 5") is None and km(label="JENIS ODOMETER : 5") is None
    # more than seven digits, or a speed
    assert [km(_at(t, 457, 788)) for t in ("012 345 678", "123 456 789", "100 KM/J", "12,345.678")] == [None] * 4
    # a stamp's year, or a neighbour's number further along the row, where the value was not read
    assert km(_at("2023", 900, 790)) is None
    assert km(_at("2", 600, 790), _at("BIL. GANDAR", 700, 800)) is None


# --- the permit's values ----------------------------------------------------------------------------
def apad(old, *new):
    return permit(replaced(APAD, old, *new), today=date(2024, 1, 1))["fields"]


def test_the_number_of_seats_is_a_number_and_not_a_date_a_reference_or_a_sum():
    assert apad("4 (Termasuk Pemandu)", _at("4 orang", 730, 781))["seating_capacity"] == "4"
    assert permit(APAD)["fields"]["seating_capacity"] == "4"
    for value in ("2/2023", "13/10/2023", "4+1"):
        assert apad("4 (Termasuk Pemandu)", _at(value, 730, 781)).get("seating_capacity") is None


def test_the_identity_number_is_the_whole_value_in_the_card_s_grouping():
    assert apad("800101-14-5678", _at("800101145678", 730, 673))["id_number"] == "800101145678"
    assert apad("800101-14-5678", _at("800101-14-5678 (WARGANEGARA)", 730, 673))["id_number"] == "800101145678"
    for value in ("TEL 601234567890", "RUJ: 202310130001"):
        assert apad("800101-14-5678", _at(value, 730, 673)).get("id_number") is None


def test_the_plate_is_letters_and_digits_and_a_sentence_before_the_form_does_not_take_its_label():
    assert apad("WXY 1234", _at("WXY 1234 (BAHARU)", 730, 729))["plate_number"] == "WXY1234"
    f = permit(replaced(PERMIT, "WXY1234", _at("DISAHKAN", 730, 674)))["fields"]
    assert f.get("plate_number") is None and f["permit_number"] == "TE-WXY1234"
    # with no permit number either, the page gives nothing to go by
    assert permit(replaced(APAD, "WXY 1234", _at("DISAHKAN", 730, 729))) is None
    told = [_at("Pemilik hendaklah memastikan Nombor Pendaftaran Kenderaan dipamerkan pada setiap masa", 110, 400)] + APAD
    assert permit(told)["fields"]["plate_number"] == "WXY1234"


def test_the_issuer_is_a_line_that_wholly_is_its_name_as_the_page_prints_it():
    sentence = _at("Permit ini tidak sah bagi perkhidmatan di Semenanjung Malaysia yang dikawal oleh Agensi Pengangkutan Awam Darat",
                   110, 1100)
    board = replaced(APAD, "AGENSI PENGANGKUTAN AWAM DARAT", _at("LEMBAGA PELESENAN KENDERAAN PERDAGANGAN SABAH", 500, 190, 40))
    assert permit(board + [sentence])["fields"]["issuer_name"] == "LEMBAGA PELESENAN KENDERAAN PERDAGANGAN SABAH"
    headless = [ln for ln in APAD if "AGENSI" not in ln["text"]]
    asked = _at("Sebarang pertanyaan sila hubungi Agensi Pengangkutan Awam Darat di talian 1-800-88-7723", 110, 1100)
    assert "issuer_name" not in permit(headless + [asked])["fields"]
    english = replaced(APAD, "AGENSI PENGANGKUTAN AWAM DARAT", _at("LAND PUBLIC TRANSPORT AGENCY", 600, 190, 40))
    assert permit(english)["fields"]["issuer_name"] == "LAND PUBLIC TRANSPORT AGENCY"
    with_apad = replaced(APAD, "AGENSI PENGANGKUTAN AWAM DARAT", _at("AGENSI PENGANGKUTAN AWAM DARAT (APAD)", 600, 190, 40))
    assert permit(with_apad)["fields"]["issuer_name"] == "AGENSI PENGANGKUTAN AWAM DARAT"
    # two different listed names as lines: the page does not say which
    both = APAD + [_at("LEMBAGA PELESENAN KENDERAAN PERDAGANGAN SABAH", 500, 240, 40)]
    assert "issuer_name" not in permit(both)["fields"]


def test_the_operator_is_a_company_and_never_the_holder_standing_under_its_heading():
    f = permit(PERMIT)["fields"]
    assert (f["operator_name"], f["operator_registration"]) == ("NORTHWIND RIDES SDN BHD", "202201099999")
    held = replaced([ln for ln in PERMIT if ln["text"] != "NORTHWIND RIDES SDN BHD (202201099999)"], "AHMAD BIN ALI",
                    _at("AHMAD BIN ALI", 730, 619))
    f = permit(held)["fields"]
    assert "operator_name" not in f and f["holder_name"] == "AHMAD BIN ALI"
    worded = replaced(PERMIT, "NORTHWIND RIDES SDN BHD (202201099999)", _at("NORTHWIND RIDES SDN BHD", 400, 500, 45))
    assert permit(worded)["fields"]["operator_name"] == "NORTHWIND RIDES SDN BHD"


def test_a_plate_with_a_stop_a_stroke_or_a_hyphen_about_it_is_still_read_with_the_whole_permit():
    for value in ("WXY 1234.", "WXY 1234 ,", "WXY1234 |", "WXY-1234"):
        f = apad("WXY 1234", _at(value, 730, 729))
        assert (f["plate_number"], f["id_number"], f["seating_capacity"], f["expiry_date"]) == \
            ("WXY1234", "800101145678", "4", "2024-10-12"), value
    assert permit(replaced(APAD, "WXY 1234", _at("DISAHKAN", 730, 729))) is None


def test_the_number_of_seats_is_read_with_its_note_cut_or_ending_with_a_stop():
    for value in ("4 (Termasuk Pemandu", "4 Termasuk Pemandu", "4 (Termasuk Pemandu).", "4 [Termasuk Pemandu]", "4."):
        assert apad("4 (Termasuk Pemandu)", _at(value, 730, 781))["seating_capacity"] == "4", value
    assert permit(replaced(PERMIT, "5", _at("5.", 730, 729)))["fields"]["seating_capacity"] == "5"
    for value in ("2/2023", "13/10/2023", "4+1", "4 (2/2023)"):
        assert apad("4 (Termasuk Pemandu)", _at(value, 730, 781)).get("seating_capacity") is None, value


def test_the_identity_number_is_read_with_a_stop_a_note_after_a_stroke_or_a_short_prefix():
    for value in ("800101-14-5678.", "800101-14-5678 / WARGANEGARA", "I/C 800101-14-5678", "800101 - 14 - 5678"):
        assert apad("800101-14-5678", _at(value, 730, 673))["id_number"] == "800101145678", value
    for value in ("TEL 601234567890", "RUJ: 202310130001", "800101-14-5678 / 2"):
        assert apad("800101-14-5678", _at(value, 730, 673)).get("id_number") is None, value


# --- after the independent check ----------------------------------------------------------------------
def test_a_workshop_or_insurer_page_headed_laporan_pemeriksaan_that_mentions_puspakom_is_no_inspection():
    workshop = cells(["NORTHWIND AUTO WORKSHOP SDN BHD", "LAPORAN PEMERIKSAAN", "Pemeriksaan pra-PUSPAKOM", ("No. Pendaftaran", "WXY1234"),
                      ("Buatan", "PERODUA"), ("Model", "MYVI 1.5"), ("Odometer", "86,412 KM"), ("Brek", "LULUS"), ("Tayar", "GAGAL")])
    insurer = cells(["NORTHWIND TAKAFUL BERHAD", "LAPORAN PEMERIKSAAN", ("No. Polisi", "P/23/000123"), ("No. Pendaftaran", "WXY1234"),
                     ("No. Casis", "PL1BH6STRJG032754"), ("No. Enjin", "S4PHVK6058"), ("Buatan", "PROTON"), ("Tahun Diperbuat", "2008"),
                     "Kenderaan lebih 15 tahun perlu laporan PUSPAKOM"])
    for lines in (workshop, insurer):
        assert not permits.is_inspection(lines) and permits.inspection_layout(lines) is None
        assert inspected(lines, 1400) is None
    # Puspakom's own short-headed form is still the report
    assert permits.inspection_layout(FORM_NUMBERED) == REPORT_CODE


def test_a_report_whose_heading_was_not_read_is_still_the_report_and_read_by_its_labels():
    headless = [ln for ln in REPORT if ln["text"] != "LAPORAN PEMERIKSAAN KENDERAAN"]
    assert len(headless) == len(REPORT) - 1
    assert permits.is_inspection(headless) and permits.inspection_layout(headless) == REPORT_CODE
    f = inspected(headless)["fields"]
    assert (f["make"], f["owner_name"], f["mileage_km"], f["result"], f["inspection_date"]) == \
        ("PROTON", "AHMAD BIN ALI", "86412", "LULUS", "2023-12-24")
    assert permits.inspection_layout(SLIP) == SLIP_CODE


def test_a_page_that_names_the_report_with_neither_validity_words_nor_berkala_is_not_the_slip():
    bare = [ln for ln in SLIP if ln["text"] not in ("SAH SEHINGGA/VALID UNTIL", "BERKALA-05-NOV-2024")]
    assert permits.inspection_layout(bare) == SLIP_CODE
    assert permits.inspection_layout(bare + [_at("Rujuk Laporan Pemeriksaan Kenderaan", 20, 495)]) is None


def test_a_stamp_far_right_of_a_lone_verdict_label_is_the_verdict():
    assert result(_at("KEPUTUSAN", 170, 1300), _at("LULUS", 1400, 1290, 60)) == "LULUS"
    assert result(_at("KEPUTUSAN PEMERIKSAAN", 170, 1300), _at("LULUS", 1500, 1280, 80)) == "LULUS"
    # an item's verdict to the right of its item is still no stamp
    assert result(_at("BREK", 170, 1300), _at("GAGAL", 1400, 1300)) is None


def test_the_verdict_in_english_first_after_result_or_with_a_note_after_the_dash():
    item = _at("BREK : GAGAL", 170, 1100)
    for text, verdict in (("KEPUTUSAN: PASS / LULUS", "LULUS"), ("KEPUTUSAN: FAIL (GAGAL)", "GAGAL"), ("RESULT: PASS", "PASS"),
                          ("INSPECTION RESULT : PASS", "PASS"), ("KEPUTUSAN: LULUS - SAH 6 BULAN", "LULUS")):
        assert result(item, _at(text, 170, 1300)) == verdict, text
    for text in ("KEPUTUSAN: PASS / GAGAL", "TEST RESULT: PASS", "KEPUTUSAN: LULUS - BERSYARAT", "KEPUTUSAN: LULUS - TIDAK",
                 "KEPUTUSAN: LULUS BERSYARAT"):
        assert result(item, _at(text, 170, 1300)) is None, text


def test_the_issuer_is_read_with_apad_or_malaysia_joined_by_a_comma_a_dash_or_in_the_other_order():
    for v in ("AGENSI PENGANGKUTAN AWAM DARAT, MALAYSIA", "AGENSI PENGANGKUTAN AWAM DARAT (APAD), MALAYSIA",
              "AGENSI PENGANGKUTAN AWAM DARAT MALAYSIA (APAD)", "AGENSI PENGANGKUTAN AWAM DARAT - APAD"):
        assert apad("AGENSI PENGANGKUTAN AWAM DARAT", _at(v, 600, 190, 40))["issuer_name"] == "AGENSI PENGANGKUTAN AWAM DARAT", v
    said = _at("AGENSI PENGANGKUTAN AWAM DARAT, MALAYSIA MENGELUARKAN PERMIT INI", 600, 190, 40)
    assert "issuer_name" not in apad("AGENSI PENGANGKUTAN AWAM DARAT", said)


def test_the_identity_number_is_read_after_no_k_p():
    for value in ("NO. K/P 800101-14-5678", "NO. MYKAD: 800101-14-5678"):
        assert apad("800101-14-5678", _at(value, 730, 673))["id_number"] == "800101145678", value
    for value in ("TEL 601234567890", "RUJ: 202310130001"):
        assert apad("800101-14-5678", _at(value, 730, 673)).get("id_number") is None, value


def test_the_operator_is_read_past_a_stop_after_its_number_and_with_bhd_misread():
    for value, pair in (("NORTHWIND RIDES SDN BHD (202201099999).", ("NORTHWIND RIDES SDN BHD", "202201099999")),
                        ("NORTHWIND RIDES SDN BHD (202201099999) ,", ("NORTHWIND RIDES SDN BHD", "202201099999")),
                        ("NORTHWIND RIDES SDN BHO", ("NORTHWIND RIDES SDN BHO", None))):
        f = permit(replaced(PERMIT, "NORTHWIND RIDES SDN BHD (202201099999)", _at(value, 400, 500, 45)))["fields"]
        assert (f["operator_name"], f["operator_registration"]) == pair, value


def test_the_number_of_seats_is_read_with_a_word_after_its_note():
    for value in ("4 (Termasuk Pemandu) orang", "4 (Termasuk Pemandu) penumpang"):
        assert apad("4 (Termasuk Pemandu)", _at(value, 730, 781))["seating_capacity"] == "4", value
    assert apad("4 (Termasuk Pemandu)", _at("4 (Termasuk Pemandu) 2023", 730, 781)).get("seating_capacity") is None


# --- the owner's papers that lost a value, and the second check ---------------------------------------
def test_a_stamp_right_of_and_a_little_under_a_lone_keputusan_label_is_the_verdict_and_never_the_legend():
    # the shape of a real report: KEPUTUSAN alone on its row, the verdict alone further right and about two lines lower
    # with other print far to its left on that row, and a legend further down with its key lines
    legend = [_at("L  LULUS", 170, 1520), _at("__________", 330, 1520), _at("G  GAGAL", 170, 1560), _at("__________", 330, 1560)]
    for verdict, h in (("PASSED", 24), ("FAILED", 24), ("PASSED", 60), ("GAGAL", 80)):
        assert result(_at("KEPUTUSAN", 951, 1300), _at("TANDATANGAN PEGAWAI", 170, 1345),
                      _at(verdict, 1394, 1345, h), *legend) == verdict, (verdict, h)
    # the legend alone under the label gives nothing
    assert result(_at("KEPUTUSAN", 951, 1300), _at("TANDATANGAN PEGAWAI", 170, 1345), *legend) is None
    # an item table under a KEPUTUSAN column still gives no item's verdict
    table = [_at("PERKARA", 170, 1100), _at("KEPUTUSAN", 900, 1100), _at("BREK", 170, 1140), _at("LULUS", 900, 1140),
             _at("TAYAR", 170, 1180), _at("GAGAL", 900, 1180)]
    assert result(*table) is None


def test_a_short_headed_form_whose_centre_line_carries_a_code_or_an_insurance_note_is_still_the_report():
    for centre in ("J01 PUSPAKOM SHAH ALAM", "B05 PUSPAKOM SHAH ALAM", "PUSAT PEMERIKSAAN PUSPAKOM SHAH ALAM",
                   "Pusat Pemeriksaan Puspakom Shah Alam"):
        lines = replaced(FORM_NUMBERED, "PUSPAKOM SHAH ALAM", _at(centre, 170, 200))
        assert permits.is_inspection(lines) and permits.inspection_layout(lines) == REPORT_CODE, centre
        f = inspected(lines)["fields"]
        assert (f["make"], f["year_made"], f["mileage_km"], f["result"]) == ("PROTON", "2017", "123456", "LULUS"), centre
    noted = FORM_NUMBERED + [_at("Sila bawa salinan polisi insurans semasa", 170, 1100)]
    assert permits.is_inspection(noted) and permits.inspection_layout(noted) == REPORT_CODE
    assert inspected(noted)["fields"]["make"] == "PROTON"


def test_a_verdict_with_a_count_or_not_applicable_after_the_dash_is_read():
    item = _at("BREK : GAGAL", 170, 1100)
    for text, verdict in (("KEPUTUSAN: GAGAL - 3 ITEM", "GAGAL"), ("KEPUTUSAN: LULUS - TIDAK BERKENAAN", "LULUS")):
        assert result(item, _at(text, 170, 1300)) == verdict, text
    assert result(item, _at("KEPUTUSAN: LULUS - TIDAK", 170, 1300)) is None


def test_bho_alone_is_no_company_and_a_semicolon_after_the_operator_s_number_is_passed_over():
    f = permit(replaced(PERMIT, "NORTHWIND RIDES SDN BHD (202201099999)", _at("NORTHWIND RIDES SDN BHD (202201099999);", 400, 500, 45)))["fields"]
    assert (f["operator_name"], f["operator_registration"]) == ("NORTHWIND RIDES SDN BHD", "202201099999")
    f = permit(replaced(PERMIT, "NORTHWIND RIDES SDN BHD (202201099999)", _at("BHO TRAVEL", 400, 500, 45)))["fields"]
    assert f.get("operator_name") is None


def test_the_issuer_is_given_in_its_one_spelling_whatever_the_case_or_a_lost_space():
    for v in ("Agensi Pengangkutan Awam Darat", "AGENSI PENGANGKUTANAWAM DARAT", "agensi pengangkutan awam darat (APAD)"):
        assert apad("AGENSI PENGANGKUTAN AWAM DARAT", _at(v, 600, 190, 40))["issuer_name"] == "AGENSI PENGANGKUTAN AWAM DARAT", v
    assert apad("AGENSI PENGANGKUTAN AWAM DARAT", _at("Land Public Transport Agency", 600, 190, 40))["issuer_name"] == \
        "LAND PUBLIC TRANSPORT AGENCY"
    sabah = _at("Lembaga Pelesenan Kenderaan Perdagangan Sabah", 500, 190, 40)
    assert apad("AGENSI PENGANGKUTAN AWAM DARAT", sabah)["issuer_name"] == "LEMBAGA PELESENAN KENDERAAN PERDAGANGAN SABAH"


def test_a_lone_verdict_label_s_stamp_read_into_one_line_with_another_cell_of_its_row_is_the_verdict():
    # KEPUTUSAN alone at the right column's labels; the verdict ~440 px right of it and ~45 px lower, read into one
    # line with the cell before it on its row; the legend further down is never taken
    legend = (_at("A LULUS", 951, 1500), _at("A GAGAL", 951, 1540))
    assert result(_at("KEPUTUSAN", 951, 1300), _at("24-DEC-2023 LULUS", 1250, 1345), *legend) == "LULUS"
    assert result(_at("KEPUTUSAN", 951, 1300), _at("BERKALA GAGAL", 1298, 1345), *legend) == "GAGAL"
    # the legend, an item's verdict after a colon or a legend's key in reach are still no verdict
    assert result(_at("KEPUTUSAN", 951, 1300), *legend) is None
    assert result(_at("KEPUTUSAN", 951, 1300), _at("BREK : GAGAL", 1250, 1345)) is None
    assert result(_at("KEPUTUSAN", 951, 1300), _at("L = LULUS", 1322, 1345)) is None
    # a line with two verdict words, or out of reach further down, says nothing
    assert result(_at("KEPUTUSAN", 951, 1300), _at("LULUS GAGAL", 1394, 1345)) is None
    assert result(_at("KEPUTUSAN", 951, 1300), _at("24-DEC-2023 LULUS", 1250, 1400)) is None
