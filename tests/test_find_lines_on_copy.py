"""A large photo has its lines looked for on a smaller copy, and each line read from the photo itself:
the same text, sooner. Pictures no longer than the copy, PDFs and the setting at 0 are read as before."""
import cv2
import numpy as np
import pytest

from app import engine, service
from app.config import get_settings

pytestmark = pytest.mark.skipif(not engine.available(), reason="the OCR engine is not installed")


def _photo(width, height):
    """A made-up page photographed: lines of large print on a grey-white ground."""
    img = np.full((height, width, 3), 235, np.uint8)
    rows = ["INVOICE NO 4821", "TOTAL AMOUNT 1250.00", "MADE UP TRADING SDN BHD", "DATE 12-03-2026"]
    for i, text in enumerate(rows):
        cv2.putText(img, text, (int(width * 0.08), int(height * (0.2 + 0.18 * i))), cv2.FONT_HERSHEY_SIMPLEX,
                    width / 900, (20, 20, 20), max(2, width // 500))
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    return jpg.tobytes()


@pytest.fixture
def sides(monkeypatch):
    """The longer side each search for lines was asked to look at (None: the picture as it is)."""
    seen = []
    real = engine._finding_at

    def spy(eng, side):  # noqa: ANN001, ANN202
        seen.append(side)
        return real(eng, side)
    monkeypatch.setattr(engine, "_finding_at", spy)
    return seen


def _texts(data):
    r = service.recognise(data, service.clean_options(None, None, False), 3)
    return [ln["text"] for p in r["pages"] for ln in p["lines"]]


def test_a_large_photo_is_searched_on_a_copy_and_reads_the_same(sides, monkeypatch):
    data = _photo(2800, 2100)
    monkeypatch.setattr(get_settings(), "find_lines_side", 0)
    before = _texts(data)
    assert sides and set(sides) == {None}
    sides.clear()
    monkeypatch.setattr(get_settings(), "find_lines_side", 2000)
    after = _texts(data)
    assert sides and set(sides) == {2000}
    assert after == before and any("1250.00" in t for t in after)


def test_a_photo_no_longer_than_the_copy_is_read_as_before(sides, monkeypatch):
    monkeypatch.setattr(get_settings(), "find_lines_side", 2000)
    _texts(_photo(1900, 1400))
    assert sides and set(sides) == {None}  # never enlarged to the copy's size


def test_the_setting_at_zero_turns_it_off(sides, monkeypatch):
    monkeypatch.setattr(get_settings(), "find_lines_side", 0)
    _texts(_photo(2800, 2100))
    assert sides and set(sides) == {None}


def test_a_card_keeps_its_own_smaller_copy(monkeypatch):
    monkeypatch.setattr(get_settings(), "find_lines_side", 2000)
    token = engine._find_at.set(engine.CARD_SIDE)
    try:
        with engine.lines_on_a_copy(np.zeros((2100, 2800, 3), np.uint8)):
            assert engine._find_at.get() == engine.CARD_SIDE
    finally:
        engine._find_at.reset(token)
    with engine.lines_on_a_copy(np.zeros((2100, 2800, 3), np.uint8)):
        assert engine._find_at.get() == 2000
    assert engine._find_at.get() is None


def test_a_pdf_page_is_not_searched_on_a_copy(sides, monkeypatch):
    from PIL import Image
    import io
    monkeypatch.setattr(get_settings(), "find_lines_side", 1000)  # below the size the page is rendered at
    img = cv2.imdecode(np.frombuffer(_photo(1700, 2200), np.uint8), cv2.IMREAD_COLOR)
    buf = io.BytesIO()
    Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)).save(buf, "PDF", resolution=100)
    r = service.recognise(buf.getvalue(), service.clean_options(None, None, True), 3)
    assert r["kind"] == "pdf" and sides and set(sides) == {None}
