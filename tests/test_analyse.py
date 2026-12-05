"""One call that says what a document is, whether it is the one the caller expects, and reads it
(POST /v1/analyse): how a document is named and how sure that name is, what an expectation is held
against, which papers have their fields read and as what, and that a part which cannot be had
never loses the rest of the answer. Every paper here is made up."""
import base64
import tempfile
import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import select
from starlette.formparsers import MultiPartParser

from app import engine, extract, llm, permits, service
from app.config import get_settings
from app.db import Seen, Usage, session_scope
from app.errors import ApiError
from tests import synth
from tests.conftest import make_client
from tests.test_extract import BILL_LINES, CERTIFICATE, DRIVING, INVOICE, INVOICE_LINES, MYKAD, PAYSLIP_LINES, PERMIT, ROAD_TAX
from tests.test_extract import VOCATIONAL, _schedule
from tests.test_extract import fake_model  # noqa: F401 - a fixture
from tests.test_layouts import REPORT, old_card, wide
from tests.test_naming import cells, page
from tests.test_ride_documents import PAPERS

LETTER = ["Dear Sir,", "The owner of the vehicle will call you.", "Thank you."]
CARD, PERMISSION, COURSE = (PAPERS[kind].split("\n") for kind in ("driver_card", "authorisation_letter", "certificate"))
# a form that asks about a licence: it uses the card's words, and the card's own test of the page says it is no card
ASKS = ["BORANG PERMOHONAN PEMANDU", "Nama: Aina binti Razak", "No. Lesen Memandu: 900101145677", "Kelas Lesen Memandu: D",
        "Tarikh Tamat Lesen Memandu: 01/01/2029", "Sila lampirkan salinan Lesen Memandu / Driving Licence."]
VEHICLE_LABEL = "Vehicle registration card (VOC, geran)"
# an invoice that says so in its heading; INVOICE_LINES carries none, and only its own number says what it is
HEADED = [INVOICE_LINES[0], "TAX INVOICE", *INVOICE_LINES[1:]]


def typed(lines, n=1):
    """A page of text without places, as a Word file or a vision reader gives it."""
    return {"page": n, "width": 0, "height": 0, "lines": [], "text": "\n".join(lines)}


def as_pages(pages_of_lines):
    return [p if isinstance(p, dict) else page(p, n + 1) for n, p in enumerate(pages_of_lines)]


def described(*pages_of_lines, expect=None):
    pages = as_pages(pages_of_lines)
    return extract.describe(pages, [engine.layout_columns(p["lines"]) if p["lines"] else p["text"] for p in pages], expect)


def said(found):
    return found["type"], found["named_by"], found["matches_expected"]


# --- what a document is, and how that is known -------------------------------------------------
def test_a_document_is_named_by_its_form_its_heading_or_its_words_and_says_which():
    form = described(cells(CERTIFICATE))
    assert (form["type"], form["label"], form["named_by"], form["page"], form["reason"]) == \
        ("vehicle_registration", VEHICLE_LABEL, "form", 1, None)
    assert form["layout"] == "vehicle_ownership_certificate" and form["layout_label"].startswith("Vehicle ownership certificate")
    assert (form["expected"], form["matches_expected"], form["also"]) == (None, None, [])
    heading = described(cells(HEADED))
    assert (heading["type"], heading["label"], heading["named_by"], heading["page"]) == ("invoice", "Invoice", "heading", 1)
    assert (heading["layout"], heading["layout_label"]) == (None, None)
    # with no heading an invoice is known by its own number: what the page prints, no surer than its words
    assert said(described(cells(INVOICE_LINES))) == ("invoice", "words", None)
    words = described(cells(CARD))  # no page says what it is: the text uses a driver card's words, and that is all that is known
    assert (words["type"], words["named_by"], words["page"], words["reason"]) == ("driver_card", "words", None, None)
    assert words["label"] == "E-hailing or taxi driver card (Kad Pemandu)"
    unknown = described(cells(LETTER))
    assert (unknown["type"], unknown["label"], unknown["named_by"], unknown["page"]) == (None, None, None, None)
    assert unknown["reason"] == "not_recognised" and described(page([]))["reason"] == "no_text"
    assert sorted(form) == sorted(unknown) == ["also", "expected", "label", "layout", "layout_label", "matches_expected",
                                               "named_by", "page", "reason", "type"]


def test_every_form_is_named_as_a_form_with_its_layout_either_way_up():
    forms = {"vehicle_registration": wide(old_card()), "road_tax": ROAD_TAX, "driving_licence": DRIVING,
             "vocational_licence": VOCATIONAL, "mykad": MYKAD, "driver_permit": PERMIT, "vehicle_inspection": wide(REPORT),
             "motor_insurance": _schedule()[0]["lines"]}
    assert {kind: said(described(lines)) for kind, lines in forms.items()} == {kind: (kind, "form", None) for kind in forms}
    assert set(forms) | {"insurance_endorsement"} == set(extract.STRICT_KINDS) and set(extract.FORMS) - {"order"} <= set(extract.STRICT_KINDS)
    assert [described(forms[k])["layout"] for k in ("vehicle_registration", "road_tax", "vehicle_inspection", "mykad")] == \
        ["old_vehicle_registration_card", "road_tax_disc", "inspection_report", None]
    upside_down = extract._upside_down([page(cells(CERTIFICATE))])[0]
    found = described(upside_down, expect=["vehicle_registration"])
    assert said(found) == ("vehicle_registration", "form", True) and found["layout"] == "vehicle_ownership_certificate"


def test_words_never_name_a_kind_that_has_a_test_or_a_heading_of_its_own():
    text = "\n".join(ASKS)
    assert extract.guess_type(text) == "driving_licence"  # by its words alone the form would be a licence
    assert said(described(cells(ASKS), expect=["driving_licence"])) == (None, None, None)
    # nor as text without places, where no test could look: a form is known by its form, or not at all
    assert said(described(typed(ASKS), expect=["driving_licence"])) == (None, None, None)
    # a payslip says so in its heading; pay words under no such heading are not taken for one
    assert said(described(cells(PAYSLIP_LINES))) == ("payslip", "heading", None)
    headless = [ln for ln in PAYSLIP_LINES if "PAYSLIP" not in ln]
    assert extract.guess_type("\n".join(headless)) == "payslip"
    assert said(described(cells(headless), expect=["payslip"])) == (None, None, None)
    # a letter that asks for a bank statement is not one
    asks_for_one = ["NORTHWIND RIDES SDN BHD", "Dear driver,", "Please send us your latest bank statement.", "Thank you."]
    assert extract.guess_type("\n".join(asks_for_one)) == "bank_statement"
    assert said(described(cells(asks_for_one), expect=["bank_statement"])) == (None, None, None)
    # the kinds with neither are named by their words: a bill, and every kind the model reads
    assert said(described(cells(BILL_LINES))) == ("utility_bill", "words", None)
    # a text whose words point nowhere is not called an invoice, as a file sent for its fields is read as one
    assert extract.guess_type("\n".join(LETTER)) == "invoice" and described(cells(LETTER))["type"] is None


# --- what the caller expects ---------------------------------------------------------------------
def test_an_expected_kind_is_met_is_missed_or_cannot_be_told():
    met = described(cells(CERTIFICATE), expect=["road_tax", "vehicle_registration"])
    assert said(met) == ("vehicle_registration", "form", True) and met["expected"] == ["road_tax", "vehicle_registration"]
    # the page says it is another paper: by its form, or by its heading
    assert said(described(ROAD_TAX, expect=["vehicle_registration", "motor_insurance"])) == ("road_tax", "form", False)
    assert said(described(cells(HEADED), expect=["driver_card"])) == ("invoice", "heading", False)
    assert said(described(PERMIT, expect=["driver_card"])) == ("driver_permit", "form", False)  # the vehicle's permit is not the driver's card
    # the page does not say what it is: it cannot be told, and that is not "no"
    unknown = described(cells(LETTER), expect=["vehicle_registration"])
    assert said(unknown) == (None, None, None) and unknown["reason"] == "not_recognised"
    assert said(described(page([]), expect=["vehicle_registration"])) == (None, None, None)
    # words can show a document to be what is expected ...
    assert said(described(cells(CARD), expect=["driver_card"])) == ("driver_card", "words", True)
    assert said(described(cells(COURSE), expect=["mykad", "certificate"])) == ("certificate", "words", True)
    # ... and are never proof that it is not: another kind's words leave it open
    assert said(described(cells(PERMISSION), expect=["driver_card"])) == ("authorisation_letter", "words", None)
    # nothing expected: nothing to meet
    assert said(described(ROAD_TAX)) == ("road_tax", "form", None) and described(ROAD_TAX)["expected"] is None


def test_the_expected_paper_may_stand_behind_another_in_the_file():
    cover, grant, disc = cells(HEADED), cells(CERTIFICATE), ROAD_TAX
    found = described(cover, grant, expect=["vehicle_registration"])
    assert said(found) == ("vehicle_registration", "form", True) and found["page"] == 2
    assert found["layout"] == "vehicle_ownership_certificate"
    assert found["also"] == [{"page": 1, "type": "invoice", "label": "Invoice"}]  # what else the file holds is said
    # without an expectation the first page that says what it is names the file, as everywhere else
    first = described(cover, grant)
    assert said(first) == ("invoice", "heading", None) and first["page"] == 1
    assert first["also"] == [{"page": 2, "type": "vehicle_registration", "label": VEHICLE_LABEL}]
    # none of the pages is expected: the first names the file, and the answer is no
    wrong = described(cover, disc, expect=["vehicle_registration"])
    assert said(wrong) == ("invoice", "heading", False) and [a["type"] for a in wrong["also"]] == ["road_tax"]
    # two pages of the same paper are one paper; a page number is the file's own
    assert described(grant, grant)["also"] == []
    numbered = described(page(cells(LETTER), 4), page(grant, 5), expect=["vehicle_registration"])
    assert numbered["page"] == 5
    # a document says what it is on its first three pages
    assert said(described(cells(["one"]), cells(["two"]), cells(["three"]), DRIVING, expect=["driving_licence"])) == (None, None, None)


# --- what may say a document is something else, and what may only agree --------------------------
STATEMENT = ["NORTHWIND BANK BERHAD", "Statement Period : 01/11/2026 - 30/11/2026", ("Opening Balance", "1,000.00"),
             ("03/11 DuitNow transfer", "50.00"), ("Closing Balance", "950.00")]  # a bank's, with no heading
