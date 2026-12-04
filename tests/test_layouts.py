"""Which version or layout of a document a reading was of: `document_layout`, a code that is given
only where a page itself shows it, never on what the page was read as. Every paper here is made up."""
from PIL import Image

from app import engine, extract, permits, roadtax, service, vehicle
from tests import synth
from tests.test_api import wait_for
from tests.test_extract import CERTIFICATE, DRIVING, INVOICE_LINES, MYKAD, PERMIT, ROAD_TAX, _at, _schedule, extract_image
from tests.test_extract import fake_model  # noqa: F401 - a fixture
from tests.test_naming import cells, page

CERT, CARD = "vehicle_ownership_certificate", "old_vehicle_registration_card"
DISC, DIGITAL = "road_tax_disc", "road_tax_digital"
REPORT_CODE, SLIP_CODE = "inspection_report", "inspection_windscreen_slip"


# --- made-up papers -------------------------------------------------------------------------------
def _tall(text, x, y, h=36):
    return _at(text, x, y, h)


def old_card(claim=("HAKMILIK DITUNTUT OLEH :NORTHWIND BANK BERHAD", "NO SIRI :123456789A1234"), stamp=None, seats="5",
             earlier=None, title="PERAKUAN PENDAFTARAN KENDERAAN", notes=()):
    """The registration card issued before the ownership certificate, laid out as it is printed: each value
    beside its label and a little above it, the owner's number and the weights at the right, the seats under
    a label of two lines, and at the foot the office's part with a financier's claim in a numbered row."""
    lines = [_tall("JABATAN PENGANGKUTAN JALAN MALAYSIA", 323, 157), _tall("Cawangan: 1234", 131, 163),
             _tall(title, 567, 225), _tall("No.Siri 7654321", 1385, 257), _tall("NO. PENDAFTARAN:BKV8821", 458, 297),
             _tall("850505015432", 1514, 389), _tall("SITI BINTI OMAR", 494, 407), _tall("Nama Pemunya", 156, 417),
             _tall("[MAL]", 1520, 424), _tall("Berdaftar", 156, 450),
             _tall("NO. 4 LORONG KENANGA", 493, 505), _tall("Alamat", 155, 522), _tall("81200 JOHOR BAHRU JOHOR", 496, 546),
             _tall("B.D.M/B.G.K", 1219, 610), _tall("4G15P123456", 496, 620), _tall("No. Enjin", 153, 634),
             _tall("PL1C22SNL8B123456", 497, 662), _tall("No. Casis", 153, 669), _tall("Berat Kerb", 1219, 680),
             _tall("PROTON", 494, 696), _tall("Buatan", 153, 707), _tall("B.T.M.", 1220, 717),
             _tall("SAGA 1.3", 493, 735), _tall("Nama Model", 150, 741), _tall("1332 S.P", 496, 770),
             _tall("Keupayaan Enjin", 150, 776), _tall("PETROL", 494, 808), _tall("Bahan Bakar", 149, 814),
             _tall("Warna", 150, 855), _tall("PERAK", 494, 850), _tall("PERSENDIRIAN", 493, 884),
             _tall("Kelas Kegunaan", 149, 889), _tall("Jenis Badan", 149, 925), _tall("MOTOKAR", 496, 923),
             _tall("Tahun Dibuat", 147, 962), _tall("2008", 497, 961), _tall("Tarikh Pendaftaran :", 147, 999),
             _tall("21/07/2008", 493, 993), _tall("Status Pemunya", 146, 1036), _tall("PERSENDIRIAN", 493, 1030),
             _tall("Muatan Tempat", 143, 1073), _tall("Duduk", 147, 1115)]
    lines += [_tall(seats, 496, 1114)] if seats else []
    lines += [_tall("Kadar Lesen", 144, 1151), _tall("Kenderaan Motor", 146, 1186), _tall("RM70.00", 494, 1225),
              _tall("Tandatangan Pemunya Berdaftar", 237, 1531), _tall("UNTUK KEGUNAAN PEJABAT", 768, 1603),
              _tall("PINDAAN BUTIRAN", 178, 1636), _tall("1.", 73, 1667), _tall("2.", 71, 1727), _tall("3.", 70, 1787)]
    if earlier:  # an entry made before the claim that counts, in the row above it
        lines += [_tall(earlier, 180, 1667)]
    if claim:
        lines += [_tall(claim[0], 180, 1727)] + ([_tall(claim[1], 903, 1730)] if len(claim) > 1 else [])
    lines += [stamp] if stamp else []
    return lines + [_tall(text, 80, 2100 + 44 * n) for n, text in enumerate(notes)]


