"""The papers a ride operator collects from its drivers: the fields added to the readers by position
(the older registration card's seats and the financier's claim, the ownership certificate as the
MyJPJ app shows it, the permit in APAD's own wording, the odometer on an inspection report, the
owner on the app's road tax screen, the vehicle's details on an insurance schedule) and the kinds
added to the catalogue. Every paper here is made up."""
from datetime import date

import pytest

from app import doctypes, engine, extract, insurance, permits, roadtax, vehicle
from tests.test_extract import CERTIFICATE, PERMIT, _at, _schedule, extract_image
from tests.test_extract import fake_model  # noqa: F401 - a fixture
from tests.test_layouts import DETAILS, REPORT, _tall, evoc, old_card
from tests.test_naming import cells, page


def card(lines, w=1920, h=2560):
    return {"page": 1, "width": w, "height": h, "lines": lines, "text": "\n".join(ln["text"] for ln in lines)}


def read_card(lines):
    return extract.FORMS["vehicle_registration"]([card(lines)])


# --- the registration card before today's certificate ---------------------------------------------
def test_the_older_card_is_read_whole_with_its_seats_and_the_financier_s_claim():
    out = read_card(old_card())
    f = out["fields"]
    assert (f["plate_number"], f["owner_name"], f["owner_id_number"]) == ("BKV8821", "SITI BINTI OMAR", "850505015432")
    assert f["owner_address"] == "NO. 4 LORONG KENANGA, 81200 JOHOR BAHRU JOHOR"
    assert (f["engine_number"], f["chassis_number"], f["make"], f["model"]) == ("4G15P123456", "PL1C22SNL8B123456", "PROTON", "SAGA 1.3")
    assert (f["engine_capacity_cc"], f["fuel_type"], f["colour"], f["usage_class"]) == ("1332", "PETROL", "PERAK", "PERSENDIRIAN")
    assert (f["body_type"], f["year_made"], f["registration_date"], f["owner_status"]) == ("MOTOKAR", "2008", "2008-07-21", "PERSENDIRIAN")
    assert (f["certificate_serial"], f["seating_capacity"], f["ownership_claim"]) == ("7654321", "5", "NORTHWIND BANK BERHAD")
    # what stands at the right (the weights) and under the office's line is no value of the vehicle's
    assert f["weights"] is None and f["registration_conditions"] is None and f["origin_status"] is None
    assert out["extra"] == {"ownership_claim_part_read": True, "ownership_claim_cancelled": False}


def test_the_seats_are_a_number_beside_the_second_line_of_their_label_or_nothing():
    assert read_card(old_card(seats="7"))["fields"]["seating_capacity"] == "7"
    assert read_card(old_card(seats="5 ORANG"))["fields"]["seating_capacity"] == "5"
    assert read_card(old_card(seats=None))["fields"]["seating_capacity"] is None  # never the next row's words
    assert read_card(old_card(seats="LIMA"))["fields"]["seating_capacity"] is None
    # today's certificate prints no seats and no claim, and says nothing of either
    out = extract.FORMS["vehicle_registration"]([page(cells(CERTIFICATE))])
    assert out["fields"]["seating_capacity"] is None and out["fields"]["ownership_claim"] is None and out["extra"] == {}


def test_a_claim_names_its_financier_only_while_it_stands():
    def claim(**how):
        out = read_card(old_card(**how))
        return out["fields"]["ownership_claim"], out["extra"].get("ownership_claim_cancelled")

    assert claim() == ("NORTHWIND BANK BERHAD", False)
    # the claim and its number read as one line
    assert claim(claim=("HAKMILIK DITUNTUT OLEH: NORTHWIND BANK BERHAD NO SIRI: B12/123456/21",)) == ("NORTHWIND BANK BERHAD", False)
    # the office's stamp laid across the claim's row cancels it, whatever can still be read of the name under it
    assert claim(stamp=_tall("BATAL MELALUI SISTEM FIS", 420, 1706, 56)) == (None, True)
    assert claim(claim=("HAKMILIK DITUNTUT",), stamp=_tall("DIBATALKAN:123456789", 300, 1704, 50)) == (None, True)
    # the stamp read into the line it lies over, a letter of it misread
    assert claim(claim=("HAKMILIK DITUNTUT OLEH :NORTHWBATA LIKAN", "NO SIRI :123456789A1234")) == (None, True)
    assert claim(claim=("HAKMILIK DITUNTUT OLEH :NORTHWIND BANK BERHAD BATAL MELALUI SISTEM FIS",)) == (None, True)
    # the stamp alone, the entry under it unread: one that names the financiers' system can only be a claim's
    assert claim(claim=None, stamp=_tall("BATAL MELALUI:SISTEM FIS", 223, 1727)) == (None, True)
    # a card that shows no claim says nothing about one
    assert claim(claim=None) == (None, None) and claim(claim=None, stamp=_tall("DIBATALKAN:123456789", 300, 1704, 50)) == (None, None)


def test_the_last_claim_is_the_one_that_counts_and_a_name_is_not_a_stamp():
    def claim(**how):
        out = read_card(old_card(**how))
        return out["fields"]["ownership_claim"], out["extra"].get("ownership_claim_cancelled")

    # an earlier claim was cancelled (the stamp lies over its row) and a later one stands
    earlier = dict(earlier="HAKMILIK DITUNTUT OLEH :DELTA CREDIT BERHAD", stamp=_tall("BATAL MELALUI SISTEM FIS", 420, 1650, 50))
    assert claim(**earlier) == ("NORTHWIND BANK BERHAD", False)
    # the same stamp over the later row cancels the claim that counts
    assert claim(earlier="HAKMILIK DITUNTUT OLEH :DELTA CREDIT BERHAD", stamp=_tall("BATAL MELALUI SISTEM FIS", 420, 1706, 56)) == (None, True)
    # a financier whose name holds the stamp's letters across two words is a name
    assert claim(claim=("HAKMILIK DITUNTUT OLEH :KOPERASI SAHABAT ALAM BERHAD", "NO SIRI :123456789A1234")) == \
        ("KOPERASI SAHABAT ALAM BERHAD", False)
    # what stands after the colon is a name in capitals, or nothing: not the serial, not a lone mark
    assert claim(claim=("HAKMILIK DITUNTUT OLEH :", "NO SIRI :123456789A1234")) == (None, False)
    assert claim(claim=("HAKMILIK DITUNTUT OLEH :12345678",)) == (None, False)
    assert claim(claim=("HAKMILIK DITUNTUT OLEH NORTHWIND BANK BERHAD",)) == (None, False)  # no colon: the words before it were misread