EWALLET = ["NORTHWIND PAY SDN BHD", "eWallet Transaction History", "Statement Period : 01/11/2026 - 30/11/2026",
           ("Name", ": AHMAD BIN ALI"), ("Opening Balance", "100.00"), ("03/11 Reload", "50.00"),
           ("05/11 Payment NORTHWIND RIDES", "20.00"), ("Closing Balance", "130.00")]
BANK_LETTER = ["NORTHWIND BANK BERHAD", "Tarikh / Date : 01/12/2026", "KEPADA SESIAPA YANG BERKENAAN / TO WHOM IT MAY CONCERN",
               "PENGESAHAN AKAUN / CONFIRMATION OF ACCOUNT", "We confirm that AHMAD BIN ALI maintains an account with us.",
               ("No. Akaun / Account No", ": 1234567890"), ("Jenis Akaun / Account Type", ": Akaun Simpanan / Savings Account"),
               "This letter is issued at the request of the account holder.", "Yours faithfully"]
OFFICIAL_RECEIPT = ["NORTHWIND RIDES SDN BHD", "OFFICIAL RECEIPT", ("Receipt No", ": OR-0042"), ("Received from", ": AHMAD BIN ALI"),
                    ("The sum of", ": RINGGIT MALAYSIA FIVE HUNDRED ONLY"), ("Being payment of", ": DEPOSIT"), ("RM", "500.00")]
PHONE_BILL = ["NORTHWIND TELECOM SDN BHD", "INVOIS CUKAI / TAX INVOICE", ("No. Akaun / Account No", ": 220012345678"),
              ("Tarikh Bil / Bill Date", ": 05/11/2026"), ("Bayar Sebelum / Due Date", ": 26/11/2026"),
              ("Caj Semasa / Current Charges", "RM 129.00"), ("Jumlah Perlu Dibayar / Amount Due", "RM 129.00")]
CLINIC = ["KLINIK NORTHWIND", "RECEIPT", ("Patient", ": AHMAD BIN ALI"), ("Total", "RM 65.00")]
CARD_STATEMENT = ["NORTHWIND BANK BERHAD", "STATEMENT OF ACCOUNT", ("Card No", ": 4000 12XX XXXX 1234"),
                  ("Statement Date", ": 01/12/2026"), ("Minimum Payment", "50.00"), ("New Balance", "1,250.80")]
HEADED_STATEMENT = ["NORTHWIND BANK BERHAD", "PENYATA AKAUN", "Akaun Simpanan 1640-1234", "Baki Awal 1,000.00", "Baki Akhir 2,800.00"]
DEMAND = ["NORTHWIND CREDIT BERHAD", "HIRE PURCHASE STATEMENT", ("Account No", ": 1234567890"), ("Hirer", ": AHMAD BIN ALI"),
          ("Vehicle No", ": WXY 1234"), ("Due Date", ": 05/12/2026"), ("Amount Due", ": 650.00"), ("Outstanding Balance", ": 23,400.00")]


def test_what_a_page_with_no_heading_prints_may_agree_with_what_is_expected_and_never_denies_it():
    # a bank's statement with no heading shows a period and two balances: expected, it is found ...
    assert said(described(cells(STATEMENT), expect=["bank_statement"])) == ("bank_statement", "words", True)
    # ... but an e-wallet's statement prints the same, so the caller that expects one is not told no
    assert said(described(cells(EWALLET), expect=["ewallet_statement"])) == ("bank_statement", "words", None)
    assert said(described(cells(STATEMENT), expect=["payslip"])) == ("bank_statement", "words", None)
    # an invoice known only by its number: a schedule that is a tax invoice too prints such a number
    assert said(described(cells(INVOICE_LINES), expect=["motor_insurance"])) == ("invoice", "words", None)
    # a bank's letter names the kind of account in two languages: one thing said twice is no statement's mark,
    # and the letter is found to be the letter whichever kind the caller names first
    text = "\n".join(c if isinstance(c, str) else " ".join(c) for c in BANK_LETTER)
    assert extract.guess_type(text) == "bank_statement" and extract._marked(text) is None
    assert said(described(cells(BANK_LETTER), expect=["bank_statement", "bank_letter"])) == ("bank_letter", "words", True)
    assert said(described(cells(BANK_LETTER), expect=["bank_letter", "bank_statement"])) == ("bank_letter", "words", True)
    # the kind of account alone, which a deposit slip prints too, marks no statement
    assert extract._marked("NORTHWIND BANK BERHAD\nSavings Account / Current Account\nCash 500.00") is None


def test_a_heading_says_a_document_is_something_else_only_where_it_rules_the_expected_kind_out():
    # the catalogue holds kinds that are a sales paper under a more exact name: the words say which, the heading stands beside
    found = described(cells(OFFICIAL_RECEIPT), expect=["official_receipt"])
    assert said(found) == ("official_receipt", "words", True) and [a["type"] for a in found["also"]] == ["receipt"]
    assert said(described(cells(PHONE_BILL), expect=["utility_bill"])) == ("utility_bill", "words", True)
    # expected as what its heading says, a paper is that by its heading; with nothing expected the heading names it
    assert said(described(cells(OFFICIAL_RECEIPT), expect=["receipt"])) == ("receipt", "heading", True)
    assert said(described(cells(PHONE_BILL))) == ("invoice", "heading", None)
    # two of the expected kind's own words under a sales heading: it may be that kind
    assert said(described(cells(CLINIC), expect=["medical_bill"])) == ("receipt", "heading", None)
    # a till receipt is headed as an invoice as often as not
    assert said(described(cells(HEADED), expect=["receipt"])) == ("invoice", "heading", None)
    # the receipt for a vehicle's licence is a road tax paper by the catalogue: not a disc, and not denied
    licence_receipt = cells(LOOKALIKES["the receipt for a road tax, as the office heads it"])
    assert said(described(licence_receipt, expect=["road_tax"])) == ("receipt", "heading", None)
    assert said(described(licence_receipt, expect=["receipt", "road_tax"])) == ("receipt", "heading", True)
    # a bank's heading stands over a card's statement too
    assert said(described(cells(CARD_STATEMENT), expect=["card_statement"])) == ("bank_statement", "heading", None)
    # everything else a heading does rule out
    assert said(described(cells(HEADED), expect=["driver_card"])) == ("invoice", "heading", False)
    assert said(described(cells(HEADED), expect=["motor_insurance", "vehicle_registration"])) == ("invoice", "heading", False)
    assert said(described(cells(CLINIC), expect=["driver_card"])) == ("receipt", "heading", False)
    assert said(described(cells(OFFICIAL_RECEIPT), expect=["road_tax"])) == ("receipt", "heading", False)  # not the licence's
    assert said(described(cells(HEADED_STATEMENT), expect=["payslip"])) == ("bank_statement", "heading", False)
    assert said(described(cells(HEADED_STATEMENT), expect=["loan_statement"])) == ("bank_statement", "heading", False)


def test_three_words_any_demand_for_money_prints_do_not_make_a_utility_bill():
    text = "\n".join(c if isinstance(c, str) else " ".join(c) for c in DEMAND)
    assert extract.guess_type(text) == "utility_bill"  # as a file sent for its fields is read, for want of better
    assert said(described(cells(DEMAND), expect=["utility_bill"])) == (None, None, None)  # an account, a due date, an amount due
    assert said(described(cells(DEMAND))) == (None, None, None)
    assert said(described(cells(BILL_LINES), expect=["utility_bill"])) == ("utility_bill", "words", True)  # a meter, a usage, arrears


def test_only_the_first_page_can_say_a_document_is_something_else():
    # a letter with a copy of the writer's card behind it: the card does not make the file a card
    behind = described(cells(LETTER), MYKAD, expect=["authorisation_letter"])
    assert said(behind) == ("mykad", "form", None) and behind["page"] == 2
    # the card in front and the letter behind: the letter's words are heard, the card's own are not asked
    found = described(MYKAD, cells(PERMISSION), expect=["authorisation_letter"])
    assert said(found) == ("authorisation_letter", "words", True) and [a["type"] for a in found["also"]] == ["mykad"]
    # the card alone, or with a page behind it that says nothing, is the card
    assert said(described(MYKAD, expect=["authorisation_letter"])) == ("mykad", "form", False)
    assert said(described(MYKAD, cells(LETTER), expect=["authorisation_letter"])) == ("mykad", "form", False)
    assert said(described(page([]), MYKAD, expect=["authorisation_letter"])) == ("mykad", "form", False)  # an empty page is no page in front