def evoc(title=("Vehicle Ownership Certificate",), one_line=False):
    """The ownership certificate as the MyJPJ app shows it: the heading in English over the certificate's own
    Malay labels, one label for the chassis and the engine number, the address on five lines, no colour."""
    rows = [("No. Pendaftaran", "WXY1234"), ("No. ID", "800101145678"), ("Nama Pemunya Berdaftar", "AHMAD BIN ALI"),
            ("Alamat", "NO 12 JALAN MERANTI 3"), (None, "TAMAN MERANTI"), (None, "43000 KAJANG"), (None, "SELANGOR"),
            (None, "MALAYSIA"), ("No. Chasis / No. Enjin", "PM2B301S009912345 / 1NR7654321"),
            ("Buatan / Nama Model", "PERODUA / MYVI 1.5 AV"), ("Keupayaan Enjin", "1499SP"), ("Bahan Bakar", "PETROL"),
            ("Status Asal", "PEMASANGAN TEMPATAN"), ("Kelas Kegunaan", "PERSENDIRIAN-MOTOKAR INDIVIDU"),
            ("Jenis Badan / Tahun Dibuat", "MOTOKAR / 2024"), ("Tarikh Pendaftaran", "05/03/2024"),
            ("B.D.M. / B.G.K. / B.T.M.", None), ("Syarat Pendaftaran 1", None), ("Syarat Pendaftaran 2", None),
            ("Syarat Pendaftaran 3", None)]
    lines = [_at(t, 500, 30 + 40 * n) for n, t in enumerate(title)]
    for n, (label, value) in enumerate(rows):
        y = 40 + 40 * len(title) + 40 * n
        if one_line:
            lines.append(_at(f"{label} : {value or ''}" if label else value, 60 if label else 620, y))
            continue
        lines += [_at(label, 60, y), _at(":", 590, y)] if label else []
        lines += [_at(value, 620, y)] if value else []
    return lines


# the app's picture of the disc, with its word under it; and its screen of labels
ON_SCREEN = ROAD_TAX + [_at("BERKUATKUASA", 700, 900, 40)]
DETAILS = ["Semakan Lesen", "Kenderaan Motor (LKM)", "Keputusan Carian", ("Nama", "AHMAD BIN ALI"),
           ("Nombor Kad Pengenalan", "800101145678"), ("No Kenderaan", "WXY1234"), "NORTHWIND TAKAFUL AM BHD",
           ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"), "WXY1234", ("Tarikh Mula", "21/11/2025"),
           ("Tarikh Luput", "20/11/2026")]
RECEIPT = ["JABATAN PENGANGKUTAN JALAN MALAYSIA", "RESIT RASMI", "Bayaran Lesen Kenderaan Motor", "WXY1234",
           ("Tarikh Mula", "21/11/2025"), ("Tarikh Luput", "20/11/2026"), ("Jumlah", "RM 90.00")]
SUMMONS = ["JABATAN PENGANGKUTAN JALAN MALAYSIA", "NOTIS SAMAN", ("No. Saman", "AA12345678"), ("No. Kenderaan", "WXY 1234"),
           "WXY1234", "Lesen Kenderaan Motor tamat tempoh", ("Tarikh Luput", "30/06/2024"), ("Kadar Kompaun", "RM 150.00")]

