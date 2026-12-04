"""The hint of what a document is (document_type, document_name, side), as the eKYC server sends it."""
import base64
import io

import pytest
from PIL import Image, ImageDraw

from app import engine, hints, service
from tests import synth

HINT = {"document_type": "driving_licence", "document_name": "Driving licence", "side": "front"}


def photo(share: float = 0.9) -> bytes:
    """A 2000 by 1500 photo, as the eKYC server sends one, of an identity card `share` of its width."""
    width = int(2000 * share)
    card = synth.identity_card().resize((width, int(width * 806 / 1280)), Image.LANCZOS)
    table = Image.new("RGB", (2000, 1500), (118, 96, 74))
    table.paste(card, ((2000 - card.width) // 2, (1500 - card.height) // 2))
    buf = io.BytesIO()
    table.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def small_print() -> bytes:
    """A tall page of small print: no card, whatever is said of it."""
    page = Image.new("RGB", (2000, 2600), "white")
    d = ImageDraw.Draw(page)
    for n in range(12):
        d.text((120, 150 + 180 * n), f"Clause {n + 1} of the policy: the cover ends where the premium is unpaid",
               fill="black", font=synth._font(20))
    buf = io.BytesIO()
    page.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def test_a_hint_keeps_what_is_known_and_drops_the_rest():
    assert hints.clean(**HINT) == {"document_type": "driving_licence", "side": "front"}
    assert hints.clean(" National_ID ", None, "BACK") == {"document_type": "national_id", "side": "back"}
    assert hints.clean("spaceship", "Spaceship", "inside") is None
    assert hints.clean("spaceship", None, "back") == {"side": "back"}
    assert hints.clean(7, ["x"], {"a": 1}) is None  # JSON may carry anything
    assert hints.clean() is None
    assert hints.is_card({"document_type": "national_id"}) and not hints.is_card({"document_type": "passport"})
    assert not hints.is_card(None) and not hints.is_card({"side": "front"})
    assert hints.CARDS <= set(hints.TYPES)


@pytest.fixture
def options_seen(monkeypatch):
    """The reading options each request arrives with; nothing is read."""
    seen = []

    def run(data, options, max_pages):
        seen.append(options)
        return {"document_type": None, "document_label": None, "pages": [], "text": "", "duration_ms": 0}
    monkeypatch.setattr(service, "run", run)
    return seen


def test_the_hint_arrives_in_json_and_in_a_form_and_is_not_the_type_option(client, api_key, options_seen):
    data = synth.image_bytes(["HELLO"])
    r = client.post("/v1/ocr", json={"file": base64.b64encode(data).decode(), "detail": "text", **HINT}, headers=api_key)
    assert r.status_code == 200, r.text
    r = client.post("/v1/ocr", files={"file": ("a.png", data, "image/png")}, data={"detail": "text", **HINT}, headers=api_key)
    assert r.status_code == 200, r.text
    for options in options_seen:
        assert options["hint"] == {"document_type": "driving_licence", "side": "front"}
        assert options["extract"] is None and options["detail"] == "text"  # a plain reading: no fields are asked for


def test_without_a_hint_the_options_are_as_they_were(client, api_key, options_seen):
    data = synth.image_bytes(["HELLO"])
    assert client.post("/v1/ocr", json={"file": base64.b64encode(data).decode()}, headers=api_key).status_code == 200
    assert client.post("/v1/ocr", files={"file": ("a.png", data, "image/png")}, headers=api_key).status_code == 200
    assert all("hint" not in options for options in options_seen) and len(options_seen) == 2


def test_an_unknown_hint_is_ignored_never_refused(client, api_key, options_seen):
    file = base64.b64encode(synth.image_bytes(["HELLO"])).decode()
    for body in ({"document_type": "spaceship", "document_name": "Spaceship", "side": "inside"},
                 {"document_type": 12, "document_name": None, "side": ["front"]},
                 {"document_type": "", "side": ""}):
        r = client.post("/v1/ocr", json={"file": file, **body}, headers=api_key)
        assert r.status_code == 200, r.text
    r = client.post("/v1/ocr", files={"file": ("a.png", synth.image_bytes(["HELLO"]), "image/png")},
                    data={"document_type": "motor_insurance", "side": "left"}, headers=api_key)  # this service's own kind: no id
    assert r.status_code == 200, r.text
    assert all("hint" not in options for options in options_seen) and len(options_seen) == 4
    # the part that is known is kept beside the part that is not
    client.post("/v1/ocr", json={"file": file, "document_type": "spaceship", "side": "back"}, headers=api_key)
    assert options_seen[-1]["hint"] == {"side": "back"}


@pytest.fixture
def sizes(monkeypatch):
    """The size the lines were looked for at in each reading of a picture (None: the picture as it is)."""
    seen = []
    read = engine.read

    def spy(img, script=None):
        seen.append(engine._find_at.get())
        return read(img, script)
    monkeypatch.setattr(engine, "read", spy)
    return seen


def test_a_card_said_to_be_one_is_looked_over_small_and_reads_the_same(client, api_key, need_engine, sizes):
    file = base64.b64encode(photo()).decode()
    plain = client.post("/v1/ocr", json={"file": file, "detail": "text"}, headers=api_key)
    assert plain.status_code == 200, plain.text
    assert sizes and set(sizes) == {None} and "read_as" not in plain.json()["pages"][0]
    del sizes[:]
    hinted = client.post("/v1/ocr", json={"file": file, "detail": "text", "document_type": "national_id",
                                          "document_name": "MyKad", "side": "front"}, headers=api_key)
    assert hinted.status_code == 200, hinted.text
    assert sizes and set(sizes) == {engine.CARD_SIDE}
    a, b = plain.json(), hinted.json()
    assert b["pages"][0]["read_as"] == "card"
    assert b["text"] == a["text"] and "850412-10-5759" in b["text"] and "LIM AH KOW" in b["text"]
    assert b["document_type"] == a["document_type"] == "mykad"  # named from the reading, not from the hint
    assert set(b) == set(a) and "lines" not in b["pages"][0]  # the same answer: text, and no fields
    del sizes[:]
    form = client.post("/v1/ocr", files={"file": ("card.jpg", photo(), "image/jpeg")},
                       data={"detail": "text", "document_type": "national_id", "side": "front"}, headers=api_key)
    assert form.status_code == 200 and form.json()["pages"][0]["read_as"] == "card" and form.json()["text"] == a["text"]
    assert set(sizes) == {engine.CARD_SIDE}


def test_other_kinds_and_unknown_ones_are_read_as_without_a_hint(client, api_key, need_engine, sizes):
    file = base64.b64encode(photo()).decode()
    for kind in ("passport", "vehicle_insurance", "spaceship"):
        r = client.post("/v1/ocr", json={"file": file, "detail": "text", "document_type": kind, "side": "front"}, headers=api_key)
        assert r.status_code == 200, r.text
        assert "read_as" not in r.json()["pages"][0] and "850412-10-5759" in r.json()["text"]
    assert set(sizes) == {None}


def test_small_print_sent_as_a_card_is_read_whole(client, api_key, need_engine, sizes):
    file = base64.b64encode(small_print()).decode()
    plain = client.post("/v1/ocr", json={"file": file, "detail": "text"}, headers=api_key).json()
    del sizes[:]
    r = client.post("/v1/ocr", json={"file": file, "detail": "text", "document_type": "national_id"}, headers=api_key)
    assert r.status_code == 200, r.text
    assert sizes[0] == engine.CARD_SIDE and set(sizes[1:]) == {None}  # one look on the small copy, then whole
    assert "read_as" not in r.json()["pages"][0]
    assert r.json()["text"] == plain["text"] and "Clause 12 of the policy" in r.json()["text"]


def test_a_picture_no_larger_than_the_copy_is_read_as_it_is(need_engine):
    import numpy as np
    card = np.ascontiguousarray(np.array(synth.identity_card())[:, :, ::-1])  # 1280 by 806
    assert engine.read_card(card) is None


def test_the_hint_is_not_used_where_fields_are_read(need_engine, sizes):
    options = service.clean_options(None, "text", False, "mykad")
    options["hint"] = {"document_type": "national_id"}
    out = service.run(photo(), options, 2)
    assert out["document_type"] == "mykad" and out["fields"]["id_number"] == "850412-10-5759"
    assert set(sizes) == {None}


def test_the_hint_is_in_the_api_description(client):
    spec = client.get("/openapi.json").json()
    post = spec["paths"]["/v1/ocr"]["post"]
    assert "read_as" in post["description"] and "national_id" in post["description"]
    for body in post["requestBody"]["content"].values():
        assert {"document_type", "document_name", "side"} <= set(body["schema"]["properties"])
        assert body["schema"]["required"] == ["file"]