LOOKALIKES = {
    "a car rental agreement": ["NORTHWIND CAR RENTAL SDN BHD", "CAR RENTAL AGREEMENT", ("Name of hirer", "AHMAD BIN ALI"),
                               ("Driving Licence No.", "800101145678"), ("Registration No.", "WXY 1234"),
                               ("Rate per day", "RM 120.00"), "Signature of hirer"],
    "a police report": ["POLIS DIRAJA MALAYSIA", "LAPORAN POLIS", ("No. Repot", "PJ/001234/26"), ("Nama Pengadu", "AHMAD BIN ALI"),
                        ("No. Lesen Memandu", "800101145678"), ("No. Kenderaan", "WXY 1234"), "Tandatangan Pengadu"],
    "an operator's letter about the licence": ["NORTHWIND RIDES SDN BHD", "Dear AHMAD BIN ALI", "RE: VOCATIONAL LICENCE (PSV) REQUIREMENT",
                                               "NRIC 800101145678", "Please upload it before 1 April 2026."],
    "a form with a section about the licence": ["BORANG PERMOHONAN PEMANDU", "LESEN MEMANDU", ("No. Kad Pengenalan", "800101-14-5678"),
                                                ("Kelas", "D"), ("Alamat", "12 JALAN MERANTI 3")],
    "a season pass": ["VISITOR PARKING", "WXY 1234", "VALID UNTIL 31 DEC 2026"],
    "a parking compound": ["MAJLIS BANDARAYA PETALING JAYA", "NOTIS KESALAHAN SERTA TAWARAN KOMPAUN", ("No. Kenderaan", "WXY 1234"),
                           ("Kadar Kompaun", "RM 30.00"), "Tawaran kompaun ini sah sehingga 26/03/2026"],
    "an SSM certificate of registration": ["SURUHANJAYA SYARIKAT MALAYSIA", "BORANG D", "PERAKUAN PENDAFTARAN",
                                           "AKTA PENDAFTARAN PERNIAGAAN 1956", "NORTHWIND RIDES ENTERPRISE",
                                           "No. Pendaftaran : 202203123456 (003123456-X)", "PENDAFTAR PERNIAGAAN"],
    "a bank's release letter": ["NORTHWIND BANK BERHAD", "SURAT PELEPASAN TUNTUTAN HAK MILIK", ("Nama Pemunya Berdaftar", ": AHMAD BIN ALI"),
                                ("No. Pendaftaran Kenderaan", ": WXY 1234"), ("No. Casis", ": PM2B301S009912345"),
                                ("No. Enjin", ": 1NR7654"), ("Buatan / Model", ": PERODUA MYVI 1.5")],
    "a summons for an expired road tax": ["JABATAN PENGANGKUTAN JALAN MALAYSIA", "NOTIS SAMAN", ("No. Saman", "AA12345678"),
                                          ("No. Kenderaan", "WXY 1234"), "Lesen Kenderaan Motor tamat tempoh", ("Kadar Kompaun", "RM 150.00")],
    "a receipt for the road tax": ["JABATAN PENGANGKUTAN JALAN MALAYSIA", "Bayaran Lesen Kenderaan Motor", "WXY1234",
                                   ("Tarikh Mula", "21/11/2025"), ("Tarikh Luput", "20/11/2026"), ("Jumlah", "RM 90.00")],
    "a letter about applying for the permit": ["NORTHWIND RIDES SDN BHD", "Kepada: AHMAD BIN ALI", "PERMOHONAN PERMIT KENDERAAN E-HAILING (EVP)",
                                               ("No. Pendaftaran Kenderaan", ": WXY 1234"), ("Status", ": DALAM PROSES")],
    "a SIM registration slip": ["NORTHWIND MOBILE", "PREPAID REGISTRATION", ("Name", "AHMAD BIN ALI"), ("ID Type", "MyKad"),
                                ("ID No.", "800101145678"), ("Mobile No.", "012-345 6789")],
    "a membership form": ["BORANG KEAHLIAN", ("No. Kad Pengenalan", ""), ("Warganegara", ""), ("Jantina", "LELAKI / PEREMPUAN")],
    "a houseowner's schedule": ["NORTHWIND GENERAL INSURANCE BERHAD", "HOUSEOWNER POLICY SCHEDULE", ("Policy No.", "FHO2026001234"),
                                ("The Insured", "AHMAD BIN ALI"), ("Risk address", "12 JALAN MERANTI 3"),
                                ("Period of Insurance", "From 01/04/2026 To 31/03/2027"), ("Building Sum Insured", "350,000.00"),
                                ("Premium", "420.00"), ("Service Tax 8%", "33.60"), ("Stamp Duty", "10.00"), ("Total Premium", "463.60")],
    "a motor claim form": ["NORTHWIND GENERAL INSURANCE BERHAD", "MOTOR ACCIDENT CLAIM FORM", ("Policy / Cover Note No.", "JVE4495625"),
                           ("Claim No.", "CL/2026/00123"), ("Name of Insured", "AHMAD BIN ALI"), ("Vehicle Registration No.", "WXY 1234"),
                           ("Date of Accident", "12/03/2026"), ("Chassis No.", "PM2B301S009912345"), ("Engine No.", "1NR7654"),
                           "Signature of insured", "For office use"],
    "a workshop's inspection checklist": ["NORTHWIND AUTO SERVICE", "VEHICLE INSPECTION CHECKLIST", ("No. Kenderaan", "WXY 1234"),
                                          ("Odometer", "86,412 KM"), ("Brek", "LULUS"), ("Lampu", "LULUS"), ("Tarikh", "24/12/2023")],
    # papers ABOUT a policy: each quotes its number, its vehicle and its premium, and says in its heading what it is
    "an insurer's debit note": ["NORTHWIND GENERAL INSURANCE BERHAD", "DEBIT NOTE", ("Debit Note No", ": DN-2026-000123"),
                                ("Date", ": 01/12/2026"), ("Policy No", ": JVE4495625"), ("Insured", ": AHMAD BIN ALI"),
                                ("Class", ": MOTOR"), ("Vehicle No", ": WXY 1234"), ("Gross Premium", ": 1,200.00"),
                                ("Service Tax", ": 96.00"), ("Stamp Duty", ": 10.00"), ("Total Due", ": 1,306.00"),
                                "Please pay within 14 days"],
    "an insurer's official receipt": ["NORTHWIND GENERAL INSURANCE BERHAD", "OFFICIAL RECEIPT", ("Receipt No", ": OR-2026-000456"),
                                      ("Date", ": 01/12/2026"), ("Received From", ": AHMAD BIN ALI"), ("Policy No", ": JVE4495625"),
                                      ("Vehicle No", ": WXY 1234"), ("Class", ": MOTOR"), ("Amount", ": 1,306.00"),
                                      ("Payment Mode", ": ONLINE"), "This is a computer generated receipt",
                                      "No signature is required", "Thank you"],
    "a workshop's invoice for a claim repair": ["NORTHWIND AUTO WORKSHOP SDN BHD", "TAX INVOICE", ("Invoice No", ": INV-7781"),
                                                ("Date", ": 01/12/2026"), ("Insurer", ": NORTHWIND GENERAL INSURANCE BERHAD"),
                                                ("Policy No", ": JVE4495625"), ("Vehicle No", ": WXY 1234"),
                                                ("Chassis No", ": PM2B301S009912345"), ("Description", "Amount"),
                                                ("Front bumper", "850.00"), ("Labour", "300.00"), ("Total", "1,150.00"), "Thank you"],
    "an insurer's letter about the no-claim discount": [
        "NORTHWIND GENERAL INSURANCE BERHAD", "Date : 01/12/2026", "TO WHOM IT MAY CONCERN", "CONFIRMATION OF NO CLAIM DISCOUNT",
        ("Policy No", ": JVE4495625"), ("Insured", ": AHMAD BIN ALI"), ("Vehicle No", ": WXY 1234"), ("NCD Entitlement", ": 55 %"),
        "We confirm that no claim was made under the above policy", "for the period 01/01/2026 to 31/12/2026.",
        "This letter is issued at the request of the insured.", "Yours faithfully", "Underwriting Department"],
    "a lender's statement that quotes the policy": [
        "NORTHWIND BANK BERHAD", "HIRE PURCHASE STATEMENT", ("Account No", ": 1234567890"), ("Hirer", ": AHMAD BIN ALI"),
        ("Vehicle No", ": WXY 1234"), ("Chassis No", ": PM2B301S009912345"), ("Insurance Policy No", ": JVE4495625"),
        ("Insurance Expiry", ": 31/12/2026"), ("Instalment", ": 650.00"), ("Balance", ": 23,400.00"), ("Arrears", ": 0.00"),
        ("Date", ": 01/12/2026"), "Thank you"],
    # papers ABOUT the certificate, headed with its name under their own
    "an application to transfer the certificate": [
        "JABATAN PENGANGKUTAN JALAN", "PERMOHONAN PERTUKARAN HAK MILIK", "SIJIL PEMILIKAN KENDERAAN",
        ("Nama Pemunya Berdaftar", ": AHMAD BIN ALI"), ("No. Pendaftaran", ": WXY 1234"), ("No. Casis", ": PM2B301S009912345"),
        ("No. Enjin", ": 1NR7654"), ("Nama Pemunya Baru", ": SITI BINTI OMAR")],
    "a checklist for correcting the card": [
        "JABATAN PENGANGKUTAN JALAN MALAYSIA", "SENARAI SEMAK PEMBETULAN MAKLUMAT", "PERAKUAN PENDAFTARAN KENDERAAN",
        ("Nama Pemunya Berdaftar", ": AHMAD BIN ALI"), ("No. Pendaftaran", ": WXY 1234"), ("No. Casis", ": PM2B301S009912345"),
        ("No. Enjin", ": 1NR7654"), ("Jenis Badan", ""), ("Bahan Bakar", ""), "Dokumen yang diperlukan"],
    "the receipt for a road tax, as the office heads it": [
        "JABATAN PENGANGKUTAN JALAN MALAYSIA", "RESIT RASMI", "LESEN KENDERAAN MOTOR", ("No. Resit", "JPJ2025112000123"),
        ("No. Kenderaan", "WXY1234"), ("Nama", "AHMAD BIN ALI"), ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"),
        ("Jumlah", "RM 90.00"), "Resit ini adalah cetakan komputer"],
}


def test_a_look_alike_is_never_found_to_be_the_form_it_is_sent_as():
    """What a reader can make of a page it is told to read is no evidence of what the page is: a
    paper that only resembles a form, sent with that form expected, is never answered with yes."""
    met = {(what, kind): said(described(cells(lines), expect=[kind]))
           for what, lines in LOOKALIKES.items() for kind in extract.STRICT_KINDS}
    assert {key: found for key, found in met.items() if found[2] is True or found[0] in extract.STRICT_KINDS} == {}
    # nor as text without places (a Word file, a vision model's reading), where no form's test can look at all
    bare = {(what, kind): said(described(typed([c if isinstance(c, str) else " ".join(c) for c in lines]), expect=[kind]))
            for what, lines in LOOKALIKES.items() for kind in extract.STRICT_KINDS}
    assert {key: found for key, found in bare.items() if found[2] is True or found[0] in extract.STRICT_KINDS} == {}
    # a paper about a policy says what it is in its heading, and is that for the caller who expects it
    for what, kind in (("an insurer's debit note", "debit_note"), ("an insurer's official receipt", "receipt"),
                       ("a workshop's invoice for a claim repair", "invoice")):
        assert said(described(cells(LOOKALIKES[what]), expect=[kind])) == (kind, "heading", True), what
        assert said(described(cells(LOOKALIKES[what]), expect=["motor_insurance"])) == (kind, "heading", False), what
    # one that carries no heading this service knows is nothing it can name: not what was expected, and not denied either
    for what, kind in (("an insurer's letter about the no-claim discount", "reference_letter"),
                       ("a lender's statement that quotes the policy", "loan_statement"),
                       ("an application to transfer the certificate", "ownership_transfer")):
        assert described(cells(LOOKALIKES[what]), expect=[kind])["matches_expected"] is not False, what
    # each reader does take at least one of them when told to (which is why its reading is no evidence)
    taken = {kind for kind, read in extract.FORMS.items() for lines in LOOKALIKES.values() if read([page(cells(lines))])}
    assert taken, "no look-alike is read by any reader: the test no longer shows what it is for"