REPORT = [_at("LAPORAN PEMERIKSAAN KENDERAAN", 400, 290, 60), _at("PUSPAKOM", 170, 400), _at("NO. KEPUTUSAN: A 3053923", 1260, 446),
          _at("PEMILIK", 166, 508), _at("AHMAD BIN ALI", 383, 506), _at("NO PENDAFTARAN", 167, 635), _at("WXY1234", 456, 632),
          _at("NO. ENJIN/MOTOR #", 167, 676), _at("S4PHVK6058", 457, 674), _at("BUATAN", 1024, 665), _at("PROTON", 1337, 661),
          _at("NO. CASIS #", 167, 718), _at("PL1BH6STRJG032754", 457, 715), _at("MODEL", 1023, 705),
          _at("PERSONA 1.6L CVT", 1338, 701), _at("TAHUN DIPERBUAT", 1026, 746), _at("2017", 1340, 742),
          _at("ODOMETER", 167, 790), _at("86,412 KM", 457, 788),
          _at("TARIKH PEMERIKSAAN", 1030, 907), _at("24-DEC-2023", 1344, 900), _at("JENIS PEMERIKSAAN", 1032, 948),
          _at("BERKALA SEMULA", 1347, 940), _at("KOD PUSAT", 1032, 988), _at("J01 PUSPAKOM JOHOR BAHRU", 1348, 980),
          _at("KEPUTUSAN: LULUS", 170, 1300)]
SLIP = [_at("PERAKUAN", 30, 180), _at("PEMERIKSAAN", 220, 70), _at("W031683303", 150, 204), _at("WXY1234", 190, 237),
        _at("PUSPA", 340, 232), _at("SAH SEHINGGA/VALID UNTIL", 96, 285), _at("BERKALA-05-NOV-2024", 65, 311),
        _at("RM 50.00", 54, 376), _at("1TRA670040", 166, 391), _at("PN1JW3EMQ03030791", 121, 426), _at("28-OCT-2023", 162, 463)]
PASS = ["VISITOR PARKING", "WXY 1234", "VALID UNTIL 31 DEC 2026"]


def wide(lines, n=1):
    return page(lines, n, w=1920, h=2560)


def layout_of(kind, *pages_of_lines):
    return extract.layout_of(kind, [wide(lines, n + 1) for n, lines in enumerate(pages_of_lines)])


def named_layout(lines):
    """(the name, the layout) a plain reading gives a page."""
    pages = [wide(lines)]
    kind = extract.identify(pages, [engine.layout_columns(lines)])
    return kind, extract.layout_of(kind, pages)


# --- each kind's own word for a page ---------------------------------------------------------------
def test_the_two_vehicle_papers_are_told_apart_by_the_heading_that_stands_as_one():
    assert vehicle.layout(cells(CERTIFICATE)) == CERT and vehicle.layout(old_card()) == CARD
    assert vehicle.layout(evoc()) == CERT  # the app's heading is the certificate's, in English
    assert vehicle.layout(evoc(("SIJIL PEMILIKAN KENDERAAN", "VEHICLE OWNERSHIP CERTIFICATE"))) == CERT
    # a letter misread, or the end cut off by the edge of the photo, is still the heading
    assert vehicle.layout(evoc(("SIJIL PEMlLIKAN KENDERAAN",))) == CERT and vehicle.layout(evoc(("SIJIL PEMILIKAN KENDER",))) == CERT
    assert vehicle.layout(old_card(title="PERAKUAN PENDAFTARAN KENDERA")) == CARD
    # no heading, a label that holds the heading's words, or both headings on one page: the page does not say
    assert vehicle.layout(evoc(())) is None
    assert vehicle.layout(evoc(("No Perakuan Pendaftaran Kenderaan : A/R",))) is None
    assert vehicle.layout(evoc(("SIJIL PEMILIKAN KENDERAAN", "PERAKUAN PENDAFTARAN KENDERAAN"))) is None
    assert vehicle.layout(cells(["MOTOR VEHICLE OWNERSHIP TRANSFER FORM", "Certificate of Ownership"])) is None


