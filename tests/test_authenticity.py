"""POST /v1/authenticity/check on made-up pictures: clean pages and their benign edits stay clear,
each forgery gives its reason, and the answer keeps GET.ride's contract exactly."""
import hashlib
import json
import pathlib

import pytest

from app import authenticity as A
from tests import authenticity_synth as S
from tests import synth

ROOT = pathlib.Path(__file__).resolve().parent.parent
KEYS = ["schema_version", "check_id", "input_sha256", "status", "recommended_action", "reasons", "checks",
        "model_versions", "policy_version"]


@pytest.fixture(scope="module")
def page():
    """A phone photo of a made-up page (decoded pixels, and the camera's own JPEG with its EXIF)."""
    photo = S.photographed(S.document(1200, 1600, 3), 3)
    original = S.jpeg(photo, 92, S.camera_exif(thumbnail=S.thumbnail_of(photo)))
    return photo, original, S.decode(original)


def check(data, document_type=None, side=None, read_text=None):
    r = A.check(data, document_type, side, 5, read_text)
    r.pop("_duration_ms")
    return r


def codes(r):
    return sorted({x["code"] for x in r["reasons"]})


def post(client, key, data, name="photo.jpg", **form):
    return client.post("/v1/authenticity/check", files={"file": (name, data, "application/octet-stream")},
                       data=form, headers=key)


def test_a_clean_photo_is_clear_and_the_answer_keeps_the_contract(client, api_key, page):
    _, original, _ = page
    r = post(client, api_key, original, document_type="driving_licence", side="front")
    assert r.status_code == 200, r.text
    body = r.json()
    assert list(body) == KEYS
    assert body["schema_version"] == "1" and body["policy_version"] == A.POLICY_VERSION
    assert body["check_id"].startswith("auth_") and len(body["check_id"]) == 37
    assert body["input_sha256"] == hashlib.sha256(original).hexdigest()
    assert (body["status"], body["recommended_action"], body["reasons"]) == ("clear", "continue", [])
    assert [c["name"] for c in body["checks"]] == list(A.CHECKS)
    for c in body["checks"]:
        assert set(c) == {"name", "result", "score", "page"} and c["page"] == 1
        assert c["result"] in ("pass", "flag", "skip") and 0.0 <= c["score"] <= 1.0
    reserved = [c for c in body["checks"] if c["name"] in ("ai_generated", "ai_edited", "text_altered")]
    assert [(c["result"], c["score"]) for c in reserved] == [("skip", 0.0)] * 3
    assert set(body["model_versions"]) == set(A.CHECKS)
    assert body["check_id"] != post(client, api_key, original).json()["check_id"]


@pytest.mark.parametrize("how", ["crop", "rotate90", "rotate", "resize", "brightness", "contrast", "hdr"])
def test_benign_edits_stay_clear(page, how):
    _, _, decoded = page
    r = check(S.jpeg(S.benign(decoded, how), 90))
    assert (r["status"], r["reasons"]) == ("clear", []), how


def test_one_resave_a_png_and_an_earlier_low_quality_crop_stay_clear(page):
    photo, _, decoded = page
    for data in (S.jpeg(decoded, 85), S.png(decoded), S.jpeg(S.document(1200, 1600, 3), 90),
                 S.jpeg(S.benign(S.decode(S.jpeg(photo, 70)), "crop"), 90)):
        r = check(data)
        assert (r["status"], r["reasons"]) == ("clear", [])


def test_a_vehicle_photo_with_a_tiled_wall_is_clear():
    data = S.jpeg(S.photographed(S.vehicle(1200, 900, 2), 2), 92, S.camera_exif())
    assert check(data, "vehicle_photo", "photo-front")["status"] == "clear"


def test_a_region_copied_elsewhere_is_copy_move(client, api_key, page):
    _, _, decoded = page
    body = post(client, api_key, S.jpeg(S.copy_move(decoded), 90)).json()
    assert (body["status"], body["recommended_action"]) == ("suspicious", "resubmit")
    assert {"code": "copy_move", "severity": "high", "page": 1} in body["reasons"]
    assert "recompressed_regions" not in codes(body)


def test_a_printed_word_or_crest_shown_twice_is_no_copy():
    # the made-up page prints the same crest twice and the same words in every row of its table
    clean = S.document(1200, 1600, 5)
    assert check(S.png(clean))["status"] == "clear"
    assert check(S.jpeg(S.photographed(clean, 5, noise=5.0), 90))["status"] == "clear"