def test_the_catalogue_says_how_each_kind_can_be_found(client, api_key):
    types = {t["type"]: t["identified_by"] for t in client.get("/v1/types", headers=api_key).json()["types"]}
    assert {k: types[k] for k in extract.STRICT_KINDS} == {k: ["form"] for k in extract.STRICT_KINDS}
    # a sales paper and a bank's statement that carry no heading are known by what they print: no more than words
    assert all(types[k] == ["heading", "words"] for k in (*extract.SALE_TYPES, "bank_statement"))
    assert types["payslip"] == ["heading"] and types["order"] == ["form", "heading"]  # an order slip is read by position
    assert types["utility_bill"] == types["driver_card"] == types["certificate"] == types["ssm_certificate"] == ["words"]
    # the ways of reading are no kinds, and a few kinds no page can show itself to be: none of these is ever "matched"
    assert {k for k, how in types.items() if how == []} == {"auto", "custom", "table", "table_grid", "card_statement",
                                                           "ewallet_statement", "supplier_statement", "contract", "business_card"}
    assert set(types) == set(extract.TYPES)
    # what the catalogue says is what the naming does: a kind found by its words is one the words can give
    assert all(extract.identified_by(k) == ["words"] for k in ("authorisation_letter", "bank_letter", "company_profile"))


# --- which papers have their fields read, and as what ---------------------------------------------
def reading(pages_of_lines, codes=()):
    """What service.recognise answers for made-up pages."""
    pages = [{"page": p["page"], "width": p["width"], "height": p["height"], "source": "ocr", "confidence": 0.99,
              "quality": {"sharp": True}, "text": engine.layout_text(p["lines"]) if p["lines"] else p["text"], "lines": p["lines"],
              "codes": list(codes), "list_marks": []} for p in as_pages(pages_of_lines)]
    return {"naming_pages": [{k: p[k] for k in ("page", "width", "height", "lines", "text")} for p in pages],
            "document_type": "not looked at", "document_label": None, "document_layout": None, "document_layout_label": None,
            "engine": "made-up", "kind": "image", "file": {"pages": len(pages)}, "page_count": len(pages), "pages": pages,
            "text": "\n\n".join(p["text"] for p in pages), "duration_ms": 1}


@pytest.fixture
def analysed(monkeypatch):
    """service.analyse on made-up pages; `.options` is what the reading was asked for."""
    def run(*pages_of_lines, want=("identify", "extract"), expect=None, answer_by=None, found=(), **options):
        def recognise(data, asked, max_pages):
            run.options, run.max_pages = asked, max_pages
            return reading(pages_of_lines, found)
        monkeypatch.setattr(service, "recognise", recognise)
        return service.analyse(b"-", {"detail": "lines", "codes": False, "engine": "standard", **options},
                               {"want": want, "expect": expect, "answer_by": answer_by}, 5)
    return run


def test_a_form_is_named_and_read_by_its_labels_in_one_go(analysed, fake_model):  # noqa: F811
    answers, prompts = fake_model
    out = analysed(cells(CERTIFICATE), expect=["vehicle_registration"])
    assert list(out) == ["want", "identify", "extract", "engine", "kind", "file", "page_count", "pages_read", "pages", "codes",
                         "einvoice", "duration_ms", "timings"]
    assert out["want"] == ["identify", "extract"] and said(out["identify"]) == ("vehicle_registration", "form", True)
    part = out["extract"]
    assert (part["status"], part["read_as"], part["read_by"], part["model_calls"]) == ("done", "vehicle_registration", "labels", 0)
    assert part["fields"]["plate_number"] == "WXY1234" and part["checks_passed"] is True and prompts == []
    assert sorted(part) == ["balance_columns_swapped", "checks", "checks_passed", "evidence", "fields", "model", "model_calls",
                            "not_found_in_text", "read_as", "read_by", "sources", "status", "truncated", "unreadable_dates"]
    # the name lives in one place: the extraction says what it read the paper as, never again what the paper is
    assert not {"document_type", "identified_type", "document_label", "document_layout"} & (set(part) | set(out))
    assert (out["engine"], out["kind"], out["page_count"], out["pages_read"], out["codes"], out["einvoice"]) == \
        ("made-up", "image", 1, 1, [], None)
    assert out["pages"] == [{"page": 1, "width": 1400, "height": 1200, "source": "ocr", "confidence": 0.99, "quality": {"sharp": True}}]
    # the file is read as one sent for its fields: every line, the codes, an order list's ticks, a long file's first pages
    assert {k: analysed.options[k] for k in ("detail", "codes", "naming_pages", "first_pages", "extract", "hint")} == \
        {"detail": "lines", "codes": "some", "naming_pages": True, "first_pages": True, "extract": "auto", "hint": None}


def test_what_is_wanted_is_what_is_answered(analysed, fake_model):  # noqa: F811
    answers, prompts = fake_model
    only = analysed(cells(INVOICE_LINES), want=("identify",))
    assert list(only)[:3] == ["want", "identify", "engine"] and "extract" not in only and "read" not in only
    assert said(only["identify"]) == ("invoice", "words", None) and prompts == []  # an invoice is named without the model
    assert analysed.options["extract"] is None
    text = analysed(cells(INVOICE_LINES), want=("identify", "read"), found=[{"type": "QRCode", "text": "x", "box": [[0, 0]] * 4}])
    assert list(text)[:4] == ["want", "identify", "read", "engine"] and "extract" not in text
    assert text["read"]["text"].startswith("ACME SUPPLIES SDN BHD") and len(text["read"]["pages"][0]["lines"]) == len(INVOICE_LINES)
    # the pages as a plain reading gives them: their codes only where codes were asked for, and never what is kept for the readers
    assert "codes" not in text["read"]["pages"][0] and "list_marks" not in text["read"]["pages"][0]
    assert text["codes"] == [{"page": 1, "type": "QRCode", "text": "x", "box": [[0, 0]] * 4}]  # found all the same, and said once
    bare = analysed(cells(INVOICE_LINES), want=("identify", "read"), detail="text", codes=True)
    assert "lines" not in bare["read"]["pages"][0] and "codes" in bare["read"]["pages"][0] and analysed.options["codes"] is True
    assert analysed.options["detail"] == "lines"  # the lines are needed to name the paper, whatever the answer shows of them
    answers.append(dict(INVOICE))
    whole = analysed(cells(INVOICE_LINES), want=("identify", "read", "extract"))
    assert list(whole)[:4] == ["want", "identify", "extract", "read"] and whole["extract"]["read_as"] == "invoice"
    # what the document is does not depend on what else was asked for
    assert only["identify"] == text["identify"] == whole["identify"]


def test_a_paper_that_says_it_is_something_else_is_not_read_as_what_was_expected(analysed, fake_model):  # noqa: F811
    answers, prompts = fake_model
    out = analysed(ROAD_TAX, expect=["vehicle_registration"])
    assert said(out["identify"]) == ("road_tax", "form", False)
    assert out["extract"] == {"status": "skipped", "reason": "not_expected"}
    out = analysed(cells(HEADED), expect=["driver_card", "certificate"])  # and the model is not kept busy with it
    assert out["extract"] == {"status": "skipped", "reason": "not_expected"} and prompts == []
    # nothing expected: the same paper is read as what it is
    out = analysed(ROAD_TAX)
    assert (out["extract"]["status"], out["extract"]["read_as"], out["extract"]["fields"]["plate_number"]) == ("done", "road_tax", "WXY1234")


def test_a_paper_that_does_not_say_what_it_is_is_read_on_the_callers_word_and_said_to_be(analysed, fake_model):  # noqa: F811
    answers, prompts = fake_model
    answers.append({"card_number": "EH123456", "holder_name": "TAN MEI LING"})
    out = analysed(cells(LETTER), expect=["driver_card"])
    assert said(out["identify"]) == (None, None, None) and out["identify"]["reason"] == "not_recognised"
    assert (out["extract"]["status"], out["extract"]["read_as"], out["extract"]["read_by"]) == ("done", "driver_card", "model")
    assert out["extract"]["fields"]["card_number"] == "EH123456" and len(prompts) == 1
    # a look-alike of a form, expected to be that form: its reader takes it on its looser test, and the answer does not call it the form
    lookalike = cells(LOOKALIKES["a bank's release letter"])
    out = analysed(lookalike, expect=["vehicle_registration"])
    assert said(out["identify"]) == (None, None, None) and out["identify"]["layout"] is None
    assert (out["extract"]["status"], out["extract"]["read_as"], out["extract"]["read_by"]) == ("done", "vehicle_registration", "labels")
    # another kind's words leave it open, so it is still read as what was expected
    answers.append({"card_number": None})
    out = analysed(cells(PERMISSION), expect=["driver_card"])
    assert said(out["identify"]) == ("authorisation_letter", "words", None) and out["extract"]["read_as"] == "driver_card"


def test_among_several_expected_kinds_the_paper_is_read_as_the_one_it_is(analysed, fake_model):  # noqa: F811
    answers, prompts = fake_model
    out = analysed(DRIVING, expect=["vocational_licence", "driving_licence"])
    assert said(out["identify"]) == ("driving_licence", "form", True)
    assert (out["extract"]["read_as"], out["extract"]["read_by"]) == ("driving_licence", "labels")
    answers.append({"title": "SIJIL KEHADIRAN"})
    out = analysed(cells(COURSE), expect=["driver_card", "certificate"])  # found by its words
    assert said(out["identify"]) == ("certificate", "words", True) and out["extract"]["read_as"] == "certificate"
    # it does not say which it is: the first expected kind whose reader can read it ...
    lookalike = cells(LOOKALIKES["a bank's release letter"])
    out = analysed(lookalike, expect=["road_tax", "vehicle_registration", "driver_card"])
    assert said(out["identify"]) == (None, None, None) and out["extract"]["read_as"] == "vehicle_registration"
    # ... else the expected kind whose own words it uses, though another kind's fit it better ...
    assert extract.choose(["driver_card", "authorisation_letter"], [page(cells(PERMISSION))], ["\n".join(PERMISSION)]) == "authorisation_letter"
    assert extract.choose(["certificate", "driver_card"], [typed(CARD)], ["\n".join(CARD)]) == "driver_card"
    # ... else it is not read at all: reading it as the first of them would be a guess
    out = analysed(cells(LETTER), expect=["driver_card", "certificate"])
    assert out["extract"] == {"status": "skipped", "reason": "cannot_tell_which"} and len(prompts) == 1