def test_the_heading_and_not_a_phrase_in_the_notes_says_which_rules_a_page_is_read_by():
    # the older card's notes speak of "pemilikan kenderaan", the certificate's name: the card is still the card
    noted = old_card(notes=("Pertukaran pemilikan kenderaan hendaklah dilaporkan dalam tempoh tujuh hari.",))
    assert vehicle.layout(noted) == CARD
    f = vehicle.parse([{"page": 1, "width": 1920, "lines": noted}])["fields"]
    assert (f["owner_id_number"], f["colour"], f["certificate_serial"]) == ("850505015432", "PERAK", "7654321")
    # with no heading that stands as one, the certificate's name on a line still says it is today's paper
    assert not vehicle._is_old_card(evoc(("JABATAN PENGANGKUTAN JALAN", "Salinan Sijil Pemilikan Kenderaan anda"))) \
        and vehicle._is_old_card(evoc(()))


def test_the_disc_and_the_two_ways_the_app_shows_the_licence():
    assert roadtax.layout(ROAD_TAX) == DISC
    assert roadtax.layout(ON_SCREEN) == DIGITAL and roadtax.layout(ROAD_TAX + [_at("TIDAK BERKUATKUASA", 700, 900, 40)]) == DIGITAL
    assert roadtax.layout(cells(DETAILS)) == DIGITAL
    # the word in a sentence is not the app's word, and a page with one date, or a receipt for the fee, is not its screen
    assert roadtax.layout(ROAD_TAX + [_at("Lesen ini berkuatkuasa dari tarikh di atas", 100, 900)]) == DISC
    assert roadtax.layout(cells(["Lesen Kenderaan Motor", "WXY1234", ("Tarikh Luput", "20/11/2026")])) is None
    assert roadtax.layout(cells(RECEIPT)) is None and roadtax.layout(cells(INVOICE_LINES)) is None


def test_the_inspection_report_and_the_windscreen_slip():
    assert permits.inspection_layout(REPORT) == REPORT_CODE and permits.inspection_layout(SLIP) == SLIP_CODE
    misread = [_at("LAPORAN PEMERIKSAAN KENDERAAM", 400, 290, 60)] + REPORT[1:]
    assert permits.inspection_layout(misread) == REPORT_CODE
    # the report whose heading was misread is read by the report's labels: the slip's rules would take the day of
    # the inspection for the day it runs out
    f = permits.inspection([{"page": 1, "width": 1920, "lines": misread}])
    assert (f["fields"]["inspection_date"], f["fields"].get("expiry_date"), f["extra"]) == ("2023-12-24", None, {})
    # a paper that names the report, and one that says only what it is valid until, show neither
    assert permits.inspection_layout(cells(["NORTHWIND WORKSHOP", "Sila rujuk Laporan Pemeriksaan Kenderaan yang dilampirkan."])) is None
    assert permits.inspection_layout(cells(INVOICE_LINES)) is None


# --- the code of a document: from its pages, and only from them -----------------------------------
def test_a_plain_reading_names_the_layout_with_the_document():
    assert named_layout(cells(CERTIFICATE)) == ("vehicle_registration", CERT)
    assert named_layout(old_card()) == ("vehicle_registration", CARD) and named_layout(evoc()) == ("vehicle_registration", CERT)
    assert named_layout(ROAD_TAX) == ("road_tax", DISC) and named_layout(ON_SCREEN) == ("road_tax", DIGITAL)
    assert named_layout(cells(DETAILS)) == ("road_tax", DIGITAL)
    assert named_layout(REPORT) == ("vehicle_inspection", REPORT_CODE) and named_layout(SLIP) == ("vehicle_inspection", SLIP_CODE)
    # the kinds that are not told apart, and a paper with no name
    assert [named_layout(lines) for lines in (DRIVING, MYKAD, PERMIT, _schedule()[0]["lines"], cells(INVOICE_LINES))] == \
        [("driving_licence", None), ("mykad", None), ("driver_permit", None), ("motor_insurance", None), ("invoice", None)]
    assert named_layout(cells(["Dear Sir,", "We acknowledge receipt of your letter."])) == (None, None)