def test_the_older_card_through_extraction_gives_numbers_and_backs_no_true_or_false_with_a_line(fake_model):  # noqa: F811
    p = card(old_card())
    out = extract.run([p], [engine.layout_columns(p["lines"])], "auto")
    assert (out["document_type"], out["read_by"], out["model_calls"]) == ("vehicle_registration", "labels", 0)
    f = out["fields"]
    assert (f["seating_capacity"], f["year_made"], f["engine_capacity_cc"]) == (5, 2008, 1332)
    assert f["ownership_claim"] == "NORTHWIND BANK BERHAD" and f["ownership_claim_cancelled"] is False
    assert out["evidence"]["ownership_claim"] == "high" and out["sources"]["ownership_claim"]["page"] == 1
    # a true or false is worked out, not printed: it is not looked up on the page (a "1" stands on most pages)
    assert "ownership_claim_cancelled" not in out["sources"] and out["evidence"]["ownership_claim_cancelled"] == "unverified"
    assert out["not_found_in_text"] == [] and out["checks_passed"] is True
    stamped = card(old_card(stamp=_tall("BATAL MELALUI SISTEM FIS", 420, 1706, 56)))
    out = extract.run([stamped], [engine.layout_columns(stamped["lines"])], "vehicle_registration")
    assert out["fields"]["ownership_claim"] is None and out["fields"]["ownership_claim_cancelled"] is True


def test_a_flag_a_reader_works_out_is_never_given_a_place_on_the_page(fake_model):  # noqa: F811
    pages = [{"page": 1, "width": 1800, "height": 1200, "lines": PERMIT, "text": "\n".join(ln["text"] for ln in PERMIT)}]
    out = extract.run(pages, [pages[0]["text"]], "auto")
    assert out["fields"]["expired"] is True  # the made-up permit ran out in 2024
    assert "expired" not in out["sources"] and out["evidence"]["expired"] == "unverified"
    assert out["sources"]["plate_number"]["page"] == 1 and out["evidence"]["plate_number"] == "high"


# --- the ownership certificate as the MyJPJ app shows it -------------------------------------------
def test_the_app_s_certificate_gives_the_chassis_and_the_engine_number_each_its_own_field():
    for lines in (evoc(), evoc(("SIJIL PEMILIKAN KENDERAAN",)), evoc(("SIJIL PEMILIKAN KENDERAAN", "VEHICLE OWNERSHIP CERTIFICATE"))):
        assert vehicle.is_certificate(lines)
        f = vehicle.parse([card(lines, 1600, 1000)])["fields"]
        assert (f["chassis_number"], f["engine_number"]) == ("PM2B301S009912345", "1NR7654321")
        assert (f["plate_number"], f["owner_id_number"], f["owner_name"]) == ("WXY1234", "800101145678", "AHMAD BIN ALI")
        assert f["owner_address"] == "NO 12 JALAN MERANTI 3, TAMAN MERANTI, 43000 KAJANG, SELANGOR, MALAYSIA"
        assert (f["make"], f["model"], f["engine_capacity_cc"], f["fuel_type"]) == ("PERODUA", "MYVI 1.5 AV", "1499", "PETROL")
        assert (f["origin_status"], f["usage_class"]) == ("PEMASANGAN TEMPATAN", "PERSENDIRIAN-MOTOKAR INDIVIDU")
        assert (f["body_type"], f["year_made"], f["registration_date"]) == ("MOTOKAR", "2024", "2024-03-05")
        assert f["colour"] is None and f["weights"] is None and f["registration_conditions"] is None  # the app prints none
    # a paper that only speaks of the certificate in English is not it
    for title in ("MOTOR VEHICLE OWNERSHIP CERTIFICATE", "Certificate of Ownership", "Vehicle Ownership Certificate No. : 12"):
        assert not vehicle.is_certificate(evoc((title,))), title


def test_the_app_s_certificate_is_read_on_auto_without_the_model_either_way_up(fake_model):  # noqa: F811
    answers, prompts = fake_model
    for lines in (evoc(), [{**ln, "box": [[1600 - x, 1000 - y] for x, y in ln["box"]]} for ln in evoc()]):
        p = card(lines, 1600, 1000)
        out = extract.run([p], [engine.layout_columns(p["lines"])], "auto")
        assert (out["document_type"], out["read_by"], out["model_calls"]) == ("vehicle_registration", "labels", 0)
        assert (out["fields"]["chassis_number"], out["fields"]["engine_number"]) == ("PM2B301S009912345", "1NR7654321")
        assert (out["fields"]["engine_capacity_cc"], out["fields"]["year_made"]) == (1499, 2024) and out["checks_passed"] is True
    assert prompts == []
    # label and value read as one line: the two numbers are still set apart at the stroke
    f = vehicle.parse([card(evoc(one_line=True), 1600, 1000)])["fields"]
    assert (f["chassis_number"], f["engine_number"], f["plate_number"]) == ("PM2B301S009912345", "1NR7654321", "WXY1234")


# --- the e-hailing vehicle permit in APAD's own wording --------------------------------------------
APAD = [_at("PERMIT KENDERAAN E-HAILING", 600, 70, 50), _at("AGENSI PENGANGKUTAN AWAM DARAT", 600, 190, 40),
        _at("Nama Pemilik Kenderaan", 110, 620), _at("AHMAD BIN ALI", 730, 620), _at("Nombor MyKad/Identiti", 110, 673),
        _at("800101-14-5678", 730, 673), _at("Nombor Pendaftaran Kenderaan", 110, 729), _at("WXY 1234", 730, 729),
        _at("Bilangan Tempat Duduk", 110, 781), _at("4 (Termasuk Pemandu)", 730, 781), _at("Jenis Kenderaan", 110, 836),
        _at("PERSENDIRIAN", 730, 836), _at("Tarikh Mula Kuatkuasa Permit", 110, 890), _at("13/10/2023", 730, 890),
        _at("Tarikh Sahlaku Permit Sehingga", 110, 944), _at("12/10/2024", 730, 944)]


