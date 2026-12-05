"""The road tax reader (app/roadtax.py) on the papers a checker found it answering wrongly: papers that print
two labelled dates and name the licence without being it, the app's picture of the disc whose status word is not
a clean line of its own, the insurance's dates on the app's screen of labels, what stands beside "Nama", and the
status word against the expiry. Every paper here is made up."""
from datetime import date

from app import engine, extract, roadtax
from tests.test_extract import ROAD_TAX, _at
from tests.test_layouts import DETAILS
from tests.test_naming import cells, page

DISC, DIGITAL = "road_tax_disc", "road_tax_digital"
TODAY = date(2026, 12, 4)


def identified(lines):
    p = page(lines)
    return extract.identify([p], [engine.layout_columns(p["lines"])])


def described(lines, expect):
    p = page(lines)
    return extract.describe([p], [engine.layout_columns(p["lines"])], expect)


def fields(lines, today=TODAY):
    out = roadtax.parse([page(lines)], today=today)
    return None if out is None else out["fields"]


# --- papers that print two labelled dates and name the licence ---------------------------------------
SLIP = ["JABATAN PENGANGKUTAN JALAN MALAYSIA", "SLIP PEMBAHARUAN", "LESEN KENDERAAN MOTOR", ("No. Rujukan", "JPJ2025112000123"),
        ("No. Kenderaan", "WXY1234"), ("Nama", "AHMAD BIN ALI"), ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"),
        ("Jumlah (MYR)", "90.00")]
COVER = ["NORTHWIND TAKAFUL AM BERHAD", "e-Cover Note / Nota Perlindungan", ("Policy No", "JVE4495625"), "WXY1234",
         ("Start Date", "20/11/2025"), ("Expiry Date", "19/11/2026"),
         "Sila perbaharui Lesen Kenderaan Motor (LKM) anda di MyJPJ selepas menerima nota ini."]