def test_a_page_photographed_upside_down_still_shows_its_layout():
    def turned(lines, w=1920, h=2560):
        return [{**ln, "box": [[w - x, h - y] for x, y in ln["box"]]} for ln in lines]
    assert layout_of("vehicle_registration", turned(old_card())) == CARD and layout_of("vehicle_registration", turned(evoc())) == CERT
    assert layout_of("road_tax", turned(ON_SCREEN)) == DIGITAL and layout_of("vehicle_inspection", turned(REPORT)) == REPORT_CODE


def test_the_first_page_that_is_the_form_says_the_layout():
    assert layout_of("vehicle_registration", cells(["a cover page"]), old_card(), cells(CERTIFICATE)) == CARD
    assert layout_of("vehicle_registration", cells(CERTIFICATE), old_card()) == CERT
    assert layout_of("road_tax", cells(CERTIFICATE), ROAD_TAX) == DISC  # of the kind asked about, not of the first page
    assert layout_of("road_tax", cells(["one"]), cells(["two"]), cells(["three"]), ROAD_TAX) is None  # on its first pages
    assert layout_of("vehicle_registration", ROAD_TAX) is None and layout_of("driving_licence", DRIVING) is None
    assert layout_of(None, cells(CERTIFICATE)) is None and layout_of("no_such_kind", cells(CERTIFICATE)) is None
    assert extract.layout_of("road_tax", [{"page": 1, "width": 1000, "height": 700, "lines": [], "text": "LESEN KENDERAAN MOTOR"}]) is None


def test_a_paper_read_as_a_form_on_the_callers_word_gets_no_layout(fake_model):  # noqa: F811
    """A reader takes a page on a looser test once the caller has said what it is. What it was read as is no
    evidence of what it is: the code is given on the form's own strict test only."""
    answers, _ = fake_model
    lookalikes = {
        "vehicle_registration": ["SURUHANJAYA SYARIKAT MALAYSIA", "BORANG D", "PERAKUAN PENDAFTARAN", "AKTA PENDAFTARAN PERNIAGAAN 1956",
                                 "NORTHWIND RIDES ENTERPRISE", "No. Pendaftaran : 202203123456 (003123456-X)", "PENDAFTAR PERNIAGAAN"],
        "vehicle_inspection": PASS,
        "road_tax": RECEIPT,
    }
    for kind, text in lookalikes.items():
        answers.append({})  # where the reader gives nothing, the model is asked
        p = wide(cells(text))
        doc = service.name_document(extract.run([p], [engine.layout_columns(p["lines"])], kind), [p], [engine.layout_columns(p["lines"])])
        assert (doc["document_type"], doc["document_layout"], doc["document_layout_label"]) == (kind, None, None), kind
    # the same holds for a real form read as another kind: the layout is of the paper the pages are
    p = wide(old_card())
    doc = service.name_document(extract.run([p], [engine.layout_columns(p["lines"])], "vehicle_registration"), [p],
                                [engine.layout_columns(p["lines"])])
    assert (doc["document_type"], doc["read_by"], doc["document_layout"]) == ("vehicle_registration", "labels", CARD)
    assert doc["document_layout_label"] == vehicle.LAYOUTS[CARD] and "identified_type" not in doc
    answers.append({**{k: None for k in extract.SALE_SCHEMA["properties"]}, "document_type": "invoice", "line_items": []})
    doc = service.name_document(extract.run([p], [engine.layout_columns(p["lines"])], "invoice"), [p], [engine.layout_columns(p["lines"])])
    assert (doc["document_type"], doc["identified_type"], doc["document_layout"]) == ("invoice", "vehicle_registration", CARD)