def test_the_permit_is_read_in_the_agency_s_own_wording_with_its_dates_in_numbers():
    assert permits.is_permit(APAD)
    out = permits.evp([{"page": 1, "width": 1800, "lines": APAD}], today=date(2024, 1, 1))
    f = out["fields"]
    assert (f["permit_type"], f["holder_name"], f["id_number"], f["plate_number"]) == ("EVP", "AHMAD BIN ALI", "800101145678", "WXY1234")
    assert (f["seating_capacity"], f["vehicle_type"]) == ("4", "PERSENDIRIAN")
    assert (f["issue_date"], f["expiry_date"]) == ("2023-10-13", "2024-10-12") and out["extra"] == {"expired": False}
    assert f["issuer_name"] == "AGENSI PENGANGKUTAN AWAM DARAT"
    assert permits.evp([{"page": 1, "width": 1800, "lines": APAD}], today=date(2024, 10, 13))["extra"] == {"expired": True}
    # the operator's copy says who issued it too; a permit whose header is cut off says nothing
    assert permits.evp([{"page": 1, "width": 1800, "lines": PERMIT}])["fields"]["issuer_name"] == "AGENSI PENGANGKUTAN AWAM DARAT"
    headless = [ln for ln in APAD if "AGENSI" not in ln["text"]]
    assert "issuer_name" not in permits.evp([{"page": 1, "width": 1800, "lines": headless}])["fields"]
    board = [ln if "AGENSI" not in ln["text"] else _at("LEMBAGA PELESENAN KENDERAAN PERDAGANGAN SABAH", 500, 190, 40) for ln in APAD]
    assert permits.evp([{"page": 1, "width": 1800, "lines": board}])["fields"]["issuer_name"] == \
        "LEMBAGA PELESENAN KENDERAAN PERDAGANGAN SABAH"


def test_a_date_in_numbers_is_read_whatever_its_month_and_a_month_in_letters_as_before():
    assert [permits._date(t) for t in ("13/10/2023", "01-01-2024", "5.9.2025", "30/06/2024")] == \
        ["2023-10-13", "2024-01-01", "2025-09-05", "2024-06-30"]
    assert [permits._date(t) for t in ("13-Oct-2023", "28-0CT-2028", "05-NOV-2024", "24 DEC 2023")] == \
        ["2023-10-13", "2028-10-28", "2024-11-05", "2023-12-24"]
    assert permits._date("31/02/2024") is None and permits._date("12/13/2024") is None and permits._date("no date") is None


# --- the inspection report's odometer, the app's road tax screen ----------------------------------
def test_the_report_gives_the_odometer_as_a_number_of_kilometres():
    def km(text):
        lines = [ln if ln["text"] != "86,412 KM" else _at(text, 457, 788) for ln in REPORT] if text else \
            [ln for ln in REPORT if ln["text"] != "86,412 KM"]
        return permits.inspection([{"page": 1, "width": 1920, "lines": lines}])["fields"].get("mileage_km")

    assert [km(t) for t in ("86,412 KM", "86412", "86 412 km", "9 KM", "1,286,412 KM")] == ["86412", "86412", "86412", "9", "1286412"]
    assert km(None) is None and km("TIDAK BERFUNGSI") is None and km("86,412.5") is None  # a label with words after it is no reading
    f = permits.inspection([{"page": 1, "width": 1920, "lines": REPORT}])["fields"]
    assert (f["plate_number"], f["chassis_number"], f["inspection_date"], f["result"]) == ("WXY1234", "PL1BH6STRJG032754", "2023-12-24", "LULUS")


def test_the_app_s_road_tax_screen_gives_the_owner_and_the_licence_s_own_dates():
    out = roadtax.parse([page(cells(DETAILS))], today=date(2026, 1, 1))
    f = out["fields"]
    # two pairs of dates stand on the screen: the insurance's first, the licence's own last
    assert (f["plate_number"], f["period_start"], f["expiry_date"]) == ("WXY1234", "2025-11-21", "2026-11-20")
    assert f["owner_name"] == "AHMAD BIN ALI" and out["extra"] == {"expired": False} and out["checks"] == []
    # "Nama" stands on many a paper: it is the owner only on the screen that shows the licence's dates
    lone = cells(["LESEN KENDERAAN MOTOR", ("Nama", "AHMAD BIN ALI"), "WXY1234"])
    assert "owner_name" not in roadtax.parse([page(lone)])["fields"]
    # a name is two words in capitals standing alone beside the label; two of them, or none, give nothing
    assert "owner_name" not in roadtax.parse([page(cells([d if d != ("Nama", "AHMAD BIN ALI") else ("Nama", "-") for d in DETAILS]))])["fields"]


# --- the vehicle's details on an insurance schedule -------------------------------------------------
def schedule(*more):
    pages = _schedule()
    pages[0]["lines"] = pages[0]["lines"] + [_at(t, x, y) for t, x, y in more]
    pages[0]["text"] = "\n".join(ln["text"] for ln in pages[0]["lines"])
    return pages


BESIDE = [("Year of Manufacture / Tahun Dibuat", 60, 580), ("2021", 500, 580), ("Cubic Capacity / Keupayaan Enjin (CC)", 60, 610),
          ("1496", 500, 610), ("Seating Capacity / Muatan Tempat Duduk", 60, 640), ("5", 500, 640),
          ("Hire Purchase Owner / Pemunya Sewa Beli", 60, 670), ("NORTHWIND BANK BERHAD", 500, 670)]
UNDER = [("Year of Manufacture", 60, 580), ("Cubic Capacity", 300, 580), ("Seating Capacity", 500, 580),
         ("2021", 60, 610), ("1496 cc", 300, 610), ("5 (including driver)", 500, 610),
         ("Hire Purchase / Sewa Beli", 60, 660), ("NORTHWIND CREDIT (M) BERHAD", 60, 690)]


def vehicle_fields(*more):
    f = insurance.parse(schedule(*more))["fields"]
    return tuple(f.get(k) for k in ("year_made", "engine_capacity_cc", "seating_capacity", "financier_name"))