def test_which_of_several_kinds_a_paper_is_read_as_does_not_hang_on_their_order(analysed, fake_model):  # noqa: F811
    answers, prompts = fake_model
    notice = cells(["JABATAN PENGANGKUTAN JALAN MALAYSIA", "NOTIS", "WXY 1234", "Lesen Kenderaan Motor tamat tempoh",
                    "Tawaran ini sah sehingga 26/03/2026"])
    pages, texts = [page(notice)], ["\n".join(ln["text"] for ln in notice)]
    assert extract.FORMS["road_tax"](pages) and extract.FORMS["vehicle_inspection"](pages)  # two readers take the page
    assert extract.choose(["road_tax", "vehicle_inspection"], pages, texts) is None
    assert extract.choose(["vehicle_inspection", "road_tax"], pages, texts) is None
    assert extract.choose(["driver_card", "road_tax"], pages, texts) == "road_tax"  # one reader does: that one
    for order in (["road_tax", "vehicle_inspection"], ["vehicle_inspection", "road_tax"]):
        assert analysed(notice, expect=order)["extract"] == {"status": "skipped", "reason": "cannot_tell_which"}
    # as many words of one kind as of the other: no answer either
    tie = ["NORTHWIND BANK BERHAD", "TO WHOM IT MAY CONCERN", "BANK CONFIRMATION",
           "The account holder AHMAD BIN ALI placed a fixed deposit.", "Tenure : 12 months", "Maturity : 01/12/2027"]
    assert extract.choose(["bank_letter", "fixed_deposit_advice"], [typed(tie)], ["\n".join(tie)]) is None
    assert extract.choose(["fixed_deposit_advice", "bank_letter"], [typed(tie)], ["\n".join(tie)]) is None
    assert prompts == []


def test_the_fields_come_from_the_page_the_document_was_named_by(analysed, fake_model):  # noqa: F811
    """A reader takes the first page it can follow, on a looser test than the one a page is named
    by. Another paper in front of the form that the looser test takes must not give its values."""
    answers, prompts = fake_model
    old_receipt = cells(["JABATAN PENGANGKUTAN JALAN MALAYSIA", "RESIT RASMI", "LESEN KENDERAAN MOTOR", ("No. Resit", "JPJ2022112000123"),
                         "ABC5678", ("Nama", "SITI BINTI OMAR"), ("Tarikh Mula", "20/11/2021"), ("Tarikh Luput", "19/11/2022"),
                         ("Jumlah", "RM 90.00"), "Resit ini adalah cetakan komputer"])
    assert extract.FORMS["road_tax"]([page(old_receipt)])["fields"]["plate_number"] == "ABC5678"  # the reader does take it
    out = analysed(old_receipt, ROAD_TAX, expect=["road_tax"])
    assert said(out["identify"]) == ("road_tax", "form", True) and out["identify"]["page"] == 2
    for out in (out, analysed(old_receipt, ROAD_TAX)):  # and with nothing expected, where the file is read as the form it holds
        fields = out["extract"]["fields"]
        assert out["extract"]["read_as"] == "road_tax" and out["extract"]["sources"]["plate_number"]["page"] == 2
        assert (fields["plate_number"], fields["period_start"], fields["expiry_date"]) == ("WXY1234", "2023-07-01", "2024-06-30")
    # a pass in front of an inspection report
    season_pass = cells(["NORTHWIND PARKING SDN BHD", "SEASON PASS", "ABC 5678", "VALID UNTIL 31 DEC 2027"])
    out = analysed(page(season_pass, 1, 1920, 2560), wide(REPORT, 2), expect=["vehicle_inspection"])
    assert said(out["identify"]) == ("vehicle_inspection", "form", True) and out["extract"]["fields"]["plate_number"] == "WXY1234"
    # the form alone, and the form in front, are read as before
    assert analysed(ROAD_TAX, expect=["road_tax"])["extract"]["fields"]["plate_number"] == "WXY1234"
    assert analysed(ROAD_TAX, old_receipt, expect=["road_tax"])["extract"]["fields"]["plate_number"] == "WXY1234"
    assert prompts == []


def test_a_part_that_cannot_be_had_is_said_in_its_place(analysed, monkeypatch):
    blank = analysed(page([]), want=("identify", "read", "extract"), expect=["vehicle_registration"])
    assert blank["identify"]["reason"] == "no_text" and blank["read"]["text"] == ""
    assert blank["extract"] == {"status": "failed", "error": "no_text", "retryable": False,
                                "message": "no text was found in the document, so there is nothing to extract"}

    def down(system, user, schema):
        raise ApiError(503, "extraction_unavailable", "the model server on this machine is not answering")
    monkeypatch.setattr(llm, "chat_json", down)
    out = analysed(cells(CARD), expect=["driver_card"])
    assert said(out["identify"]) == ("driver_card", "words", True)  # what the paper is needs no model
    assert out["extract"] == {"status": "failed", "error": "extraction_unavailable", "retryable": True,
                              "message": "the model server on this machine is not answering"}
    # a form is read by its labels all the same
    assert analysed(cells(CERTIFICATE), expect=["vehicle_registration"])["extract"]["status"] == "done"
    # a reading that fails is the whole call's failure, as everywhere else

    def unreadable(data, options, max_pages):
        raise ApiError(415, "unsupported_file", "not a file this service reads")
    monkeypatch.setattr(service, "recognise", unreadable)
    with pytest.raises(ApiError) as failed:
        service.analyse(b"-", {}, {"want": ("identify",), "expect": None}, 5)
    assert failed.value.code == "unsupported_file"


# --- the time the model is given --------------------------------------------------------------------
def test_the_models_part_is_given_until_a_set_moment_and_no_longer(analysed, monkeypatch):
    left = []

    def chat_json(system, user, schema):
        left.append(llm.time_left())
        return {"card_number": "EH123456"}
    monkeypatch.setattr(llm, "chat_json", chat_json)
    out = analysed(cells(CARD), expect=["driver_card"], answer_by=time.monotonic() + 50)
    assert out["extract"]["status"] == "done" and 45 < left[0] <= 50
    assert llm.time_left() is None  # the moment was this request's own
    analysed(cells(CARD), expect=["driver_card"])
    assert left[1] is None  # no moment set: as long as the model's own limit allows


class Answer:
    status_code = 200

    def __init__(self, fields):
        self.fields = fields

    def json(self):
        import json
        return {"message": {"content": json.dumps(self.fields)}}


def test_the_model_is_not_asked_past_the_moment_and_the_wait_for_its_turn_counts(monkeypatch):
    posted = []

    def post(url, json=None, timeout=None):
        posted.append(timeout)
        return Answer({"a": 1})
    monkeypatch.setattr(llm.httpx, "post", post)
    limit = get_settings().llm_timeout_seconds
    assert llm.chat_json("s", "u", {}) == {"a": 1} and posted == [limit]  # no moment: the model's own limit, as before
    llm.answer_by(time.monotonic() + 20)
    try:
        assert llm.chat_json("s", "u", {}) == {"a": 1} and 19 < posted[1] <= 20  # what is left, where that is less
        llm.answer_by(time.monotonic() + 10 * limit)
        llm.chat_json("s", "u", {})
        assert posted[2] == limit
        llm.answer_by(time.monotonic() - 1)
        with pytest.raises(ApiError) as late:
            llm.chat_json("s", "u", {})
        assert (late.value.status, late.value.code) == (504, "extraction_timeout") and len(posted) == 3  # not asked at all
        # another request has the model: the wait for it ends at the moment too, and its turn is not taken from it
        busy, free = threading.Event(), threading.Event()

        def other():
            with llm._lock:
                busy.set()
                free.wait(5)
        holder = threading.Thread(target=other)
        holder.start()
        busy.wait(5)
        llm.answer_by(time.monotonic() + 0.2)
        began = time.monotonic()
        with pytest.raises(ApiError) as waited:
            llm.chat_json("s", "u", {})
        assert waited.value.code == "extraction_timeout" and 0.15 < time.monotonic() - began < 2 and len(posted) == 3
        assert llm._lock.locked()  # still the other request's
        free.set()
        holder.join(5)
        llm.answer_by(time.monotonic() + 20)
        assert llm.chat_json("s", "u", {}) == {"a": 1} and not llm._lock.locked()  # and the model is free again afterwards
    finally:
        llm.answer_by(None)

    def slow(url, json=None, timeout=None):
        raise llm.httpx.ReadTimeout("too slow")
    monkeypatch.setattr(llm.httpx, "post", slow)
    with pytest.raises(ApiError) as timed_out:
        llm.chat_json("s", "u", {})
    assert timed_out.value.code == "extraction_timeout" and not llm._lock.locked()


def test_a_second_try_that_cannot_be_had_does_not_lose_the_first_answer(monkeypatch):
    wrong = {**INVOICE, "total": 153.54}  # the sums do not work out: the model is asked once more
    lines = page(cells(INVOICE_LINES))
    texts = [engine.layout_columns(lines["lines"])]
    asked = []

    def fails_second(system, user, schema):
        asked.append(user)
        if len(asked) > 1:
            raise ApiError(504, "extraction_timeout", "the model took too long; try fewer pages or queue a job")
        return dict(wrong)
    monkeypatch.setattr(llm, "chat_json", fails_second)
    out = extract.run([lines], texts, "invoice")
    assert len(asked) == 2 and out["model_calls"] == 1 and out["fields"]["total"] == 153.54 and out["checks_passed"] is False
    # with less time left than the first reading took, the second is not begun
    asked.clear()

    def slow_first(system, user, schema):
        asked.append(user)
        time.sleep(0.3)
        return dict(wrong)
    monkeypatch.setattr(llm, "chat_json", slow_first)
    llm.answer_by(time.monotonic() + 0.5)
    try:
        out = extract.run([lines], texts, "invoice")
    finally:
        llm.answer_by(None)
    assert len(asked) == 1 and out["model_calls"] == 1 and out["checks_passed"] is False
    # with time enough, or no moment set, it is asked again as before; a better second answer is the one kept
    asked.clear()
    answers = [dict(wrong), dict(INVOICE)]
    monkeypatch.setattr(llm, "chat_json", lambda system, user, schema: (asked.append(user), answers.pop(0))[1])
    out = extract.run([lines], texts, "invoice")
    assert len(asked) == 2 and out["model_calls"] == 2 and out["checks_passed"] is True and "failed these checks" in asked[1]