def test_a_summons_for_a_licence_that_ran_out_is_not_the_licence():
    assert not roadtax.is_disc(cells(SUMMONS)) and named_layout(cells(SUMMONS)) == (None, None)
    assert roadtax.is_disc(cells(DETAILS)) and roadtax.is_disc(ON_SCREEN)


def test_the_codes_say_which_kind_they_are_of_and_every_one_has_a_label():
    codes = [code for names, _ in extract.LAYOUTS.values() for code in names]
    assert sorted(codes) == sorted([CERT, CARD, DISC, DIGITAL, REPORT_CODE, SLIP_CODE]) and len(set(codes)) == len(codes)
    for kind, (names, tell) in extract.LAYOUTS.items():
        assert kind in extract.FORMS and callable(tell)
        for code, text in names.items():
            assert extract.layout_label(kind, code) == text and text[0].isupper() and len(text) > 20
    assert extract.layout_label("road_tax", CERT) is None and extract.layout_label("road_tax", None) is None
    assert extract.layout_label(None, DISC) is None and extract.layout_label("driving_licence", "anything") is None


# --- in the answers ---------------------------------------------------------------------------------
def test_every_answer_carries_the_layout_and_says_null_where_it_is_not_known(client, api_key, need_engine, fake_model):  # noqa: F811
    png = synth.image_bytes(CERTIFICATE)
    plain = client.post("/v1/ocr", files={"file": ("geran.png", png, "image/png")}, headers=api_key).json()
    assert (plain["document_type"], plain["document_layout"]) == ("vehicle_registration", CERT)
    assert plain["document_layout_label"] == vehicle.LAYOUTS[CERT]
    fields = client.post("/v1/extract", files={"file": ("geran.png", png, "image/png")}, headers=api_key).json()
    assert (fields["document_type"], fields["read_by"], fields["document_layout"]) == ("vehicle_registration", "labels", CERT)
    assert fields["document_layout_label"] == plain["document_layout_label"]
    # a paper with a name and no layouts, and one with no name: both keys are there, and null
    answers, _ = fake_model
    for lines, kind in ((INVOICE_LINES, "invoice"), (["Dear Sir,", "We acknowledge receipt of your letter."], None)):
        body = client.post("/v1/ocr", files={"file": ("a.png", synth.image_bytes(lines), "image/png")}, headers=api_key).json()
        assert (body["document_type"], body["document_layout"], body["document_layout_label"]) == (kind, None, None)
    answers.append({**{k: None for k in extract.SALE_SCHEMA["properties"]}, "document_type": "invoice", "line_items": []})
    body = extract_image(client, api_key, INVOICE_LINES).json()
    assert (body["document_type"], body["document_layout"], body["document_layout_label"]) == ("invoice", None, None)


def test_the_older_card_and_the_app_s_certificate_are_told_apart_in_a_picture(client, api_key, need_engine):
    card = ["PERAKUAN PENDAFTARAN KENDERAAN", "JABATAN PENGANGKUTAN JALAN MALAYSIA", "No. Pendaftaran : BKV8821",
            "Nama Pemunya Berdaftar : SITI BINTI OMAR", "No. Enjin : 4G15P123456", "No. Casis : PL1C22SNL8B123456",
            "Buatan : PROTON", "Nama Model : SAGA 1.3", "Bahan Bakar : PETROL", "Tarikh Pendaftaran : 21/07/2008"]
    body = client.post("/v1/ocr", files={"file": ("card.png", synth.image_bytes(card), "image/png")}, headers=api_key).json()
    assert (body["document_type"], body["document_layout"]) == ("vehicle_registration", CARD)
    assert body["document_layout_label"] == vehicle.LAYOUTS[CARD]
    app = ["Vehicle Ownership Certificate"] + CERTIFICATE[2:]
    body = client.post("/v1/ocr", files={"file": ("evoc.png", synth.image_bytes(app), "image/png")}, headers=api_key).json()
    assert (body["document_type"], body["document_layout"]) == ("vehicle_registration", CERT)