def test_the_schedule_gives_the_year_the_engine_the_seats_and_the_financier():
    assert vehicle_fields() == (None, None, None, None)  # a schedule that prints none of them
    assert vehicle_fields(*BESIDE) == ("2021", "1496", "5", "NORTHWIND BANK BERHAD")
    assert vehicle_fields(*UNDER) == ("2021", "1496", "5", "NORTHWIND CREDIT (M) BERHAD")
    # label and value on one line, with the colon the print gives it
    one_line = [("Year of Manufacture : 2021", 60, 580), ("Cubic Capacity : 1,496 CC", 60, 610), ("Seating Capacity : 5 Persons", 60, 640),
                ("Hire Purchase Owner : NORTHWIND BANK BERHAD", 60, 670)]
    assert vehicle_fields(*one_line) == ("2021", "1496", "5", "NORTHWIND BANK BERHAD")
    # the rest of the schedule is read as before
    f = insurance.parse(schedule(*BESIDE))["fields"]
    assert (f["policy_number"], f["plate_number"], f["total_payable"]) == ("JVE4495625", "WXY1234", "634.86")


def test_a_value_that_does_not_have_its_shape_is_left_out():
    def with_values(year="2021", cc="1496", seats="5", owner="NORTHWIND BANK BERHAD"):
        rows = list(BESIDE)
        for n, value in ((1, year), (3, cc), (5, seats), (7, owner)):
            rows[n] = (value, rows[n][1], rows[n][2]) if value else None
        return vehicle_fields(*[r for r in rows if r])

    assert with_values(year="1921") == (None, "1496", "5", "NORTHWIND BANK BERHAD")  # no car on the road was made then
    assert with_values(year="2099")[0] is None and with_values(cc="12")[1] is None and with_values(seats="250")[2] is None
    # a financier is a lender by its name; "N/A" and "NIL" say there is none; a heading or a code is no name
    assert [with_values(owner=o)[3] for o in ("N/A", "NIL", "TIADA", "-", "DESCRIPTION OF VEHICLE", "89, 87 (AGREED VALUE)", None)] == \
        [None] * 7
    assert with_values(owner="KOPERASI NORTHWIND BERHAD")[3] == "KOPERASI NORTHWIND BERHAD"
    # the engineering firm that is insured is not the engine's size
    assert vehicle_fields(("NORTHWIND ENGINEERING SDN BHD 2021", 60, 580)) == (None, None, None, None)


def test_two_places_that_disagree_give_nothing():
    # a value beside the label and another under it: which one the label means cannot be told
    clash = [("Year of Manufacture", 60, 580), ("2021", 500, 580), ("2019", 60, 610)]
    assert vehicle_fields(*clash)[0] is None
    assert vehicle_fields(("Year of Manufacture", 60, 580), ("2021", 500, 580), ("2021", 60, 610))[0] == "2021"


def test_the_schedule_s_new_fields_reach_the_answer_as_numbers(fake_model):  # noqa: F811
    pages = schedule(*BESIDE)
    out = extract.run(pages, [pages[0]["text"]], "auto")
    assert (out["document_type"], out["read_by"], out["model_calls"]) == ("motor_insurance", "labels", 0)
    f = out["fields"]
    assert (f["year_made"], f["engine_capacity_cc"], f["seating_capacity"], f["financier_name"]) == (2021, 1496, 5, "NORTHWIND BANK BERHAD")
    assert out["evidence"]["financier_name"] == "high" and out["checks_passed"] is True and out["not_found_in_text"] == []


# --- what the model gives, held against the page ---------------------------------------------------
NOTE = ["NORTHWIND GENERAL INSURANCE BERHAD", "MOTOR COVER NOTE", "Insured : AHMAD BIN ALI", "Address : 5 JALAN MERANTI 3, 43000 KAJANG",
        "Vehicle No : WXY 1234", "Chassis No : PM2B301S009912345", "Make/Model : PERODUA MYVI 1.5",
        "Period : 01/01/2024 to 31/12/2024", "Stamp Duty 10.00"]
GIVEN = {"insurer_name": "Northwind General Insurance Berhad", "insured_name": "AHMAD BIN ALI", "plate_number": "WXY 1234",
         "chassis_number": "PM2B301S009912345", "seating_capacity": 5, "year_made": 2024, "stamp_duty": 10, "ncd_percent": 7}


def typed_page(lines):
    """A page as a file gives its own text: no line has a place."""
    return [{"page": 1, "lines": [], "text": "\n".join(lines)}]


def test_a_small_number_the_model_gives_has_a_place_only_where_the_page_says_what_it_is():
    """A 5 stands in the address and a 2 in the chassis number; every date of the year holds the year."""
    for pages in ([page(cells(NOTE))], typed_page(NOTE)):
        missing, sources = extract.ground(dict(GIVEN), None, pages)
        assert missing == ["ncd_percent"]  # no 7 on the page at all: made up
        assert set(sources) == {"insurer_name", "insured_name", "plate_number", "chassis_number", "stamp_duty"}  # 10.00 is an amount
    said = NOTE + ["Seating Capacity : 5", "Year of Manufacture 2024", "NCD 7 %"]
    missing, sources = extract.ground(dict(GIVEN), None, [page(cells(said))])
    assert missing == [] and set(sources) == set(GIVEN)
    assert sources["seating_capacity"]["box"] == cells(said)[len(NOTE)]["box"]  # its own line, not the address
    # a label in the page's other language, a number in brackets, a count before its word
    for line in ("TEMPAT DUDUK 5", "No. of Passengers (5)", "5 seats including the driver", "Muatan Penumpang : 5 orang"):
        assert "seating_capacity" in extract.ground({"seating_capacity": 5}, None, typed_page(NOTE + [line]))[1], line
    for line in ("5", "Seats as per 05/01/2024", "Seat 5A", "Seat no. 1.5", "RM5"):
        assert extract.ground({"seating_capacity": 5}, None, typed_page(NOTE[:4] + [line])) == ([], {}), line  # the address holds one
    # an amount that happens to lie among the years is an amount, with its decimals or without
    for line in ("Total RM 2,000.00", "Jumlah 2000.00", "Total RM 2,000", "Sum Insured 2000"):
        assert "sum_insured" in extract.ground({"sum_insured": 2000.0}, None, typed_page([line]))[1], line
    assert extract.ground({"sum_insured": 2000.0}, None, typed_page(["Period 01/01/2000 to 31/12/2000"])) == ([], {})
    # a value a reader of the form took from its place is where the page first holds it, as before
    assert set(extract.ground(dict(GIVEN, ncd_percent=None), None, [page(cells(NOTE))], placed=True)[1]) >= {"seating_capacity", "year_made"}