# --- what a caller may send ------------------------------------------------------------------------
def test_expected_kinds_are_kinds_of_document_and_no_more_than_ten():
    assert extract.clean_expect([]) is None
    assert extract.clean_expect(["road_tax", "mykad", "road_tax"]) == ["road_tax", "mykad"]  # each once, in the order given
    for bad in (["geran"], ["auto"], ["custom"], ["table"], ["table_grid"], ["road_tax", "other"], ["vehicle_grant"]):
        with pytest.raises(ApiError) as refused:
            extract.clean_expect(bad)
        assert (refused.value.status, refused.value.code) == (422, "bad_expect") and "GET /v1/types" in refused.value.message
    with pytest.raises(ApiError) as refused:  # what was sent is said back with nothing in it but what a kind's name can hold
        extract.clean_expect(["<script>alert(1)</script>" + "x" * 500])
    assert "<" not in refused.value.message and len(refused.value.message) < 250
    kinds = [k for k in extract.TYPES if k not in extract.WAYS_OF_READING]
    assert extract.clean_expect(kinds[:10]) == kinds[:10]
    with pytest.raises(ApiError) as refused:
        extract.clean_expect(kinds[:11])
    assert "at most 10" in refused.value.message


def test_what_is_wanted_is_said_with_three_words():
    assert service.clean_want([], False) == ("identify", "extract")  # nothing said: the name and the fields
    assert service.clean_want(["identify"], True) == ("identify",)
    assert service.clean_want(["read"], True) == ("identify", "read")  # the name is always given
    assert service.clean_want(["extract", "read", "extract"], True) == ("identify", "read", "extract")
    for bad in ([], ["text"], ["identify", "fields"]):
        with pytest.raises(ApiError) as refused:
            service.clean_want(bad, True)
        assert (refused.value.status, refused.value.code) == (422, "bad_want")


def _own(lines, tag):
    """The same picture, with a note in the file that no reader looks at, so its bytes are this test's alone."""
    import io
    from PIL import Image, PngImagePlugin
    info = PngImagePlugin.PngInfo()
    info.add_text("test", tag)
    out = io.BytesIO()
    Image.open(io.BytesIO(synth.image_bytes(lines))).save(out, "PNG", pnginfo=info)
    return out.getvalue()


def send(client, key, lines, path="/v1/analyse", **data):
    picture = lines if isinstance(lines, bytes) else synth.image_bytes(lines)
    return client.post(path, files={"file": ("d.png", picture, "image/png")}, data=data, headers=key)


def test_a_request_that_cannot_be_answered_is_refused_before_anything_is_read(client, api_key, monkeypatch):
    def never(*a, **k):
        raise AssertionError("the file was read")
    monkeypatch.setattr(service, "analyse", never)
    refused = {
        "bad_expect": [{"expect": "geran"}, {"expect": "auto"}, {"expect": "road_tax,custom"}, {"expect": '["road_tax", 3]'},
                       {"expect": "[road_tax"}, {"expect": ",".join(k for k in extract.TYPES[1:12])}],
        "bad_want": [{"want": "fields"}, {"want": ""}, {"want": "identify,everything"}, {"want": "[1]"}],
        "bad_request": [{"type": "road_tax"}, {"document_type": "road_tax"}, {"split": "true"}, {"fields": "a,b"},
                        {"include_text": "true"}],
        "bad_task": [{"task": "table", "engine": "glm"}, {"task": "nonsense"}],
        "bad_engine": [{"engine": "nonsense"}], "bad_detail": [{"detail": "words"}],
    }
    for code, bodies in refused.items():
        for data in bodies:
            r = send(client, api_key, b"not looked at", **data)
            assert (r.status_code, r.json()["error"]) == (422, code), (data, r.text)
    # each refusal of another call's option says what this call takes instead
    said_instead = {name: send(client, api_key, b"-", **{name: "x"}).json()["message"] for name in ("type", "document_type", "include_text")}
    assert "'expect'" in said_instead["type"] and "POST /v1/extract" in said_instead["type"]
    assert "'expect'" in said_instead["document_type"] and "want=read" in said_instead["include_text"]
    # the same in JSON; a list where one value belongs is refused, here and on the other calls
    file = base64.b64encode(b"not looked at").decode()
    for body, code in (({"expect": ["geran"]}, "bad_expect"), ({"expect": {"road_tax": True}}, "bad_expect"), ({"want": []}, "bad_want"),
                       ({"want": ["read", 1]}, "bad_want"), ({"detail": ["lines"]}, "bad_request"), ({"pages": {"from": 1}}, "bad_request")):
        r = client.post("/v1/analyse", json={"file": file, **body}, headers=api_key)
        assert (r.status_code, r.json()["error"]) == (422, code), (body, r.text)
    for path in ("/v1/ocr", "/v1/extract", "/v1/jobs"):
        r = client.post(path, json={"file": file, "detail": ["lines"]}, headers=api_key)
        assert (r.status_code, r.json()["error"]) == (422, "bad_request"), path
    # a key, as every call, under both spellings; and the limits on the file itself, sent either way
    for path in ("/v1/analyse", "/v1/analyze"):
        for headers in ({}, {"X-API-Key": "ok_not-a-key-this-service-gave-out"}):
            assert client.post(path, files={"file": ("d.png", b"x", "image/png")}, headers=headers).status_code == 401, path
            assert client.post(path, json={"file": file}, headers=headers).status_code == 401, path
        for empty in ({"files": {"file": ("d.png", b"", "image/png")}}, {"json": {"file": ""}}):
            r = client.post(path, headers=api_key, **empty)
            assert (r.status_code, r.json()["error"]) == (422, "bad_request"), (path, r.text)
    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    for large in ({"files": {"file": ("d.png", b"x" * 70000, "image/png")}}, {"json": {"file": base64.b64encode(b"x" * 70000).decode()}},
                  {"files": {"file": ("d.png", b"x", "image/png")}}, {"json": {"file": file}}):
        r = client.post("/v1/analyse", headers=api_key, **large)
        assert (r.status_code, r.json()["error"]) == (413, "too_large"), r.text


def test_what_is_sent_is_bounded_before_anything_is_looked_up_or_read(client, api_key, monkeypatch):
    def never(*a, **k):
        raise AssertionError("the file was read")
    monkeypatch.setattr(service, "analyse", never)
    monkeypatch.setattr(service, "run", never)
    file = base64.b64encode(b"not looked at").decode()
    deep = "[" * 1000 + "]" * 1000  # as deep as a value of the length allowed can nest
    for name in ("expect", "want"):
        for value in ("road_tax," * 250, ",".join("x" * 201), deep, "[" + deep, '["read", ["identify"]]', '[{"read": true}]', "[1]"):
            r = send(client, api_key, b"-", **{name: value})
            assert (r.status_code, r.json()["error"]) == (422, "bad_" + name), (name, value[:30], r.text)
        for value in (["road_tax"] * 201, "x" * 2001, [["road_tax"]], {"road_tax": True}, True, [None]):
            r = client.post("/v1/analyse", json={"file": file, name: value}, headers=api_key)
            assert (r.status_code, r.json()["error"]) == (422, "bad_" + name), (name, str(value)[:30], r.text)
    # the names a refusal quotes are cut down to what a kind's name may hold
    said_back = send(client, api_key, b"-", expect='<script>alert(1)</script>,' + "y" * 300).json()["message"]
    assert "<" not in said_back and "y" * 41 not in said_back
    # a body that is no object, has no file in it, or nests deeper than its reader goes: refused, on every call that takes a file
    nested = b'{"file": "' + file.encode() + b'", "expect": ' + b"[" * 100_000 + b"]" * 100_000 + b"}"
    for path in ("/v1/analyse", "/v1/ocr", "/v1/extract", "/v1/jobs", "/v1/searchable"):
        for body in (nested, b"[" * 100_000, b'["a"]', b'"text"', b"7", b"null", b'{"file": ["a"]}', b'{"file": 7}', b'{"pages": "1"}',
                     b'{"file": "not base64!"}', b"{"):
            r = client.post(path, content=body, headers={**api_key, "Content-Type": "application/json"})
            assert (r.status_code, r.json()["error"]) == (422, "bad_request"), (path, body[:30], r.text)
    # an option that is read as text may be a number in JSON; anything else in its place is refused, not broken on
    for path in ("/v1/analyse", "/v1/ocr", "/v1/extract", "/v1/jobs"):
        for name in ("pages", "detail", "engine", "task", "type"):
            for value in ([1], {"from": 1}, True):
                r = client.post(path, json={"file": file, name: value}, headers=api_key)
                assert (r.status_code, r.json()["error"]) == (422, "bad_request"), (path, name, value, r.text)
                assert r.json()["message"] == f"'{name}' takes text or a number"
        for body, code in (({"detail": 5}, "bad_detail"), ({"engine": 3}, "bad_engine")):
            r = client.post(path, json={"file": file, **body}, headers=api_key)
            assert (r.status_code, r.json()["error"]) == (422, code), (path, body, r.text)
    # a form of more than one file or more than 20 other fields is refused with what a form may hold
    r = client.post("/v1/analyse", files=[("file", ("a.png", b"x", "image/png")), ("other", ("b.png", b"x", "image/png"))], headers=api_key)
    assert (r.status_code, r.json()["error"]) == (422, "bad_request") and "at most 20 other fields" in r.json()["message"]
    r = send(client, api_key, b"-", **{f"field{n}": "x" for n in range(21)})
    assert (r.status_code, r.json()["error"]) == (422, "bad_request") and "one file" in r.json()["message"]


def test_a_number_for_the_pages_is_read_as_the_text_it_would_be_in_a_form(client, api_key, monkeypatch):
    seen = []

    def run(data, options, max_pages):
        seen.append((options["pages"], options["detail"]))
        raise ApiError(422, "no_more", "this test looks at the request only")
    monkeypatch.setattr(service, "run", run)
    file = base64.b64encode(b"-").decode()
    for path in ("/v1/ocr", "/v1/extract"):
        assert client.post(path, json={"file": file, "pages": 2, "detail": "text"}, headers=api_key).json()["error"] == "no_more"
    assert seen == [("2", "text")] * 2
    # a number that is no page is refused as the same text is in a form: when the file is opened and its pages are known
    monkeypatch.undo()
    picture = base64.b64encode(synth.image_bytes(["HELLO"])).decode()
    for path in ("/v1/ocr", "/v1/analyse"):
        for pages in (1.5, 10 ** 30, -1, 0):
            r = client.post(path, json={"file": picture, "pages": pages}, headers=api_key)
            assert (r.status_code, r.json()["error"]) == (422, "bad_pages"), (path, pages, r.text)