def test_a_screenshot_turned_on_its_side_is_named_and_read_all_the_same(client, api_key, need_engine):
    app = ["Vehicle Ownership Certificate"] + CERTIFICATE[2:]
    upright = synth.page_image(app)
    for degrees in (90, 270):
        png = synth.png(upright.rotate(degrees, expand=True, resample=Image.BICUBIC))
        body = client.post("/v1/extract", files={"file": ("evoc.png", png, "image/png")}, headers=api_key).json()
        assert (body["document_type"], body["read_by"], body["model_calls"]) == ("vehicle_registration", "labels", 0), degrees
        assert body["document_layout"] == CERT and body["pages"][0]["rotated"] in (90, 270)
        f = body["fields"]
        assert (f["plate_number"], f["chassis_number"], f["engine_number"]) == ("WXY1234", "PM2B301S009912345", "1NR7654")


def test_each_document_of_a_file_gets_its_own_layout(client, api_key, need_engine, fake_model):  # noqa: F811
    disc = ["LESEN KENDERAAN MOTOR", "WXY1234", "01072023 30062024", "1496SP AB RM90.00", "SEMENANJUNG", "PERSENDIRIAN"]
    pdf = synth.scanned_pdf([CERTIFICATE, disc])
    body = client.post("/v1/extract", files={"file": ("two.pdf", pdf, "application/pdf")}, data={"split": "true"},
                       headers=api_key).json()
    assert [(d["document_type"], d["document_layout"]) for d in body["documents"]] == \
        [("vehicle_registration", CERT), ("road_tax", DISC)]
    assert [d["document_layout_label"] for d in body["documents"]] == [vehicle.LAYOUTS[CERT], roadtax.LAYOUTS[DISC]]
    assert "document_layout" not in body  # each document is named; the file as a whole is not
    # read as one document, the file is the first page that says what it is
    whole = client.post("/v1/ocr", files={"file": ("two.pdf", pdf, "application/pdf")}, headers=api_key).json()
    assert (whole["document_type"], whole["document_layout"]) == ("vehicle_registration", CERT)


def test_a_job_s_summary_and_a_table_s_grid_carry_the_layout(client, api_key, need_engine):
    r = client.post("/v1/jobs", files={"file": ("geran.png", synth.image_bytes(CERTIFICATE), "image/png")}, headers=api_key)
    job = wait_for(client, api_key, r.json()["id"])
    assert (job["document_type"], job["document_layout"], job["document_layout_label"]) == \
        ("vehicle_registration", CERT, vehicle.LAYOUTS[CERT])
    assert job["result"]["document_layout"] == CERT
    listed = [j for j in client.get("/v1/jobs", headers=api_key).json()["jobs"] if j["id"] == job["id"]][0]
    assert listed["document_layout"] == CERT and "result" not in listed
    queued = client.post("/v1/jobs", files={"file": ("a.png", synth.image_bytes(INVOICE_LINES), "image/png")}, headers=api_key).json()
    assert "document_layout" not in queued  # nothing is known of a document that has not been read
    done = wait_for(client, api_key, queued["id"])
    assert (done["document_type"], done["document_layout"], done["document_layout_label"]) == ("invoice", None, None)