def _placed_on(fields, lines, **kw):
    """The line of `lines` each field of `fields` is given a place on, by its text."""
    at = cells(lines)
    _, sources = extract.ground(fields, None, [page(at)], **kw)
    return {k: next(ln["text"] for ln in at if ln["box"] == s["box"]) for k, s in sources.items()}


def test_a_time_is_not_an_amount_that_shows_a_small_number():
    assert _placed_on({"seating_capacity": 5}, ["Office hours 8:00am - 5:00pm", "Seating Capacity: 5"]) \
        == {"seating_capacity": "Seating Capacity: 5"}
    assert _placed_on({"seating_capacity": 5}, ["Office hours 8:00am - 5:00pm"]) == {}
    assert _placed_on({"stamp_duty": 5}, ["Counter 5-00", "Stamp Duty 5.00"]) == {"stamp_duty": "Stamp Duty 5.00"}


def test_a_fee_of_the_same_figure_does_not_show_a_count_or_a_percent():
    assert _placed_on({"seating_capacity": 5}, ["Stamp Duty 5.00", "Seating Capacity: 5"]) \
        == {"seating_capacity": "Seating Capacity: 5"}
    assert _placed_on({"ncd_percent": 25}, ["Service Tax 25.00", "NCD: 25%"]) == {"ncd_percent": "NCD: 25%"}
    assert _placed_on({"ncd_percent": 25}, ["Service Tax 25.00"]) == {}
    # a count printed as an amount on its own line still counts, and so does any other field's amount
    assert _placed_on({"ncd_percent": 25}, ["NCD 25.00 %"]) == {"ncd_percent": "NCD 25.00 %"}
    assert _placed_on({"stamp_duty": 10}, ["Stamp Duty 10.00"]) == {"stamp_duty": "Stamp Duty 10.00"}


def test_a_year_in_a_date_written_with_a_months_name_is_not_the_year_made():
    for date_line in ("Date of Registration 12 MAR 2019", "Tarikh Daftar 1 Januari 2019", "Issued: Mar. 2019"):
        assert _placed_on({"year_made": 2019}, [date_line, "Year of Manufacture: 2018"]) == {}, date_line
    assert _placed_on({"year_made": 2019}, ["Date of Registration 12 MAR 2019", "Year of Manufacture: 2019"]) \
        == {"year_made": "Year of Manufacture: 2019"}
    assert _placed_on({"year_made": 2019}, ["Tahun Dibuat: MAC 2019"]) == {"year_made": "Tahun Dibuat: MAC 2019"}
    assert _placed_on({"sum_insured": 2000}, ["Sum Insured 2000"]) == {"sum_insured": "Sum Insured 2000"}


def test_another_fields_label_does_not_name_a_count():
    assert _placed_on({"seating_capacity": 5}, ["Engine Capacity: 5 L", "Seating Capacity: 7"]) == {}
    assert _placed_on({"year_made": 2}, ["Made in: 2 plants"]) == {}
    assert _placed_on({"ncd_percent": 25}, ["Discount Percent 25"]) == {}
    assert _placed_on({"seating_capacity": 5}, ["Engine Capacity: 5 L", "Seating Capacity: 5"]) \
        == {"seating_capacity": "Seating Capacity: 5"}
    assert _placed_on({"guests": 2}, ["Guests: 2"]) == {"guests": "Guests: 2"}


def test_short_or_empty_text_is_not_its_own_proof():
    assert _placed_on({"seats": "5"}, ["No 5 Jalan Mawar", "Seats: 5"]) == {"seats": "Seats: 5"}
    assert _placed_on({"x": "-"}, ["Lot 5, Taman Seri", "Other"]) == {}
    assert _placed_on({"cls": "B2"}, ["Ref AB2X9", "Class: B2"]) == {"cls": "Class: B2"}
    assert _placed_on({"insured_name": "AHMAD BIN ALI"}, ["Insured : AHMAD BIN ALI"]) == {"insured_name": "Insured : AHMAD BIN ALI"}


def test_a_figure_with_a_leading_zero_is_placed_as_text():
    assert _placed_on({"owner_id_number": "050505015432"}, ["No. K/P : 050505015432"]) \
        == {"owner_id_number": "No. K/P : 050505015432"}
    assert _placed_on({"postcode": "01000"}, ["Poskod : 01000"]) == {"postcode": "Poskod : 01000"}
    assert _placed_on({"phone": "0123456789"}, ["Tel : 0123456789"]) == {"phone": "Tel : 0123456789"}
    assert _placed_on({"account_number": "0012345678"}, ["Account No 0012345678"]) \
        == {"account_number": "Account No 0012345678"}
    assert _placed_on({"seating_capacity": "05"}, ["No 05 Jalan Mawar", "Seating Capacity : 05"]) \
        == {"seating_capacity": "Seating Capacity : 05"}
    assert _placed_on({"seating_capacity": "05"}, ["No 05 Jalan Mawar"]) == {}
    # without a leading zero a figure is still a number: a seat count is not in an address
    assert _placed_on({"seating_capacity": "5"}, ["No 5 Jalan Mawar"]) == {}


def test_a_year_in_other_dates_with_a_months_name_is_not_the_year_made():
    for date_line in ("Date 12-MAR-2019", "Date 12/MAR/2019", "Issued 2019-MAR-12", "Issued March 12, 2019",
                      "Tarikh 12 Mac, 2019"):
        assert _placed_on({"year_made": 2019}, [date_line, "Year of Manufacture: 2018"]) == {}, date_line
    assert _placed_on({"year_made": 2019}, ["Date 12-MAR-2019", "Year of Manufacture: 2019"]) \
        == {"year_made": "Year of Manufacture: 2019"}
    # a word that only starts like a month is no date
    assert _placed_on({"model_year": 2019}, ["Model Year 2019 Mark II"]) == {"model_year": "Model Year 2019 Mark II"}