def test_the_file_as_sent_and_its_password_go_no_further_than_the_opening(client, api_key, monkeypatch):
    locked = (Path(__file__).parent / "pictures" / "locked.pdf").read_bytes()
    as_form = {"files": {"file": ("p.pdf", locked, "application/pdf")}}
    as_json = {"json": {"file": base64.b64encode(locked).decode()}}
    r = client.post("/v1/analyse", headers=api_key, **as_form)
    assert (r.status_code, r.json()["error"]) == (422, "pdf_protected") and "pdf_password" in r.json()["message"]
    wrong = client.post("/v1/analyse", data={"pdf_password": "salah"}, headers=api_key, **as_form)
    assert (wrong.status_code, wrong.json()["error"]) == (422, "pdf_protected")
    for ok in (client.post("/v1/analyse", data={"pdf_password": "rahsia123", "want": "identify,read"}, headers=api_key, **as_form),
               client.post("/v1/analyze", json={**as_json["json"], "pdf_password": "rahsia123", "want": ["read"]}, headers=api_key)):
        assert ok.status_code == 200, ok.text
        assert "baki akhir RM 1,250.80" in ok.json()["read"]["text"] and "rahsia123" not in ok.text
    # what the reading is handed: the file opened, and options that hold neither the file nor the password
    handed = []

    def analyse(data, options, asked, max_pages):
        handed.append((data, options, asked))
        raise ApiError(422, "no_more", "this test looks at the request only")
    monkeypatch.setattr(service, "analyse", analyse)
    client.post("/v1/analyse", data={"pdf_password": "rahsia123", "expect": "bank_statement"}, headers=api_key, **as_form)
    client.post("/v1/analyse", json={**as_json["json"], "pdf_password": "rahsia123", "expect": ["bank_statement"]}, headers=api_key)
    assert len(handed) == 2
    for data, options, asked in handed:
        assert data != locked and data[:4] == b"%PDF"
        assert not {"file", "pdf_password"} & (set(options) | set(asked)) and "rahsia123" not in repr((options, asked))
        assert set(asked) == {"want", "expect", "answer_by"} and "expect" not in options and "want" not in options


def test_a_file_sent_in_a_form_is_kept_in_memory_whatever_its_size(client, api_key, monkeypatch):
    assert MultiPartParser.spool_max_size > get_settings().max_upload_bytes * 4 // 3 + 65536  # above the largest body let in
    to_disk = []
    rollover = tempfile.SpooledTemporaryFile.rollover

    def spy(self):
        to_disk.append(1)
        return rollover(self)
    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", spy)
    r = send(client, api_key, b"\x00" * (3 * 1024 * 1024), want="identify")  # larger than a form's file is kept in memory by default
    assert r.status_code in (415, 422) and r.json()["error"] != "too_large", r.text
    assert to_disk == []


def test_the_expected_kinds_and_what_is_wanted_may_be_sent_in_any_of_three_ways(client, api_key, monkeypatch):
    seen = []

    def analyse(data, options, asked, max_pages):
        seen.append((asked["expect"], asked["want"], options["pages"], options["detail"], options["codes"]))
        raise ApiError(422, "no_more", "this test looks at the request only")
    monkeypatch.setattr(service, "analyse", analyse)
    file = base64.b64encode(b"-").decode()
    both = (["driving_licence", "vocational_licence"], ("identify", "read"), None, "lines", False)
    send(client, api_key, b"-", expect=" Driving_Licence , vocational_licence,", want="read")  # commas, in any case
    send(client, api_key, b"-", expect=["driving_licence", "vocational_licence"], want=["read", "identify"])  # the field more than once
    send(client, api_key, b"-", expect='["driving_licence", "vocational_licence"]', want='["read"]')  # a JSON list in a form
    client.post("/v1/analyse", json={"file": file, "expect": both[0], "want": ["read"]}, headers=api_key)
    client.post("/v1/analyse", json={"file": file, "expect": "driving_licence,vocational_licence", "want": "read"}, headers=api_key)
    assert seen == [both] * 5
    # nothing expected and nothing asked for: the name and the fields
    send(client, api_key, b"-")
    send(client, api_key, b"-", expect="", external_ref="x")
    client.post("/v1/analyse", json={"file": file, "expect": [], "want": None}, headers=api_key)
    assert seen[5:] == [(None, ("identify", "extract"), None, "lines", False)] * 3
    # the reading options are the other calls' own; a number sent in JSON is the text it would be in a form
    client.post("/v1/analyse", json={"file": file, "pages": 2, "detail": "text", "codes": True, "want": "identify"}, headers=api_key)
    assert seen[8] == (None, ("identify",), "2", "text", True)


# --- through the service, with the reader -----------------------------------------------------------
def test_one_call_names_a_picture_checks_it_and_reads_it(client, api_key, need_engine, fake_model):  # noqa: F811
    answers, prompts = fake_model
    # a picture of its own (other tests send the same lines), so that "seen before" is this test's to say
    r = send(client, api_key, _own(CERTIFICATE, "one-call"), expect="vehicle_registration", external_ref="grant-1")
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body) == ["want", "identify", "extract", "engine", "kind", "file", "page_count", "pages_read", "pages", "codes",
                          "einvoice", "duration_ms", "timings", "duplicate_file_first_seen"]
    assert body["identify"] == {
        "type": "vehicle_registration", "label": VEHICLE_LABEL, "layout": "vehicle_ownership_certificate",
        "layout_label": extract.layout_label("vehicle_registration", "vehicle_ownership_certificate"), "named_by": "form", "page": 1,
        "reason": None, "expected": ["vehicle_registration"], "matches_expected": True, "also": []}
    part = body["extract"]
    assert (part["status"], part["read_as"], part["read_by"], part["model_calls"]) == ("done", "vehicle_registration", "labels", 0)
    assert (part["fields"]["plate_number"], part["fields"]["chassis_number"]) == ("WXY1234", "PM2B301S009912345")
    assert part["corrected_from_memory"] == {} and part["duplicate"] == {"same_document_first_seen": None}
    assert (body["kind"], body["page_count"], body["pages_read"], body["duplicate_file_first_seen"]) == ("image", 1, 1, None)
    assert prompts == [] and "read" not in body
    # the record of documents read has its line, under what the paper was found to be
    row = client.get("/v1/documents?external_ref=grant-1", headers=api_key).json()["documents"][0]
    assert (row["document_type"], row["document_label"], row["pages"], row["how"]) == ("vehicle_registration", VEHICLE_LABEL, 1, "sync")
    # the other spelling is the same call; the same file again is said to have come before
    again = send(client, api_key, _own(CERTIFICATE, "one-call"), path="/v1/analyze", expect="vehicle_registration", want="identify,read").json()
    assert again["identify"] == body["identify"] and "extract" not in again and again["duplicate_file_first_seen"] is not None
    assert "SIJIL PEMILIKAN KENDERAAN" in again["read"]["text"] and again["read"]["pages"][0]["lines"]
    paths = client.get("/openapi.json").json()["paths"]
    assert "/v1/analyse" in paths and "/v1/analyze" not in paths
    properties = paths["/v1/analyse"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]["properties"]
    assert {"file", "expect", "want", "pages", "external_ref"} <= set(properties) and not {"type", "split", "document_type"} & set(properties)


def test_the_wrong_paper_is_told_from_the_right_one_without_the_model(client, api_key, need_engine, fake_model):  # noqa: F811
    answers, prompts = fake_model
    wrong = send(client, api_key, HEADED, expect="vehicle_registration,road_tax", external_ref="wrong-1").json()
    assert said(wrong["identify"]) == ("invoice", "heading", False) and wrong["identify"]["label"] == "Invoice"
    assert wrong["extract"] == {"status": "skipped", "reason": "not_expected"} and prompts == []
    # the record says what the paper was found to be, not what was expected of it
    row = client.get("/v1/documents?external_ref=wrong-1", headers=api_key).json()["documents"][0]
    assert row["document_type"] == "invoice"
    # a picture with nothing on it: take it again
    blank = send(client, api_key, [], expect="vehicle_registration", external_ref="blank-1")
    assert blank.status_code == 200 and said(blank.json()["identify"]) == (None, None, None)
    assert blank.json()["identify"]["reason"] == "no_text" and blank.json()["extract"]["error"] == "no_text"
    row = client.get("/v1/documents?external_ref=blank-1", headers=api_key).json()["documents"][0]
    assert (row["document_type"], row["document_label"]) == (None, "Not recognised")


def test_a_paper_the_model_reads_is_named_whether_the_model_is_there_or_not(client, api_key, need_engine):
    out = send(client, api_key, CARD, expect="driver_card").json()  # nothing listens where the tests say the model is
    assert said(out["identify"]) == ("driver_card", "words", True)
    assert (out["extract"]["status"], out["extract"]["error"], out["extract"]["retryable"]) == ("failed", "extraction_unavailable", True)


def test_the_answer_is_in_by_the_set_time_whatever_the_model_does(client, api_key, need_engine, monkeypatch):
    monkeypatch.setattr(get_settings(), "analyse_seconds", 0.0)  # the time is up before the model can be asked
    posted = []
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: posted.append(a))
    out = send(client, api_key, CARD, expect="driver_card")
    assert out.status_code == 200 and said(out.json()["identify"]) == ("driver_card", "words", True)
    assert out.json()["extract"] == {"status": "failed", "error": "extraction_timeout", "retryable": True,
                                     "message": "the model took too long; try fewer pages or queue a job"}
    assert posted == []
    # a form needs no model, so no time either
    grant = send(client, api_key, CERTIFICATE, expect="vehicle_registration").json()
    assert grant["extract"]["status"] == "done" and grant["extract"]["fields"]["plate_number"] == "WXY1234"


def test_a_long_file_is_read_on_its_first_pages_and_the_expected_paper_found_behind_a_cover(client, api_key, need_engine, fake_model):  # noqa: F811
    pdf = synth.scanned_pdf([LETTER, CERTIFICATE, INVOICE_LINES])  # three pages; this server reads two at once
    r = client.post("/v1/analyse", files={"file": ("pack.pdf", pdf, "application/pdf")}, data={"expect": "vehicle_registration"},
                    headers=api_key)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["kind"], body["page_count"], body["pages_read"], [p["page"] for p in body["pages"]]) == ("pdf", 3, 2, [1, 2])
    assert said(body["identify"]) == ("vehicle_registration", "form", True) and body["identify"]["page"] == 2
    assert body["extract"]["read_as"] == "vehicle_registration" and body["extract"]["fields"]["plate_number"] == "WXY1234"
    # pages asked for by number are read as asked, and more of them than the server reads at once are refused as elsewhere
    last = client.post("/v1/analyse", files={"file": ("pack.pdf", pdf, "application/pdf")}, data={"pages": "3", "want": "identify"},
                       headers=api_key).json()
    assert said(last["identify"]) == ("invoice", "words", None) and (last["identify"]["page"], last["pages_read"]) == (3, 1)
    many = client.post("/v1/analyse", files={"file": ("pack.pdf", pdf, "application/pdf")}, data={"pages": "1-3"}, headers=api_key)
    assert (many.status_code, many.json()["error"]) == (422, "too_many_pages")
    # the other calls still refuse a long file sent whole
    plain = client.post("/v1/ocr", files={"file": ("pack.pdf", pdf, "application/pdf")}, headers=api_key)
    assert (plain.status_code, plain.json()["error"]) == (422, "too_many_pages")


