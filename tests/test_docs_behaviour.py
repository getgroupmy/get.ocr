"""What the README says of a call, held against what the call does."""
import base64
from pathlib import Path

from app import service
from tests import synth

README = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")


def test_a_json_option_that_takes_one_value_refuses_a_list_or_an_object(client, api_key, monkeypatch):
    def never(*a, **k):
        raise AssertionError("the file was read")
    monkeypatch.setattr(service, "analyse", never)
    monkeypatch.setattr(service, "run", never)
    file = base64.b64encode(b"not looked at").decode()
    for path in ("/v1/analyse", "/v1/ocr", "/v1/extract", "/v1/jobs"):
        for name in ("external_ref", "force_ocr", "marks", "codes", "split", "include_text", "pdf_password"):
            if path == "/v1/analyse" and name in ("split", "include_text"):
                continue  # refused there as options of another call, below
            for value in ({"driver": 17}, ["x", "y"], [True]):
                r = client.post(path, json={"file": file, name: value}, headers=api_key)
                assert (r.status_code, r.json()["error"]) == (422, "bad_request"), (path, name, value, r.text)
                assert name in r.json()["message"]


def test_analyse_refuses_another_calls_option_with_what_to_send_instead_whatever_it_holds(client, api_key):
    file = base64.b64encode(b"not looked at").decode()
    for name, instead in (("split", "split=true"), ("include_text", "want=read"), ("document_type", "expect"),
                          ("fields", "type=custom")):
        for value in (True, [True], {"x": 1}, "yes"):
            r = client.post("/v1/analyse", json={"file": file, name: value}, headers=api_key)
            assert (r.status_code, r.json()["error"]) == (422, "bad_request"), (name, value, r.text)
            assert "is not an option of this call" in r.json()["message"] and instead in r.json()["message"]
    said = " ".join(README.split())
    assert "A hint (`document_type`, `document_name`, `side`) is the exception" not in said


def test_a_json_switch_or_ref_sent_as_one_value_is_still_taken(client, api_key):
    file = base64.b64encode(synth.text_pdf("A made up note for a test")).decode()
    r = client.post("/v1/ocr", json={"file": file, "external_ref": "made-up-ref-1", "codes": False, "marks": "false"},
                    headers=api_key)
    assert r.status_code == 200, r.text
    rows = client.get("/v1/documents?external_ref=made-up-ref-1", headers=api_key).json()["documents"]
    assert len(rows) == 1 and rows[0]["external_ref"] == "made-up-ref-1"
    # a hint is never refused, whatever it holds
    r = client.post("/v1/ocr", json={"file": file, "document_type": {"x": 1}, "side": ["front"]}, headers=api_key)
    assert r.status_code == 200, r.text


def test_a_text_layer_page_comes_with_its_lines_as_the_readme_says(client, api_key):
    pdf = synth.text_pdf("Page one of a made up letter")
    r = client.post("/v1/ocr", files={"file": ("t.pdf", pdf, "application/pdf")}, headers=api_key)
    page = r.json()["pages"][0]
    assert page["source"] == "text_layer" and page["confidence"] is None
    assert [line["text"] for line in page["lines"]] == ["Page one of a made up letter"]
    assert page["lines"][0]["confidence"] is None and (page["width"], page["height"]) == (612, 792)
    said = " ".join(README.split())
    assert "(no `lines` or `confidence` then)" not in said
    assert "is the PDF's own text. A line added from a picture on the page carries `\"added\": true`" in said
    assert "every `box` are in PDF points" in said


def test_a_line_added_from_a_picture_on_a_text_layer_page_keeps_its_confidence(client, api_key):
    pdf = synth.letterhead_pdf(["MADE UP TRADING SDN BHD"], "Dear customer, a made up letter.")
    r = client.post("/v1/ocr", files={"file": ("l.pdf", pdf, "application/pdf")}, headers=api_key)
    assert r.status_code == 200, r.text
    page = r.json()["pages"][0]
    assert page["source"] == "text_layer" and page["confidence"] is None
    added = [line for line in page["lines"] if line.get("added")]
    own = [line for line in page["lines"] if not line.get("added")]
    assert added and all(isinstance(line["confidence"], float) for line in added), page["lines"]
    assert own and all(line["confidence"] is None for line in own)
    assert all(0 <= x <= page["width"] and 0 <= y <= page["height"] for line in page["lines"] for x, y in line["box"])
