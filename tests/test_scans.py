"""A scanned PDF page is read as a viewer shows it: turned upright, its strips together, and with a line typed on it."""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from controller_inbox import ocr, page_view, vision
from controller_inbox.documents import pdf_text

LINES = ["INVOICE INV-20417", "Harbor Steel LLC", "Invoice date: 09/14/2026", "Due date: 10/14/2026", "Subtotal 4,467.00", "Total due $4,846.75"]


def _sheet(lines: list[str]) -> Image.Image:
    page = Image.new("L", (1275, 1650), 255)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(size=34)
    for n, line in enumerate(lines):
        draw.text((110, 150 + n * 80), line, fill=0, font=font)
    return page


def _written(pictures: list[tuple[Image.Image, tuple[float, float, float, float]]], typed: list[tuple[float, float, str]], *, size=(612, 792), turn: int = 0) -> bytes:
    """A one-page PDF: each picture in its box (x, y, width, height), then the typed words."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>", b"", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    drawn = []
    for n, (picture, (x, y, w, h)) in enumerate(pictures):
        jpeg = io.BytesIO()
        picture.convert("L").save(jpeg, "JPEG", quality=85)
        head = f"<< /Type /XObject /Subtype /Image /Width {picture.width} /Height {picture.height} /ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpeg.getvalue())} >>"
        objects.append(head.encode() + b"\nstream\n" + jpeg.getvalue() + b"\nendstream")
        drawn.append(f"q {w:.2f} 0 0 {h:.2f} {x:.2f} {y:.2f} cm /Im{n} Do Q")
    drawn += [f"BT /F1 9 Tf 1 0 0 1 {x} {y} Tm ({words}) Tj ET" for x, y, words in typed]
    content = "\n".join(drawn).encode()
    names = " ".join(f"/Im{n} {n + 6} 0 R" for n in range(len(pictures)))
    objects[2] = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {size[0]} {size[1]}] /Rotate {turn} /Contents 4 0 R "
        f"/Resources << /Font << /F1 5 0 R >> /XObject << {names} >> >> >>"
    ).encode()
    objects[3] = b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % at for at in offsets)
    return out + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)


def _pdf(sheet: Image.Image, *, turn: int = 0, strips: int = 1, typed: str = "") -> bytes:
    """A scan as scanners save it: the page's pixels ``turn`` degrees round and the page marked as turned, or the
    sheet cut into strips, or a line typed at its foot (a scanning app's name)."""
    width, height = (792, 612) if turn in (90, 270) else (612, 792)
    sheet = sheet.rotate(turn, expand=True) if turn else sheet
    step = -(-sheet.height // strips)
    pieces = []
    for top in range(0, sheet.height, step):
        foot = min(top + step, sheet.height)
        pieces.append((sheet.crop((0, top, sheet.width, foot)), (0, height - height * foot / sheet.height, width, height * (foot - top) / sheet.height)))
    return _written(pieces, [(150, 12, typed)] if typed else [], size=(width, height), turn=turn)


@pytest.fixture()
def given(monkeypatch) -> list[Image.Image]:
    """The pictures OCR was given, instead of reading them."""
    seen: list[Image.Image] = []

    def read(data: bytes) -> str:
        seen.append(Image.open(io.BytesIO(data)).convert("L"))
        return "\n".join(LINES)

    monkeypatch.setattr(ocr, "engine_name", lambda: "RapidOCR")
    monkeypatch.setattr(ocr, "image_text", read)
    return seen


@pytest.mark.parametrize("how", [{"turn": 90}, {"turn": 180}, {"turn": 270}, {"strips": 10}])
def test_a_scan_is_given_to_ocr_as_a_viewer_shows_it(given, how):
    text = pdf_text(_pdf(_sheet(LINES), **how))
    assert "Total due $4,846.75" in text and len(given) == 1
    shown = given[0]
    assert shown.height > shown.width, "upright, whatever way it was fed"
    _left, top, _right, foot = shown.point(lambda value: 255 if value < 128 else 0).getbbox()
    assert top < 0.12 * shown.height and 0.3 * shown.height < foot < 0.4 * shown.height, "the whole sheet, the right way up"


@pytest.mark.parametrize("typed", ["Scanned with CamScanner", "From: 208 555 1212  To: Accounts payable  09/14/2026 10:33 AM  Page 1 of 1"])
def test_a_scan_with_a_line_typed_on_it_is_still_read(given, typed):
    data = _pdf(_sheet(LINES), typed=typed)
    text = pdf_text(data)
    assert text.startswith("[Scanned page 1 read with OCR") and "INVOICE INV-20417" in text
    assert all(word in text for word in typed.split()), "the typed words are kept"
    # The Page tab and the vision model take it for a scan too.
    assert vision.scanned_pages(data) == [1] and page_view._text_layer(data, 1) is None


def test_a_page_typed_over_a_picture_is_read_from_its_own_words(given):
    """A short receipt on a designed background: a few lines of real text are exact, and are not read by OCR."""
    lines = ["Palouse Signs", "Receipt 88120", "Paid 09/14/2026", "Total $310.00"]
    data = _written([(Image.new("L", (300, 400), 240), (0, 0, 612, 792))], [(72, 700 - 20 * n, line) for n, line in enumerate(lines)])
    text = pdf_text(data)
    assert "Receipt 88120" in text and "Scanned" not in text and not given
    assert vision.scanned_pages(data) == []


def test_without_the_page_renderer_a_scans_own_pictures_are_read(given, monkeypatch):
    monkeypatch.setattr(vision, "can_render", lambda: False)
    text = pdf_text(_pdf(_sheet(LINES)))
    assert "Total due $4,846.75" in text and given[0].size == (1275, 1650)


def test_a_pdf_that_declares_a_huge_picture_is_not_drawn_for_ocr(given, monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PIXELS", 1000 * 1000)
    monkeypatch.setattr(vision, "render", lambda *a, **k: pytest.fail("the page was drawn"))
    pdf_text(_pdf(_sheet(LINES)))


def test_a_stamped_scan_fed_sideways_is_read_by_ocr():
    if ocr.engine_name() != "RapidOCR":
        pytest.skip("RapidOCR not installed")
    text = pdf_text(_pdf(_sheet(LINES), turn=90, typed="Scanned with CamScanner"))
    for words in ("INV-20417", "Due date: 10/14/2026", "$4,846.75"):
        assert words in text