def test_a_reading_is_counted_once_and_a_correction_remembered_is_applied(client, need_engine, fake_model):  # noqa: F811
    answers, prompts = fake_model
    made = make_client(client, "analyse counts")
    key = {"X-API-Key": made["api_key"]}

    def counted():
        from tests.conftest import ADMIN
        row = next(c for c in client.get("/admin/api/clients", headers=ADMIN).json()["clients"] if c["id"] == made["id"])
        return row["requests"], row["pages"]
    assert counted() == (0, 0)
    assert send(client, key, CERTIFICATE, want="identify").status_code == 200
    assert counted() == (1, 1)
    assert send(client, key, b"this is no picture", want="identify").status_code in (415, 422)
    assert counted() == (2, 1)  # a file that cannot be read is counted as a request that failed
    r = client.post("/v1/corrections", json={"document_type": "vehicle_registration", "field": "owner_name",
                                             "original": "AHMAD BIN ALI", "corrected": "AHMAD BIN ALI BAKAR"}, headers=key)
    assert r.status_code == 201
    part = send(client, key, CERTIFICATE, expect="vehicle_registration").json()["extract"]
    assert part["fields"]["owner_name"] == "AHMAD BIN ALI BAKAR"
    assert part["corrected_from_memory"] == {"owner_name": {"from": "AHMAD BIN ALI", "to": "AHMAD BIN ALI BAKAR"}}


def usage_of(client_id):
    with session_scope() as db:
        return [(u.kind, u.ok, u.pages) for u in db.scalars(select(Usage).where(Usage.client_id == client_id).order_by(Usage.id))]


def test_fields_that_could_not_be_had_are_counted_as_a_failure_and_the_file_is_not_remembered(client, need_engine, monkeypatch):
    made = make_client(client, "analyse failures")
    key = {"X-API-Key": made["api_key"]}
    first = send(client, key, CARD, expect="driver_card", external_ref="card-1")  # nothing listens where the tests say the model is
    assert first.status_code == 200 and first.json()["extract"]["status"] == "failed"
    assert usage_of(made["id"]) == [("extract", False, 1)]  # a failure, with the page that was read all the same
    # the record has its line, for the paper was found to be something
    assert client.get("/v1/documents?external_ref=card-1", headers=key).json()["documents"][0]["document_type"] == "driver_card"
    # sent again as the answer says it may be: no duplicate of the sending that failed
    again = send(client, key, CARD, expect="driver_card").json()
    assert again["extract"]["status"] == "failed" and again["duplicate_file_first_seen"] is None
    with session_scope() as db:
        assert db.scalars(select(Seen).where(Seen.client_id == made["id"])).all() == []
    # asked only what it is, the same file is a reading that worked, and is remembered from then on
    named = send(client, key, CARD, expect="driver_card", want="identify").json()
    assert named["duplicate_file_first_seen"] is None and usage_of(made["id"])[-1] == ("sync", True, 1)
    monkeypatch.setattr(llm, "ready", lambda *a, **k: True)
    monkeypatch.setattr(llm, "chat_json", lambda system, user, schema: {"card_number": "EH123456", "holder_name": "TAN MEI LING"})
    done = send(client, key, CARD, expect="driver_card").json()
    assert done["extract"]["status"] == "done" and done["duplicate_file_first_seen"] is not None
    assert done["extract"]["duplicate"] == {"same_document_first_seen": None} and usage_of(made["id"])[-1] == ("extract", True, 1)
    # a paper that is not the one expected is a reading that worked: its fields were not asked of anything
    wrong = send(client, key, HEADED, expect="driver_card").json()
    assert wrong["extract"] == {"status": "skipped", "reason": "not_expected"} and usage_of(made["id"])[-1] == ("extract", True, 1)


def test_a_reader_that_breaks_loses_the_fields_and_not_what_the_document_is(analysed, monkeypatch, caplog):
    def breaks(pages, texts, kind, fields, look):
        raise ValueError("AHMAD BIN ALI 800101-14-5677")  # a fault may quote the page it was raised on
    monkeypatch.setattr(extract, "run", breaks)
    with caplog.at_level("WARNING"):
        out = analysed(cells(CERTIFICATE), want=("identify", "read", "extract"), expect=["vehicle_registration"])
    assert said(out["identify"]) == ("vehicle_registration", "form", True) and "SIJIL PEMILIKAN KENDERAAN" in out["read"]["text"]
    assert out["extract"] == {"status": "failed", "error": "extraction_failed", "retryable": False,
                              "message": "the fields of the document could not be read"}
    assert "ValueError" in caplog.text and "AHMAD" not in caplog.text and "5677" not in caplog.text
    assert llm.time_left() is None  # and the moment set for the model is not left standing for the next request


def test_a_paper_read_on_the_callers_word_goes_into_the_record_as_not_recognised(client, api_key, need_engine, monkeypatch):
    monkeypatch.setattr(llm, "ready", lambda *a, **k: True)
    monkeypatch.setattr(llm, "chat_json", lambda system, user, schema: {"card_number": "EH123456"})
    out = send(client, api_key, LETTER, expect="driver_card", external_ref="word-1").json()
    assert said(out["identify"]) == (None, None, None) and (out["extract"]["status"], out["extract"]["read_as"]) == ("done", "driver_card")
    row = client.get("/v1/documents?external_ref=word-1", headers=api_key).json()["documents"][0]
    assert (row["document_type"], row["document_label"]) == (None, "Not recognised")  # never what it was read as


def test_a_page_no_form_would_print_is_passed_over_in_a_moment():
    """A PDF's stored text may hold a line of any length and any number of lines. The inspection slip's
    test once took the square of such a page's length (a quarter of a minute for a line of 150,000
    characters); the bounds here are a tenth of that and ten times what the tests take."""
    long = page([_line for _line in cells(["PUSPAKOM", "PM2B301S009912345", ("PERAKUAN " * 20_000).strip()])])
    many = page(cells(["PUSPAKOM", "PM2B301S009912345"] + ["PERAKUAN"] * 20_000), h=30 * 20_010)
    for made in (long, many):
        started = time.perf_counter()
        assert not permits.is_inspection(made["lines"])
        assert time.perf_counter() - started < 3
    started = time.perf_counter()
    found = extract.describe([long], [long["text"]], ["vehicle_inspection"])
    assert said(found) == (None, None, None) and time.perf_counter() - started < 3
    # a line longer than any form prints is not given to a form's test, so the slip beside it is still found
    slip = cells(["PUSPAKOM", "PERAKUAN PEMERIKSAAN", "KOD PUSAT: 12", "WXY 1234", "PM2B301S009912345", "SAH SEHINGGA 01/01/2027"])
    assert extract.name_form([page(slip)]) == extract.name_form([page(slip + cells(["x" * (extract.MAX_LINE + 1)], widths=(50,)))])


def test_a_layout_is_only_ever_one_the_catalogue_lists(monkeypatch):
    for kind, (codes, told) in extract.LAYOUTS.items():
        monkeypatch.setitem(extract.LAYOUTS, kind, (codes, lambda lines: "a_code_of_its_own"))
    for kind, made in (("vehicle_registration", cells(CERTIFICATE)), ("road_tax", ROAD_TAX)):
        assert extract.layout_of(kind, [made if isinstance(made, dict) else page(made)]) is None


def test_several_kinds_expected_a_payslip_or_a_bill_with_no_heading_is_chosen_by_its_words():
    """A kind outside the catalogue is chosen by its own words too: a payslip by a payslip's, a utility's
    bill by a bill's (and only where it prints a word only a utility's bill prints)."""
    slip = [ln for ln in PAYSLIP_LINES if not ln.startswith("PAYSLIP")]
    for expect in (["payslip", "utility_bill"], ["utility_bill", "payslip"], ["payslip", "invoice"]):
        assert extract.choose(expect, [page(cells(slip))], ["\n".join(slip)]) == "payslip", expect
    bill = [ln for ln in BILL_LINES if ln != "Bil Elektrik"]
    for expect in (["utility_bill", "payslip"], ["invoice", "utility_bill"]):
        assert extract.choose(expect, [page(cells(bill))], ["\n".join(bill)]) == "utility_bill", expect
    # an invoice prints an amount due, a due date and an account number, which a utility's bill prints too: no bill
    asked = ["ACME SUPPLIES SDN BHD", "Account No: 3301", "Due Date: 30/04/2026", "Amount Due RM 135.54"]
    assert extract.choose(["utility_bill", "invoice"], [page(cells(asked))], ["\n".join(asked)]) is None


def test_choosing_by_words_counts_no_word_in_a_sentence_and_no_deduction_without_pay():
    """A letter that mentions net pay, EPF and SOCSO in a sentence is no payslip; a bank's lines of salary credits,
    EPF and SOCSO payments say no pay of a payslip's; a hardware invoice that sells cable per meter is no bill."""
    letter = ["Dear Sir,", "Your net pay, EPF and SOCSO will be credited as usual.", "Thank you."]
    assert extract.choose(["payslip", "invoice"], [page(cells(letter))], ["\n".join(letter)]) is None
    bank = ["SALARY CREDIT", "EPF CONTRIB", "SOCSO", "PCB PAYMENT"]
    assert extract.choose(["payslip", "receipt"], [page(cells(bank))], ["\n".join(bank)]) is None
    cable = ["Account No: 3301", "Due Date: 30/04/2026", "Cable 2.5mm per meter 10 x 2.00", "Amount Due RM 20.00"]
    assert extract.choose(["utility_bill", "invoice"], [page(cells(cable))], ["\n".join(cable)]) is None
    # a water bill names its meter by number or reading, and is chosen as a bill
    water = ["Account No: 3301", "Due Date: 30/04/2026", "No. Meter: 12AB3456", "Bacaan Meter 1234", "Amount Due RM 20.00"]
    assert extract.choose(["utility_bill", "invoice"], [page(cells(water))], ["\n".join(water)]) == "utility_bill"