def test_a_patch_from_another_jpeg_is_recompressed_regions(page):
    _, _, decoded = page
    r = check(S.jpeg(S.paste_recompressed(decoded, 50, seed=3), 90))
    assert r["status"] == "suspicious" and "recompressed_regions" in codes(r)
    assert "copy_move" not in codes(r)
    # a clean, noiseless patch in a noisy photo: its noise disagrees with the ring around it as well
    r = check(S.jpeg(S.paste_recompressed(decoded, 70, seed=3, digital=True), 90))
    assert {"recompressed_regions", "splice"} <= set(codes(r))
    assert all(x["severity"] == "high" for x in r["reasons"] if x["code"] in ("splice", "recompressed_regions"))


def test_tiny_or_blurred_is_low_quality(page):
    _, _, decoded = page
    for data in (S.jpeg(decoded[::4, ::4].copy(), 90), S.jpeg(S.blurred(decoded, 4), 90)):
        r = check(data)
        assert (r["status"], r["recommended_action"], codes(r)) == ("inconclusive", "resubmit", ["low_quality"])
    small_vehicle = S.jpeg(S.photographed(S.vehicle(700, 520, 1), 1), 92, S.camera_exif())
    assert check(small_vehicle, "vehicle_photo")["status"] == "clear"  # a photo may be smaller than a document
    assert codes(check(small_vehicle, "mykad")) == ["low_quality"]


def test_a_file_that_is_no_picture_is_unsupported(client, api_key):
    for data, name in ((b"just some text, no picture", "a.txt"), (b"%PDF-1.4 broken", "a.pdf"),
                       ((ROOT / "tests" / "pictures" / "locked.pdf").read_bytes(), "locked.pdf"),
                       ((ROOT / "tests" / "pictures" / "quote.docx").read_bytes(), "quote.docx")):
        body = post(client, api_key, data, name).json()
        assert (body["status"], body["recommended_action"]) == ("inconclusive", "review"), name
        assert body["reasons"] == [{"code": "unsupported_file", "severity": "medium", "page": 1}]
        assert body["input_sha256"] == hashlib.sha256(data).hexdigest()
        assert all(c["result"] == "skip" for c in body["checks"])


def test_a_screenshot_is_never_suspicious_and_the_myjpj_app_passes():
    other = check(S.png(S.screenshot(title="Contoh App")), read_text=lambda img: ["Contoh App", "Open", "Share"])
    assert (other["status"], other["reasons"]) == ("clear", [{"code": "screen_capture", "severity": "low", "page": 1}])
    app = check(S.png(S.screenshot()), "vehicle_registration", read_text=lambda img: ["MyJPJ", "Vehicle Information"])
    assert (app["status"], app["reasons"]) == ("clear", [])
    assert [c for c in app["checks"] if c["name"] == "screen_capture"][0]["result"] == "pass"
    # without a reader it cannot be known to be the app: noted, and still clear
    assert check(S.jpeg(S.screenshot(), 90))["status"] == "clear"


def test_the_myjpj_app_is_told_by_the_services_own_reader(client, api_key, need_engine):
    body = post(client, api_key, S.png(S.screenshot()), "shot.png", document_type="vehicle_registration").json()
    assert (body["status"], body["reasons"]) == ("clear", [])


def test_a_photo_of_a_screen_is_screen_capture(monkeypatch):
    data = S.jpeg(S.screen_photo(S.document(1200, 1600, 4), 4), 92, S.camera_exif())
    r = check(data, "driving_licence")
    assert (r["status"], r["recommended_action"]) == ("inconclusive", "review")
    assert r["reasons"] == [{"code": "screen_capture", "severity": "medium", "page": 1}]
    monkeypatch.setattr(A, "PHOTO_OF_SCREEN_STATUS", "suspicious")  # the one constant the owner may change
    assert (check(data)["status"], check(data)["recommended_action"]) == ("suspicious", "resubmit")


def test_an_editors_name_in_exif_is_metadata_only_and_still_clear(page):
    photo, _, _ = page
    r = check(S.jpeg(photo, 92, S.camera_exif(software="Adobe Photoshop 25.1 (Windows)")))
    assert (r["status"], r["reasons"]) == ("clear", [{"code": "metadata_inconsistent", "severity": "low", "page": 1}])
    later = S.camera_exif(taken="2026:11:22 09:00:00", changed="2026:11:20 09:00:00")  # taken after it was changed
    assert codes(check(S.jpeg(photo, 92, later))) == ["metadata_inconsistent"]
    edited = S.jpeg(S.copy_move(photo), 92, S.camera_exif(thumbnail=S.thumbnail_of(photo)))  # the old thumbnail kept
    assert codes(check(edited)) == ["copy_move", "metadata_inconsistent"]