def test_a_fee_of_the_same_figure_does_not_show_any_count():
    assert _placed_on({"seats": 5}, ["Stamp Duty 5.00", "Seats: 5"]) == {"seats": "Seats: 5"}
    assert _placed_on({"passenger_count": 3}, ["Admin Fee 3.00", "Passenger Count: 3"]) \
        == {"passenger_count": "Passenger Count: 3"}
    assert _placed_on({"seats": 5}, ["Stamp Duty 5.00"]) == {}
    # a field that is not a count keeps its amount, even where its name has "count" inside a word
    assert _placed_on({"discount": 5}, ["Less 5.00"]) == {"discount": "Less 5.00"}
    assert _placed_on({"account_fee": 5}, ["Charges 5.00"]) == {"account_fee": "Charges 5.00"}


def test_a_value_read_off_the_form_is_placed_on_its_own_line_first():
    lines = ["Chassis PM2E5XXX", "Seating Capacity: 5"]
    assert _placed_on({"seating_capacity": 5}, lines, placed=True) == {"seating_capacity": "Seating Capacity: 5"}
    # with no line that shows it as the field's own, it is still where the page first holds it
    assert _placed_on({"seating_capacity": 5}, ["Chassis PM2E5XXX", "Other"], placed=True) == {"seating_capacity": "Chassis PM2E5XXX"}


def test_what_the_model_cannot_have_read_off_a_page_is_not_said_to_be_well_backed(fake_model):  # noqa: F811
    answers, _ = fake_model
    answers.append(dict(GIVEN, financier_name="NORTHWIND GENERAL INSURANCE BERHAD"))
    pages = typed_page(NOTE)
    out = extract.run(pages, [pages[0]["text"]], "motor_insurance")
    assert (out["read_by"], out["model_calls"]) == ("model", 1)
    f, ev = out["fields"], out["evidence"]
    assert (f["seating_capacity"], f["year_made"], f["stamp_duty"]) == (5, 2024, 10)
    assert (ev["seating_capacity"], ev["year_made"], ev["stamp_duty"], ev["chassis_number"]) == ("unverified", "unverified", "high", "high")
    assert ev["ncd_percent"] == "low" and out["not_found_in_text"] == ["ncd_percent"]
    assert "seating_capacity" not in out["sources"] and "year_made" not in out["sources"]
    # asked for a financier, it gave the insurer: the schedule names none
    assert f["financier_name"] is None and "financier_name" not in ev
    answers.append(dict(GIVEN, financier_name="Ahmad bin Ali"))
    assert extract.run(pages, [pages[0]["text"]], "motor_insurance")["fields"]["financier_name"] is None
    lender = NOTE + ["Hire Purchase Owner : NORTHWIND BANK BERHAD", "Seating Capacity : 5"]
    answers.append(dict(GIVEN, financier_name="NORTHWIND BANK BERHAD"))
    out = extract.run(typed_page(lender), ["\n".join(lender)], "motor_insurance")
    assert out["fields"]["financier_name"] == "NORTHWIND BANK BERHAD"
    assert (out["evidence"]["financier_name"], out["evidence"]["seating_capacity"]) == ("high", "high")


def test_todays_certificate_prints_no_seats_and_the_model_is_not_believed_when_it_gives_some(fake_model):  # noqa: F811
    answers, _ = fake_model
    today = ["SIJIL PEMILIKAN KENDERAAN", "No. Pendaftaran : WXY 1234", "Nama Pemunya Berdaftar : AHMAD BIN ALI",
             "Alamat : 3 JALAN MERANTI 5, 43000 KAJANG", "No. Casis : PM2B301S009912345", "No. Enjin : 1NR7654"]
    answers.append({"plate_number": "WXY1234", "owner_name": "AHMAD BIN ALI", "seating_capacity": 3})
    out = extract.run(typed_page(today), ["\n".join(today)], "vehicle_registration")
    assert out["read_by"] == "model" and out["fields"]["seating_capacity"] is None and "seating_capacity" not in out["evidence"]
    # the card before it prints them, and a paper that names its seats is believed
    before = ["PERAKUAN PENDAFTARAN KENDERAAN"] + today[1:] + ["TEMPAT DUDUK 5"]
    answers.append({"plate_number": "WXY1234", "owner_name": "AHMAD BIN ALI", "seating_capacity": 5})
    out = extract.run(typed_page(before), ["\n".join(before)], "vehicle_registration")
    assert out["fields"]["seating_capacity"] == 5 and out["evidence"]["seating_capacity"] == "high"
    answers.append({"plate_number": "WXY1234", "owner_name": "AHMAD BIN ALI", "seating_capacity": 5})
    out = extract.run(typed_page(today + ["Tempat Duduk : 5"]), ["\n".join(today + ["Tempat Duduk : 5"])], "vehicle_registration")
    assert out["fields"]["seating_capacity"] == 5


# --- the catalogue ----------------------------------------------------------------------------------
def test_the_catalogue_names_the_new_kinds_and_fields(client, api_key):
    types = {t["type"]: t for t in client.get("/v1/types", headers=api_key).json()["types"]}
    assert types["driver_card"]["label"] == "E-hailing or taxi driver card (Kad Pemandu)"
    assert types["driver_card"]["fields"] == ["card_number", "holder_name", "id_number", "service_type", "operator_name",
                                              "plate_number", "issuer_name", "issue_date", "expiry_date"]
    assert types["authorisation_letter"]["label"] == "Authorisation letter (vehicle owner to driver)"
    assert types["authorisation_letter"]["fields"] == ["owner_name", "owner_id_number", "driver_name", "driver_id_number",
                                                       "plate_number", "vehicle", "purpose", "letter_date", "valid_until"]
    assert types["certificate"]["label"] == "Certificate (course, medical fitness, good conduct)"
    assert types["certificate"]["fields"] == ["title", "holder_name", "id_number", "issuer_name", "certificate_number",
                                              "issue_date", "expiry_date", "result"]
    assert [types[k]["checks"] for k in ("driver_card", "authorisation_letter", "certificate")] == [["validity"]] * 3
    # the permit of a vehicle is not the card of a driver, and its name says so
    assert types["driver_permit"]["label"] == "E-hailing vehicle permit (EVP)"
    for kind, names in (("vehicle_registration", ("seating_capacity", "ownership_claim")), ("driver_permit", ("issuer_name", "id_number")),
                        ("motor_insurance", ("year_made", "engine_capacity_cc", "seating_capacity", "financier_name")),
                        ("ssm_certificate", ("company_type", "status")), ("company_profile", ("company_type", "status")),
                        ("vehicle_inspection", ("mileage_km",)), ("road_tax", ("owner_name",))):
        assert set(names) <= set(types[kind]["fields"]), kind
    # every field a reader by position gives is a field of its kind: one that is not would be dropped unsaid
    assert set(vehicle.FIELDS) <= set(types["vehicle_registration"]["fields"])
    assert set(insurance.FIELDS) <= set(types["motor_insurance"]["fields"])
    assert {name for name, _ in permits.EVP_LABELS} | {"issuer_name", "permit_type"} <= set(types["driver_permit"]["fields"])
    assert {name for name, _ in permits.REPORT_LABELS} - {"_"} <= set(types["vehicle_inspection"]["fields"])