def test_the_catalogue_lists_the_layouts_of_each_kind(client, api_key):
    types = {t["type"]: t for t in client.get("/v1/types", headers=api_key).json()["types"]}
    assert all(isinstance(t["layouts"], list) for t in types.values())
    assert {k: [x["layout"] for x in t["layouts"]] for k, t in types.items() if t["layouts"]} == {
        "vehicle_registration": [CERT, CARD], "road_tax": [DISC, DIGITAL], "vehicle_inspection": [REPORT_CODE, SLIP_CODE]}
    assert types["road_tax"]["layouts"][1] == {"layout": DIGITAL, "label": roadtax.LAYOUTS[DIGITAL]}
    assert types["driving_licence"]["layouts"] == [] and types["auto"]["layouts"] == [] and types["custom"]["layouts"] == []


def test_a_heading_on_the_first_page_names_the_file_before_a_form_behind_it(fake_model):  # noqa: F811
    """The first of the first pages that says what it is names a file, on /v1/extract as on /v1/ocr and
    /v1/analyse: an invoice in front of a vehicle's papers is an invoice, with no layout of those papers."""
    answers, _ = fake_model
    for behind in (cells(CERTIFICATE), REPORT, SLIP):
        pages = [page(cells(INVOICE_LINES), 1), wide(behind, 2)]
        texts = [engine.layout_columns(p["lines"]) for p in pages]
        assert extract.identify(pages, texts) == "invoice" and extract.describe(pages, texts)["type"] == "invoice"
        answers.append({**{k: None for k in extract.SALE_SCHEMA["properties"]}, "document_type": "invoice", "line_items": []})
        doc = service.name_document(extract.run(pages, texts, "auto"), pages, texts)
        assert (doc["document_type"], doc.get("identified_type"), doc["document_layout"]) == ("invoice", None, None)
        assert extract.name_form(pages, texts) == (None, False)
        # the other way round the form in front names it, as before
        doc = service.name_document({"document_type": "invoice"}, pages[::-1], texts[::-1])
        assert doc["identified_type"] in ("vehicle_registration", "vehicle_inspection") and doc["document_layout"]
    # without the texts a form on any of the first pages names it, as before
    pages = [page(cells(INVOICE_LINES), 1), wide(cells(CERTIFICATE), 2)]
    assert extract.name_form(pages)[0] == "vehicle_registration"


def test_the_receipt_for_a_vehicles_licence_in_front_of_the_disc_leaves_the_disc_to_name_the_file():
    """A receipt in front of a road tax disc that pays for the vehicle's licence, in whatever wording, does not
    stop the disc behind it being read: the file is the road tax, with the disc's layout."""
    variants = (RECEIPT,
                ["JABATAN PENGANGKUTAN JALAN MALAYSIA", "RESIT RASMI", ("Bayaran", "Lesen Kenderaan Motor (LKM)"), "WXY1234"],
                ["JABATAN PENGANGKUTAN JALAN MALAYSIA", "RESIT RASMI LESEN KENDERAAN MOTOR", ("No. Resit", "JPJ2026000111"),
                 "WXY1234", ("Jumlah", "RM 90.00")])
    for receipt in variants:
        pages = [wide(cells(receipt), 1), wide(ROAD_TAX, 2)]
        texts = [engine.layout_columns(p["lines"]) for p in pages]
        assert extract.name_form(pages, texts) == ("road_tax", False), receipt
        out = extract.run(pages, texts, "auto")
        assert (out["document_type"], out["fields"]["plate_number"]) == ("road_tax", "WXY1234"), receipt
        doc = service.name_document(out, pages, texts)
        assert (doc["document_type"], doc["document_layout"]) == ("road_tax", DISC), receipt
    # a shop's receipt in front of the disc names the file as before
    shop = ["KEDAI RUNCIT MAJU", "RESIT", ("Gula 1kg", "RM 3.00"), ("Jumlah", "RM 3.00")]
    pages = [wide(cells(shop), 1), wide(ROAD_TAX, 2)]
    texts = [engine.layout_columns(p["lines"]) for p in pages]
    assert extract.identify(pages, texts) == "receipt" and extract.name_form(pages, texts) == (None, False)