def test_pdf_pages_are_checked_and_a_born_digital_page_skips_the_camera_checks(client, api_key, page):
    photo, _, _ = page
    body = post(client, api_key, S.scanned_pdf(photo), "scan.pdf", document_type="bank_letter", side="page-1").json()
    assert body["status"] == "clear" and {c["page"] for c in body["checks"]} == {1}
    assert {c["name"]: c["result"] for c in body["checks"]}["copy_move"] == "pass"
    text = synth.text_pdf("Surat Pengesahan Bank\nNama: Contoh Pemandu\nNo akaun: 1234 5678 9012\nTarikh: 01/11/2026")
    body = post(client, api_key, text, "letter.pdf").json()
    assert (body["status"], body["reasons"]) == ("clear", [])
    looked = {c["name"]: c["result"] for c in body["checks"]}
    assert looked["metadata_inconsistent"] == "pass"
    assert all(looked[n] == "skip" for n in ("low_quality", "screen_capture", "copy_move", "recompressed_regions", "splice"))


def test_bad_document_type_or_side_is_refused_and_a_key_is_needed(client, api_key, page):
    _, original, _ = page
    for form in ({"document_type": "selfie"}, {"side": "top"}, {"side": "page-0"}, {"side": "page-x"}):
        r = post(client, api_key, original, **form)
        assert r.status_code == 422 and r.json()["error"] == "bad_request", form
    assert post(client, api_key, original, side="page-12", document_type="other").status_code == 200
    for headers in ({}, {"X-API-Key": "ok_wrong"}):
        r = client.post("/v1/authenticity/check", files={"file": ("a.jpg", original, "image/jpeg")}, headers=headers)
        assert r.status_code == 401
    r = post(client, api_key, original, pdf_password="secret")
    assert r.status_code == 422 and r.json()["error"] == "bad_request"


def test_each_call_leaves_a_line_with_codes_only(client, page):
    from sqlalchemy import select
    from app.db import AuthenticityCheck, Usage, session_scope
    from tests.conftest import make_client
    made = make_client(client, "authenticity-lines")
    key = {"X-API-Key": made["api_key"]}
    _, _, decoded = page
    data = S.jpeg(S.copy_move(decoded), 90)
    body = post(client, key, data, document_type="mykad", side="back").json()
    with session_scope() as db:
        row = db.get(AuthenticityCheck, body["check_id"])
        assert (row.client_id, row.input_sha256, row.status, row.reasons) == (
            made["id"], hashlib.sha256(data).hexdigest(), "suspicious", "copy_move")
        assert (row.document_type, row.side, row.policy_version) == ("mykad", "back", A.POLICY_VERSION)
        used = db.scalars(select(Usage).where(Usage.client_id == made["id"])).all()
        assert [(u.kind, u.ok, u.pages, u.size_bytes) for u in used] == [("authcheck", True, 1, len(data))]


def test_a_temporary_failure_asks_for_a_retry(monkeypatch, page):
    _, original, _ = page

    def out_of_memory(*a):  # noqa: ANN002
        raise MemoryError()
    monkeypatch.setattr(A, "check_copy_move", out_of_memory)
    r = check(original)
    assert (r["status"], r["recommended_action"]) == ("inconclusive", "retry")


def test_a_failing_check_makes_it_inconclusive_not_a_500(monkeypatch, page):
    _, original, _ = page

    def broken(*a):  # noqa: ANN002
        raise ValueError("a bug")
    monkeypatch.setattr(A, "check_recompressed_regions", broken)
    r = check(original)
    assert (r["status"], r["recommended_action"]) == ("inconclusive", "review")
    assert {c["name"]: c["result"] for c in r["checks"]}["recompressed_regions"] == "skip"


def test_the_fixtures_keep_the_contract():
    seen = set()
    for path in sorted((ROOT / "sdk" / "fixtures").glob("authenticity_*.json")):
        body = json.loads(path.read_text())
        assert list(body) == KEYS, path.name
        assert body["schema_version"] == "1" and len(body["input_sha256"]) == 64
        assert all(r["code"] in A.REASON_CODES and r["severity"] in ("low", "medium", "high") for r in body["reasons"])
        assert [c["name"] for c in body["checks"]] == list(A.CHECKS) and set(body["model_versions"]) == set(A.CHECKS)
        seen.add(body["status"])
    assert seen == {"clear", "suspicious", "inconclusive"}