PAPERS = {
    "driver_card": "KAD PEMANDU\nAGENSI PENGANGKUTAN AWAM DARAT (APAD)\nE-HAILING\nTAN MEI LING\nNo. Kad: EH123456\n"
                   "Jenis Perkhidmatan: E-HAILING\nTarikh Tamat: 12/10/2026",
    "authorisation_letter": "SURAT KEBENARAN\nSaya, TAN MEI LING (No. K/P 900101-14-5678), pemilik kenderaan WXY1234, "
                            "dengan ini membenarkan LIM AH KOW menggunakan kenderaan saya untuk e-hailing.\n12 Mac 2026",
    "certificate": "AKADEMI PEMANDU NORTHWIND SDN BHD\nSIJIL KEHADIRAN\nDengan ini disahkan bahawa\nTAN MEI LING\n"
                   "No. K/P: 900101-14-5678\ntelah menghadiri Kursus PSV (Kenderaan Perkhidmatan Awam)\npada 12 Mac 2026\n"
                   "No. Sijil: PSV-2026-00123",
}
OTHER_CERTIFICATES = {
    "certificate": ("NORTHWIND DRIVING ACADEMY\nCERTIFICATE OF ATTENDANCE\nThis is to certify that TAN MEI LING has attended "
                    "the PSV course on 12 March 2026\nCertificate No: PSV-2026-00123",
                    "LAPORAN PEMERIKSAAN KESIHATAN\nJPJ L8A\nNama: TAN MEI LING\nPengamal Perubatan berdaftar\nLayak memandu: YA",
                    "POLIS DIRAJA MALAYSIA\nSIJIL KELAKUAN BAIK\nCERTIFICATE OF GOOD CONDUCT\nTiada rekod jenayah\nNama: TAN MEI LING"),
}
# the kinds that stood in the catalogue before: each keeps the papers that are its own
NEIGHBOURS = {
    "medical_certificate": "KLINIK NORTHWIND\nMEDICAL CERTIFICATE\nSijil Cuti Sakit\nThis is to certify that TAN MEI LING is "
                           "unfit for duty for 2 days\nCuti sakit dari 12/03/2026 hingga 13/03/2026",
    "ssm_certificate": "SURUHANJAYA SYARIKAT MALAYSIA\nBORANG D\nPERAKUAN PENDAFTARAN\nAKTA PENDAFTARAN PERNIAGAAN 1956\n"
                       "NORTHWIND RIDES ENTERPRISE\nNo. Pendaftaran : 202203123456 (003123456-X)",
    "civil_certificate": "JABATAN PENDAFTARAN NEGARA\nSIJIL KELAHIRAN\nBIRTH CERTIFICATE\nNama: TAN MEI LING",
    "power_of_attorney": "POWER OF ATTORNEY\nSURAT KUASA WAKIL\nThe donor TAN MEI LING appoints the attorney LIM AH KOW",
    "vocational_licence": "LESEN VOKASIONAL\nVOCATIONAL LICENCE\nPSV\nTAN MEI LING\nKelas: TEKSI/E-HAILING",
    "driver_permit": "PERMIT KENDERAAN E-HAILING\nAGENSI PENGANGKUTAN AWAM DARAT (APAD)\nEVP\nNo. pendaftaran kenderaan WXY1234",
    "bank_letter": "NORTHWIND BANK BERHAD\nBANK CONFIRMATION\nTo whom it may concern\nWe confirm that TAN MEI LING maintains an "
                   "account with us. Account holder: TAN MEI LING",
}


def test_the_words_of_a_page_choose_the_new_kinds_and_leave_their_neighbours_alone():
    assert {kind: doctypes.guess(text) for kind, text in PAPERS.items()} == {kind: kind for kind in PAPERS}
    assert [doctypes.guess(text) for text in OTHER_CERTIFICATES["certificate"]] == ["certificate"] * 3
    assert {kind: doctypes.guess(text) for kind, text in NEIGHBOURS.items()} == {kind: kind for kind in NEIGHBOURS}
    # a word or two of a new kind's names nothing: an invoice for a course, a letter that mentions a vehicle's owner
    assert doctypes.guess("NORTHWIND AUTO\nTAX INVOICE\nInvoice No: 17\nKursus PSV 1 x 200.00\nTotal RM 200.00") is None
    assert doctypes.guess("Dear Sir,\nThe owner of the vehicle will call you.\nThank you.") is None
    # the new kinds stand last in the catalogue: where an older kind's words fit as well, the older kind keeps the page
    assert list(doctypes.DOCS)[-3:] == ["driver_card", "authorisation_letter", "certificate"]