MAIL = ["Pengesahan Pembaharuan Lesen Kenderaan Motor", "Tuan/Puan,", "Pembaharuan LKM bagi kenderaan berikut telah berjaya.",
        "WXY1234", ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"), "E-mel ini dijana oleh komputer."]
REMINDER = ["Peringatan", "Lesen Kenderaan Motor anda akan tamat", "NOV 2026", ("Tarikh Luput", "20/11/2026")]


def test_a_renewal_slip_headed_by_the_licence_is_not_the_app_s_screen_while_the_app_s_screen_is():
    assert roadtax.layout(cells(SLIP)) is None
    assert extract.layout_of("road_tax", [page(cells(SLIP))]) is None
    # the app's own screen of labels stays road tax on the app, its heading on two lines or on one
    assert roadtax.is_disc(cells(DETAILS)) and identified(cells(DETAILS)) == "road_tax"
    assert roadtax.layout(cells(DETAILS)) == DIGITAL
    one_line = ["Semakan Lesen Kenderaan Motor (LKM)"] + DETAILS[2:]
    assert roadtax.is_disc(cells(one_line)) and roadtax.layout(cells(one_line)) == DIGITAL


def test_an_insurer_s_cover_note_that_names_the_licence_in_a_sentence_is_not_road_tax():
    assert not roadtax.is_disc(cells(COVER)) and roadtax.layout(cells(COVER)) is None
    assert identified(cells(COVER)) != "road_tax"
    assert extract.layout_of("road_tax", [page(cells(COVER))]) is None


def test_a_confirmation_e_mail_and_a_reminder_are_not_road_tax_and_a_month_with_a_year_is_no_plate():
    for paper in (MAIL, REMINDER):
        assert not roadtax.is_disc(cells(paper)) and identified(cells(paper)) is None, paper[0]
        assert roadtax.layout(cells(paper)) is None, paper[0]
    # read on the caller's word, the reminder gives its date and no plate "NOV2026"
    f = fields(cells(REMINDER))
    assert "plate_number" not in f and f["expiry_date"] == "2026-11-20"
    # beside the vehicle's number label, or on a disc, such a line is still a plate
    assert fields(cells(["Semakan Lesen", "Kenderaan Motor (LKM)", ("No Kenderaan", "NOV 2026"), "NOV 2026",
                         ("Tarikh Mula", "01/03/2026"), ("Tarikh Luput", "28/02/2027")]))["plate_number"] == "NOV2026"



# --- the app's picture of the disc ---------------------------------------------------------------------
def test_the_disc_s_label_does_not_claim_paper():
    assert "paper or as a picture" in roadtax.LAYOUTS[DISC] and roadtax.LAYOUTS[DISC] != "Road tax disc (Lesen Kenderaan Motor on paper)"


def test_the_status_word_is_taken_where_a_short_line_holds_it_with_a_letter_misread():
    for line in ("Status : Berkuatkuasa", "• BERKUATKUASA", "BERKUATKUASA.", "BERKUATKUA5A", "BERKUATKUAS", "Status LKM: TIDAK BERKUATKUASA"):
        assert roadtax.layout(ROAD_TAX + [_at(line, 900, 900, 40)]) == DIGITAL, line
    # cut off above the word, with the app's buttons in the picture: the disc's face
    assert roadtax.layout(ROAD_TAX + [_at("Paparan Penuh", 300, 1000, 30), _at("Kongsi LKM", 900, 1000, 30)]) == DISC
    # the word in a sentence, or beside a word that may turn its meaning, is not the app's
    assert roadtax.layout(ROAD_TAX + [_at("Lesen ini berkuatkuasa dari tarikh di atas", 100, 900)]) == DISC
    assert roadtax.layout(ROAD_TAX + [_at("BELUM BERKUATKUASA", 900, 900, 40)]) == DISC


# --- the dates on the app's screen of labels -------------------------------------------------------------
HEAD = ["Semakan Lesen", "Kenderaan Motor (LKM)", "Keputusan Carian", ("Nama", "AHMAD BIN ALI"),
        ("Nombor Kad Pengenalan", "800101145678"), ("No Kenderaan", "WXY1234")]
INSURANCE = ["NORTHWIND TAKAFUL AM BHD", ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026")]


def dates(lines):
    f = fields(lines)
    return None if f is None else (f.get("period_start"), f.get("expiry_date"))


def test_the_insurance_s_dates_are_never_the_licence_s():
    whole = HEAD + INSURANCE + ["WXY1234", ("Tarikh Mula", "01/03/2025"), ("Tarikh Luput", "28/02/2026")]
    assert dates(cells(whole)) == ("2025-03-01", "2026-02-28")
    # cut off after the insurance's pair, or the licence's own pair shown empty: no dates, no layout
    for cut in (whole[:10], whole[:10] + [("Tarikh Mula", "-"), ("Tarikh Luput", "-")]):
        assert dates(cells(cut)) == (None, None) and roadtax.layout(cells(cut)) is None
    # the sections the other way round, the insurance's under a heading of its own
    other = HEAD + ["WXY1234", ("Tarikh Mula", "01/03/2025"), ("Tarikh Luput", "28/02/2026"), "Insurans", "NORTHWIND TAKAFUL AM BHD",
                    ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026")]
    assert dates(cells(other)) == ("2025-03-01", "2026-02-28")


def test_half_a_pair_is_never_completed_from_another():
    glare = HEAD + INSURANCE + ["WXY1234", ("Tarikh Mula", "01/03/2025"), ("Tarikh Luput", "")]
    assert dates(cells(glare)) == ("2025-03-01", None) and roadtax.layout(cells(glare)) is None


def test_a_label_s_date_is_its_own_on_its_row():
    row = cells(HEAD) + [_at("Tarikh Mula", 50, 400), _at("01/03/2026", 300, 400), _at("Tarikh Luput", 700, 400), _at("28/02/2027", 950, 400)]
    assert dates(row) == ("2026-03-01", "2027-02-28") and roadtax.layout(row) == DIGITAL
    assert dates(list(reversed(row))) == ("2026-03-01", "2027-02-28")
    # a date of another thing further along the row is not the label's
    noted = cells(HEAD) + [_at("Dikemaskini 04/12/2026", 700, 462), _at("Tarikh Mula", 50, 400), _at("01/03/2026", 300, 400),
                           _at("Tarikh Luput", 50, 460), _at("28/02/2027", 300, 460)]
    assert dates(noted) == ("2026-03-01", "2027-02-28")
    # a sentence that says "tarikh luput" is no label
    told = HEAD + ["WXY1234", ("Tarikh Mula", "01/03/2026"), ("Tarikh Luput", "28/02/2027"), "Sila perbaharui sebelum tarikh luput."]
    assert dates(cells(told)) == ("2026-03-01", "2027-02-28")


def test_a_start_not_before_its_expiry_is_no_pair_and_two_unnumbered_pairs_are_none():
    same = HEAD + ["WXY1234", ("Tarikh Mula", "28/02/2027"), ("Tarikh Luput", "28/02/2027")]
    assert dates(cells(same)) == (None, None)
    two = HEAD + [("Tarikh Mula", "01/03/2025"), ("Tarikh Luput", "28/02/2026"), "Maklumat", ("Tarikh Mula", "01/03/2026"),
                  ("Tarikh Luput", "28/02/2027")]
    assert dates(cells(two)) == (None, None)


# --- the owner beside "Nama" ------------------------------------------------------------------------------
def owner(rows):
    f = fields(cells(["Semakan Lesen", "Kenderaan Motor (LKM)", "Keputusan Carian"] + rows
                     + ["WXY1234", ("Tarikh Mula", "01/03/2025"), ("Tarikh Luput", "28/02/2026")]))
    return f.get("owner_name")


def test_the_owner_is_the_first_name_above_the_dates_as_the_page_prints_it():
    assert owner([("Nama", "AHMAD BIN ALI"), ("No Kenderaan", "WXY1234")]) == "AHMAD BIN ALI"
    assert owner([("Nama", "Ahmad bin Ali"), ("No Kenderaan", "WXY1234")]) == "Ahmad bin Ali"
    # the insurance's own "Nama", under its heading, is not the owner
    assert owner([("Nama", "AHMAD BIN ALI"), ("No Kenderaan", "WXY1234"), "Insurans", ("Nama", "NORTHWIND TAKAFUL AM BHD")]) == "AHMAD BIN ALI"
    assert owner([("No Kenderaan", "WXY1234"), "Insurans", ("Nama", "NORTHWIND TAKAFUL AM BHD")]) is None
    assert owner([("Nama Syarikat Insurans", "NORTHWIND TAKAFUL AM BHD"), ("No Kenderaan", "WXY1234")]) is None


def test_a_label_or_the_screen_s_word_for_nothing_is_no_owner():
    assert owner([("Nama", "Nombor Kad Pengenalan"), ("AHMAD BIN ALI", "800101145678"), ("No Kenderaan", "WXY1234")]) is None
    assert owner([("Nama", "No Kenderaan"), ("AHMAD BIN ALI", "WXY1234")]) is None
    assert owner([("Nama Pemilik", "TIADA MAKLUMAT"), ("No Kenderaan", "WXY1234")]) is None


# --- the status word against the expiry ----------------------------------------------------------------------
LATER = [_at("LESEN KENDERAAN MOTOR", 190, 150, 60), _at("2027", 790, 460, 80), _at("WXY1234", 320, 620, 60),
         _at("30 JUN", 790, 620, 60), _at("0116001 I8imwY3 01072026", 267, 727), _at("01072026 30062027", 783, 723),
         _at("1496SP AB RM90.00", 782, 759), _at("SEMENANJUNG", 267, 798), _at("PERSENDIRIAN", 783, 795),
         _at("998877665", 1724, 474), _at("77665", 1062, 521)]


def status(lines, today=TODAY):
    out = roadtax.parse([{"page": 1, "width": 2000, "lines": lines}], today=today)
    agrees = [c for c in out["checks"] if c["name"] == "status_agrees"]
    return out["extra"].get("shown_in_force"), (agrees[0]["passed"] if agrees else None)


def test_a_licence_shown_not_in_force_before_its_expiry_fails_the_check():
    assert status(LATER + [_at("TIDAK BERKUATKUASA", 700, 900, 40)]) == (False, False)
    # "TIDAK" wrapped onto the line over the word, or read as a line of its own beside it
    assert status(LATER + [_at("TIDAK", 700, 860, 40), _at("BERKUATKUASA", 700, 900, 40)]) == (False, False)
    assert status(LATER + [_at("TIDAK", 500, 900, 40), _at("BERKUATKUASA", 700, 900, 40)]) == (False, False)
    # through the reader as the service runs it: the check fails and the field catalogue is unchanged
    p = page(LATER + [_at("TIDAK BERKUATKUASA", 700, 900, 40)], w=2000, h=1500)
    got = extract.run([p], [engine.layout_columns(p["lines"])], "road_tax")
    assert [c["passed"] for c in got["checks"] if c["name"] == "status_agrees"] == [False]
    screen = HEAD + ["WXY1234", ("Tarikh Mula", "01/03/2026"), ("Tarikh Luput", "28/02/2027"), "TIDAK BERKUATKUASA"]
    assert status(cells(screen)) == (False, False)


def test_a_licence_shown_in_force_after_its_expiry_fails_one_that_agrees_passes_and_one_without_the_word_has_neither():
    assert status(ROAD_TAX + [_at("BERKUATKUASA", 700, 900, 40)], today=TODAY) == (True, False)
    assert status(ROAD_TAX + [_at("BERKUATKUASA", 700, 900, 40)], today=date(2024, 1, 15)) == (True, True)
    assert status(ROAD_TAX + [_at("TIDAK BERKUATKUASA", 700, 900, 40)], today=TODAY) == (False, True)
    # a page that shows no status word, or says it in a sentence, has neither the value nor the check
    assert status(ROAD_TAX) == (None, None) and "shown_in_force" not in roadtax.parse([page(ROAD_TAX)], today=TODAY)["extra"]
    assert status(ROAD_TAX + [_at("Lesen ini berkuatkuasa dari tarikh di atas", 100, 900)]) == (None, None)
    assert "status" not in roadtax.parse([page(ROAD_TAX)], today=TODAY)["fields"]


# --- what the second check found ----------------------------------------------------------------------------
def with_plate(rows, plate):
    """A screen of labels with another number in the vehicle's number's place: beside its label and as a line."""
    return [plate if r == "WXY1234" else (r[0], plate) if isinstance(r, tuple) and r[0] == "No Kenderaan" else r for r in rows]


def test_a_plate_shaped_like_a_month_and_a_year_keeps_the_screen_s_dates_and_owner():
    # Johor, Melaka and Perak series with the numbers 2000 to 2099 have the shape of "JUN 2045"
    for plate in ("JUN 2045", "MAC 2025", "MAY 2031"):
        p = page(cells(with_plate(DETAILS, plate)))
        out = roadtax.parse([p], today=TODAY)["fields"]
        assert out == {"plate_number": plate.replace(" ", ""), "period_start": "2025-11-21", "expiry_date": "2026-11-20",
                       "owner_name": "AHMAD BIN ALI"}, plate
        assert identified(p["lines"]) == "road_tax" and roadtax.layout(p["lines"]) == DIGITAL, plate
    # a month and a year beside no number label is still no plate
    assert "plate_number" not in fields(cells(REMINDER))


def read_on(lines, kind="road_tax"):
    p = page(lines)
    got = extract.run([p], [engine.layout_columns(p["lines"])], kind)
    return {k: v for k, v in got["fields"].items() if v not in (None, "")}, \
        [c["passed"] for c in got.get("checks") or [] if c["name"] == "status_agrees"]


def test_an_upside_down_screen_of_labels_read_as_road_tax_keeps_its_dates_and_owner():
    msig = [("MSIG" if r == "NORTHWIND TAKAFUL AM BHD" else r) for r in DETAILS]
    lone = ["Semakan Lesen", "Kenderaan Motor (LKM)", "Keputusan Carian", ("Nama", "AHMAD BIN ALI"), ("No Kenderaan", "WXY1234"),
            "WXY1234", ("Tarikh Mula", "21/11/2025"), ("Tarikh Luput", "20/11/2026")]
    for rows in (DETAILS, msig, lone):
        turned = extract._upside_down([page(cells(rows))])[0]["lines"]
        f, _ = read_on(turned)
        assert (f.get("plate_number"), f.get("owner_name"), f.get("period_start"), f.get("expiry_date")) \
            == ("WXY1234", "AHMAD BIN ALI", "2025-11-21", "2026-11-20"), rows[6]
    # its status word is read the other way up too
    turned = extract._upside_down([page(cells(lone[:-2] + [("Tarikh Mula", "01/03/2026"), ("Tarikh Luput", "28/02/2027"),
                                                           ("Status LKM", "TIDAK BERKUATKUASA")]))])[0]["lines"]
    f, agrees = read_on(turned)
    assert f.get("expiry_date") == "2027-02-28" and agrees == [False]


def labelled_rows(rows, step):
    return [_at(c, x, 50 + step * n) for n, row in enumerate(rows) for x, c in zip((50, 560, 1000), [row] if isinstance(row, str) else row) if c]


def test_a_tidak_of_the_row_above_the_status_word_does_not_turn_it():
    rows = ["Semakan Lesen", "Kenderaan Motor (LKM)", "Keputusan Carian", ("Nama", "AHMAD BIN ALI"), ("No Kenderaan", "WXY1234"),
            "WXY1234", ("Tarikh Mula", "01/03/2026"), ("Tarikh Luput", "28/02/2027"), ("Senarai Hitam", "TIDAK"),
            ("Status LKM", "BERKUATKUASA")]
    for step in (60, 40, 36, 34):
        assert status(labelled_rows(rows, step)) == (True, True), step
    # the status's own value wrapped under its label, "TIDAK" over "BERKUATKUASA", still says not in force
    wrapped = rows[:8] + [("Status LKM", "TIDAK"), (None, "BERKUATKUASA")]
    for step in (40, 34):
        assert status(labelled_rows(wrapped, step)) == (False, False), step


def test_two_pairs_with_the_insurer_named_without_an_insurer_s_word_and_a_line_under_the_number():
    head = ["Semakan Lesen", "Kenderaan Motor (LKM)", "Keputusan Carian", ("Nama", "AHMAD BIN ALI"),
            ("Nombor Kad Pengenalan", "800101145678"), ("No Kenderaan", "WXY1234"), "MSIG",
            ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"), "WXY1234", "PERODUA MYVI"]
    whole = cells(head + [("Tarikh Mula", "21/11/2025"), ("Tarikh Luput", "20/11/2026")])
    assert dates(whole) == ("2025-11-21", "2026-11-20") and fields(whole)["owner_name"] == "AHMAD BIN ALI"
    assert roadtax.layout(whole) == DIGITAL
    # cut off above the licence's pair: the insurance's pair is not the licence's
    assert dates(cells(head)) == (None, None) and roadtax.layout(cells(head)) is None
    # the vehicle's number over both pairs: which is the licence's is not known, and none is answered
    both = cells(head[:6] + ["WXY1234", "MSIG", ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"),
                             ("Tarikh Mula", "21/11/2025"), ("Tarikh Luput", "20/11/2026")])
    assert dates(both) == (None, None)


# --- what the third check found ------------------------------------------------------------------------------
SCREEN_HEAD = ["Semakan Lesen", "Kenderaan Motor (LKM)", "Keputusan Carian", ("Nama", "AHMAD BIN ALI"), ("No Kenderaan", "WXY1234")]
LICENCE_PAIR = [("Tarikh Mula", "21/11/2025"), ("Tarikh Luput", "20/11/2026")]


def test_the_licence_s_pair_first_and_the_number_repeated_over_an_insurer_without_an_insurer_s_word_never_gives_the_insurance_s():
    for heading, insurer in (([], "MSIG"), (["Maklumat LKM"], "MSIG"), ([], "TOKIO MARINE")):
        lines = cells(SCREEN_HEAD + heading + LICENCE_PAIR + (["Insurans"] if insurer == "TOKIO MARINE" else [])
                      + ["WXY1234", insurer, ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026")])
        assert dates(lines) in (("2025-11-21", "2026-11-20"), (None, None)), (heading, insurer)
    # the insurer's pair first, the number then a line over the licence's own: still the licence's
    later = cells(SCREEN_HEAD + ["WXY1234", "MSIG", ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"),
                                 "WXY1234", "PERODUA MYVI"] + LICENCE_PAIR)
    assert dates(later) == ("2025-11-21", "2026-11-20")


def test_tidak_wrapped_over_the_word_beside_a_label_centred_on_both_still_says_not_in_force():
    base = cells(SCREEN_HEAD + ["WXY1234", ("Tarikh Mula", "01/03/2026"), ("Tarikh Luput", "28/02/2027")])
    for label in ("Status LKM", "Status LKM :"):
        wrapped = base + [_at(label, 50, 554), _at("TIDAK", 560, 540), _at("BERKUATKUASA", 560, 568)]
        assert status(wrapped) == (False, False), label
    # on the app's picture of the disc, which ran out before TODAY: not in force, and the check passes
    assert status(ROAD_TAX + [_at("Status", 400, 902, 40), _at("TIDAK", 760, 880, 40), _at("BERKUATKUASA", 700, 925, 40)]) == (False, True)


def test_a_month_and_year_plate_read_on_one_line_with_its_label_keeps_the_screen():
    for plate in ("JUN 2045", "JUN2045"):
        rows = [("No Kenderaan : " + plate) if isinstance(r, tuple) and r[0] == "No Kenderaan" else r for r in with_plate(DETAILS, plate)]
        p = page(cells(rows))
        assert roadtax.is_disc(p["lines"]) and identified(p["lines"]) == "road_tax", plate
        assert roadtax.parse([p], today=TODAY)["fields"] == {"plate_number": "JUN2045", "period_start": "2025-11-21",
                                                             "expiry_date": "2026-11-20", "owner_name": "AHMAD BIN ALI"}, plate
    # a reminder's month and year with no number label is still no plate
    assert "plate_number" not in fields(cells(REMINDER))


def test_a_status_word_in_the_insurance_s_section_is_not_the_licence_s():
    insured = cells(DETAILS[:9] + [("Status", "BERKUATKUASA")] + DETAILS[9:])
    assert status(insured) == (None, None)
    # under the licence's own pair it is the licence's
    assert status(cells(DETAILS + [("Status", "BERKUATKUASA")])) == (True, False)


def test_a_renewal_slip_with_a_status_row_is_not_the_app():
    slip = cells(["JABATAN PENGANGKUTAN JALAN MALAYSIA", "SLIP PEMBAHARUAN", "LESEN KENDERAAN MOTOR", ("No. Kenderaan", "WXY1234"),
                  ("Nama", "AHMAD BIN ALI"), ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"), ("Status", "BERKUATKUASA")])
    assert roadtax.layout(slip) is None and extract.layout_of("road_tax", [page(slip)]) is None
    # the app's screen and its picture of the disc keep the word
    assert roadtax.layout(cells(DETAILS + [("Status", "BERKUATKUASA")])) == DIGITAL
    assert roadtax.layout(ROAD_TAX + [_at("BERKUATKUASA", 700, 900, 40)]) == DIGITAL


# --- a shape of the owner's real screens that the reader stopped reading ----------------------------------------
def test_the_licence_s_pair_under_the_number_printed_large_is_read_and_the_insurer_s_pair_over_it_is_not():
    # the insurer's name, its pair, the vehicle's number alone on a line, then the licence's pair; the number is
    # printed larger than the labels, so its row reaches the row of a date's label beside it
    rows = SCREEN_HEAD + ["NORTHWIND TAKAFUL MALAYSIA BHD", ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"),
                          "WXY1234"] + LICENCE_PAIR
    for y, height in ((545, 60), (520, 40), (505, 40)):  # reaching down to the licence's "Tarikh Mula", or up to the insurer's "Tarikh Luput"
        lines = [ln for ln in cells(rows) if not (ln["text"] == "WXY1234" and ln["box"][0][1] > 400)] + [_at("WXY1234", 400, y, height)]
        out = roadtax.parse([page(lines)], today=TODAY)
        assert out["fields"] == {"plate_number": "WXY1234", "period_start": "2025-11-21", "expiry_date": "2026-11-20",
                                 "owner_name": "AHMAD BIN ALI"}, (y, height)
        assert out["extra"] == {"expired": True} and roadtax.layout(lines) == DIGITAL, (y, height)
    # a number that is a label's value, beside "No Kenderaan", is still no number of a line of its own: the insurer's
    # pair under it stays the insurance's
    labelled = cells(SCREEN_HEAD[:4] + ["NORTHWIND TAKAFUL MALAYSIA BHD", ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"),
                                        ("No Kenderaan", "WXY1234")] + LICENCE_PAIR)
    assert dates(labelled) != ("2025-11-20", "2026-11-19")


def test_the_licence_s_pair_under_the_number_with_the_app_s_car_icon_before_it_is_read():
    # the insurer's name, its pair, the vehicle's number alone on a line but for the app's car icon at its left (read
    # as a mark, or a letter), then the licence's pair
    rows = SCREEN_HEAD + ["NORTHWIND TAKAFUL MALAYSIA AM", ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"),
                          "WXY1234"] + LICENCE_PAIR
    for icon in ("=", "o", "©", "|"):
        lines = cells(rows) + [_at(icon, 10, 50 + 60 * 8)]
        out = roadtax.parse([page(lines)], today=TODAY)
        assert out["fields"] == {"plate_number": "WXY1234", "period_start": "2025-11-21", "expiry_date": "2026-11-20",
                                 "owner_name": "AHMAD BIN ALI"}, icon
        assert out["extra"] == {"expired": True} and roadtax.layout(lines) == DIGITAL, icon
    # a word at the number's left is a label, and the number its value: the pair under it is not taken for the licence's
    # by that number
    labelled = cells(SCREEN_HEAD[:4] + ["NORTHWIND TAKAFUL MALAYSIA AM", ("Tarikh Mula", "20/11/2025"), ("Tarikh Luput", "19/11/2026"),
                                        ("No Kenderaan", "WXY1234")] + LICENCE_PAIR)
    assert dates(labelled) != ("2025-11-20", "2026-11-19")