# papers about a kind's subject that are not the kind: each uses three of its words
ABOUT = {
    "driver_card": (
        "AGENSI PENGANGKUTAN AWAM DARAT (APAD)\nNOTIS KEPADA SEMUA PEMANDU\nSemua pemandu e-hailing dan teksi hendaklah "
        "memperbaharui dokumen sebelum 31 Mac 2026\nSila hubungi APAD untuk maklumat lanjut",
        "NORTHWIND RIDES SDN BHD\nSelamat datang, pemandu E-Hailing\nJenis Perkhidmatan: Kereta 4 tempat duduk\nBerdaftar dengan APAD",
        "AGENSI PENGANGKUTAN AWAM DARAT (APAD)\nLESEN PENGENDALI\nJenis Perkhidmatan: TEKSI\nNo. Lesen: LP-2026-0091",
        "LEMBAGA PELESENAN KENDERAAN PERDAGANGAN SABAH (LPKP)\nLESEN KENDERAAN E-HAILING\nJenis Perkhidmatan: E-HAILING",
        "NOTIS\nPemandu e-hailing dan teksi yang berdaftar dengan APAD hendaklah membawa kad pemandu mereka pada setiap masa"),
    "certificate": (
        "KLINIK NORTHWIND\nMEDICAL CERTIFICATE\nSerial No: MC 004512\nThis is to certify that I have carried out a medical "
        "examination of\nTAN MEI LING  NRIC 900101-14-5678\nand found her unfit for duty for 2 days from 12/03/2026 to "
        "13/03/2026\nDr LIM AH KOW\nRegistered Medical Practitioner\nPengamal Perubatan Berdaftar",
        "AKADEMI PEMANDU NORTHWIND\nPENGESAHAN PENDAFTARAN\nKepada: TAN MEI LING\nAnda telah didaftarkan untuk Kursus PSV pada "
        "12 Mac 2026, 8.00 pagi\nYuran: RM 200.00 (belum dibayar)\nSijil Kehadiran akan dikeluarkan kepada peserta yang telah "
        "menghadiri kursus sepenuhnya\nSila bawa MyKad",
        "BORANG PERMOHONAN\nNo. Sijil Kehadiran: PSV-2026-00123\nKursus PSV\nPemohon telah menghadiri kursus induksi"),
}


def test_words_about_a_kinds_subject_do_not_name_it_where_its_own_name_is_not_a_line_of_the_page():
    """A notice to e-hailing drivers uses the driver card's words, and a sick note the medical report's."""
    # the sick note prints its own title, "MEDICAL CERTIFICATE", on a line of its own: it is named what it is
    assert {kind: [doctypes.guess(text) for text in texts] for kind, texts in ABOUT.items()} == {
        "driver_card": [None] * 5, "certificate": ["medical_certificate", None, None]}
    assert all(doctypes.hits(kind, text) == 0 for kind, texts in ABOUT.items() for text in texts)
    for kind, texts in ABOUT.items():
        for text in texts:
            pages = [{"page": 1, "lines": [], "text": text}]
            said = extract.describe(pages, [text], [kind])
            sick_note = text == ABOUT["certificate"][0]
            assert (said["type"], said["matches_expected"]) == ("medical_certificate" if sick_note else None, None), text  # not confirmed, and not denied
            assert extract.choose([kind, "invoice"], pages, [text]) is None
    # the name as a title, with what else the paper prints, names it as before
    assert doctypes.hits("driver_card", PAPERS["driver_card"]) >= 3 and doctypes.hits("certificate", PAPERS["certificate"]) >= 3
    course = PAPERS["certificate"].replace("Kursus PSV (Kenderaan Perkhidmatan Awam)", "Kursus PSV E-Hailing") + "\nyang diiktiraf oleh APAD"
    assert doctypes.guess(course) == "certificate"  # a course for e-hailing drivers is not their permit
    assert doctypes.guess("LOGO    SIJIL KEHADIRAN\ntelah menghadiri Kursus PSV\nNo. Sijil: 17") == "certificate"  # a cell of its own


@pytest.mark.parametrize("kind", sorted(PAPERS))
def test_a_new_kind_is_read_by_the_model_into_its_own_fields(client, api_key, need_engine, fake_model, kind):  # noqa: F811
    answers, prompts = fake_model
    given = {"driver_card": {"card_number": "EH123456", "holder_name": "TAN MEI LING", "service_type": "E-HAILING",
                             "issuer_name": "AGENSI PENGANGKUTAN AWAM DARAT (APAD)", "expiry_date": "2026-10-12",
                             "issue_date": "2027-10-13", "not_a_field": "x"},
             "authorisation_letter": {"owner_name": "TAN MEI LING", "owner_id_number": "900101-14-5678", "driver_name": "LIM AH KOW",
                                      "plate_number": "WXY1234", "purpose": "e-hailing", "letter_date": "2026-03-12",
                                      "valid_until": "31 Disember 2026"},
             "certificate": {"title": "SIJIL KEHADIRAN", "holder_name": "TAN MEI LING", "id_number": "900101-14-5678",
                             "issuer_name": "AKADEMI PEMANDU NORTHWIND SDN BHD", "certificate_number": "PSV-2026-00123",
                             "issue_date": "2026-03-12", "result": None}}[kind]
    wrong = kind == "driver_card"  # its dates stand the wrong way round, so the model is asked a second time
    answers.extend([dict(given)] * (2 if wrong else 1))
    r = extract_image(client, api_key, PAPERS[kind].split("\n"), type=kind)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["document_type"], body["read_by"], body["model_calls"]) == (kind, "model", 2 if wrong else 1)
    assert body["document_label"] == doctypes.DOCS[kind]["label"] and body["document_layout"] is None
    assert set(body["fields"]) == set(doctypes.DOCS[kind]["fields"])  # every field of the kind, and no other
    assert doctypes.DOCS[kind]["what"] in prompts[0][0] + prompts[0][1]
    if kind == "driver_card":  # a card that runs out before it was issued fails its check
        assert (body["fields"]["expiry_date"], body["fields"]["issue_date"]) == ("2026-10-12", "2027-10-13")
        assert body["checks_passed"] is False and [c["name"] for c in body["checks"]] == ["validity"]
        assert "validity" in prompts[1][1] and body["unreadable_dates"] == []
    else:
        assert body["fields"]["holder_name" if kind == "certificate" else "driver_name"] in ("TAN MEI LING", "LIM AH KOW")
        assert body["fields"]["letter_date" if kind == "authorisation_letter" else "issue_date"] == "2026-03-12"
        # the model is asked for a date as year-month-day; one it gives any other way is passed on as given, and said
        assert body["unreadable_dates"] == (["valid_until"] if kind == "authorisation_letter" else [])


def test_a_new_kind_is_chosen_by_its_words_on_auto(client, api_key, need_engine, fake_model):  # noqa: F811
    answers, prompts = fake_model
    answers.append({"card_number": "EH123456", "holder_name": "TAN MEI LING"})
    body = extract_image(client, api_key, PAPERS["driver_card"].split("\n")).json()
    assert (body["document_type"], body["read_by"], body["fields"]["card_number"]) == ("driver_card", "model", "EH123456")
    assert "identified_type" not in body and body["document_label"] == "E-hailing or taxi driver card (Kad Pemandu)"
