"""Universal document extraction: every ordinary business file becomes text.

These tests use real files generated on the fly (real XLSX, PPTX, PDF, PNG, ZIP,
EML) rather than mocked parsers, so a regression in a library upgrade is caught.
"""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai_company.core.document_extract import (  # noqa: E402
    ExtractionError, SUPPORTED_EXT, detect_kind, extract, has_readable_text, sniff_magic,
)


def _xlsx(path: Path) -> Path:
    import openpyxl
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Q3 Finance"
    sheet.append(["Year", "Revenue", "Margin"])
    sheet.append([2026, 120000, 0.32])
    workbook.create_sheet("Notes")["A1"] = "Headcount plan"
    workbook.save(path)
    return path


def _pptx(path: Path) -> Path:
    from pptx import Presentation
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Q3 Business Review"
    slide.notes_slide.notes_text_frame.text = "Remember the margin caveat"
    deck.save(path)
    return path


def _image_pdf(path: Path) -> Path:
    """A PDF with no text layer — the scanned-invoice case."""
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (1240, 1754), "white")
    ImageDraw.Draw(image).text((100, 100), "INVOICE 12500", fill="black")
    path.write_bytes(b"")
    image.save(path, "PDF", resolution=150)
    return path


def test_xlsx_cells_and_sheet_names_are_extracted(tmp_path):
    path = _xlsx(tmp_path / "fin.xlsx")
    result = extract(path, path.read_bytes())
    assert "Q3 Finance" in result.text and "120000" in result.text
    assert "Headcount plan" in result.text
    assert result.metadata["sheets"] == ["Q3 Finance", "Notes"]


def test_pptx_slides_and_speaker_notes_are_extracted(tmp_path):
    path = _pptx(tmp_path / "deck.pptx")
    result = extract(path, path.read_bytes())
    assert "Q3 Business Review" in result.text
    assert "margin caveat" in result.text
    assert result.metadata["slides"] == 1


def test_scanned_pdf_is_reported_as_unread_without_ocr(tmp_path):
    path = _image_pdf(tmp_path / "scan.pdf")
    result = extract(path, path.read_bytes())
    assert result.pages_without_text == [1]
    assert any("no text layer" in warning for warning in result.warnings)
    assert not any(page.strip() for page in result.pages)


def test_scanned_pdf_uses_the_ocr_callable(tmp_path):
    path = _image_pdf(tmp_path / "scan.pdf")
    calls = []

    def ocr(image: bytes, name: str) -> str:
        calls.append((len(image), name))
        return "INVOICE 12500 EUR due 2026-12-01"

    result = extract(path, path.read_bytes(), ocr=ocr)
    assert calls and calls[0][0] > 500  # a real rendered page, not an empty buffer
    assert "12500" in result.text
    assert result.pages_without_text == []
    assert result.ocr_pages == [1]


def test_image_uses_ocr_and_reports_metadata(tmp_path):
    from PIL import Image
    path = tmp_path / "logo.png"
    Image.new("RGB", (120, 80), "white").save(path)
    plain = extract(path, path.read_bytes())
    assert plain.metadata["width"] == 120 and "OCR" in " ".join(plain.warnings)
    read = extract(path, path.read_bytes(), ocr=lambda image, name: "ACME Ltd")
    assert read.text == "ACME Ltd" and read.ocr_pages == [1]


def test_legacy_office_is_rejected_with_an_actionable_message(tmp_path):
    path = tmp_path / "old.doc"
    path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    with pytest.raises(ExtractionError) as excinfo:
        extract(path, path.read_bytes())
    assert "re-save" in str(excinfo.value).lower()


def test_corrupt_pdf_does_not_leak_parser_internals(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4\nnot really")
    with pytest.raises(ExtractionError) as excinfo:
        extract(path, path.read_bytes())
    message = str(excinfo.value)
    assert "Traceback" not in message and "/tmp" not in message


def test_csv_is_normalised_into_readable_rows(tmp_path):
    path = tmp_path / "rows.csv"
    path.write_text("year,revenue\n2026,120000\n", encoding="utf-8")
    assert extract(path, path.read_bytes()).text.splitlines()[0] == "year, revenue"


def test_email_headers_and_body_are_read(tmp_path):
    path = tmp_path / "note.eml"
    path.write_bytes(b"From: a@example.com\r\nTo: b@example.com\r\nSubject: Deal\r\n\r\nBody line")
    result = extract(path, path.read_bytes())
    assert "Subject: Deal" in result.text and "Body line" in result.text


def test_notebook_cells_are_read(tmp_path):
    path = tmp_path / "nb.ipynb"
    path.write_text(json.dumps({"cells": [{"cell_type": "code", "source": ["print(1)"]}]}))
    assert "print(1)" in extract(path, path.read_bytes()).text


def test_zip_text_members_are_read(tmp_path):
    path = tmp_path / "pack.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("readme.md", "# hello")
        archive.writestr("image.bin", b"\x00\x01\x02")
    result = extract(path, path.read_bytes())
    assert "# hello" in result.text


def test_audio_and_video_are_catalogued_not_transcribed(tmp_path):
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"ID3\x03\x00\x00\x00" + b"\x00" * 64)
    result = extract(audio, audio.read_bytes())
    assert "Audio file" in result.text
    assert any("not transcribed" in warning for warning in result.warnings)

    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    result = extract(video, video.read_bytes())
    assert "Video file" in result.text
    assert any("not analysed" in warning for warning in result.warnings)


def test_unknown_binary_is_refused_and_names_supported_formats(tmp_path):
    path = tmp_path / "blob.bin"
    path.write_bytes(bytes(range(256)) * 40)
    with pytest.raises(ExtractionError) as excinfo:
        extract(path, path.read_bytes())
    assert "Supported" in str(excinfo.value)


def test_mislabelled_pdf_is_detected_by_magic_bytes(tmp_path):
    path = tmp_path / "actually_a_pdf.dat"
    source = tmp_path / "real.pdf"
    _image_pdf(source)
    path.write_bytes(source.read_bytes())
    assert sniff_magic(path.read_bytes()) == "pdf"
    assert extract(path, path.read_bytes()).kind == "pdf"


def test_utf16_without_bom_is_not_decoded_as_text():
    # UTF-16 decoding without a BOM accepts almost any byte sequence, which
    # would turn an unsupported binary into plausible-looking garbage.
    path = Path("blob.dat")
    with pytest.raises(ExtractionError):
        extract(path, b"\x01\x02\x00\x03" * 500)


def test_supported_extensions_cover_office_and_media():
    for suffix in (".xlsx", ".pptx", ".docx", ".pdf", ".png", ".mp4", ".eml", ".zip", ".csv"):
        assert suffix in SUPPORTED_EXT
        assert detect_kind(Path("file" + suffix))


def test_truncation_is_reported_not_silent(tmp_path):
    path = tmp_path / "big.txt"
    path.write_text("word " * 5000, encoding="utf-8")
    result = extract(path, path.read_bytes(), max_chars=500)
    assert len(result.text) <= 500
    assert any("character limit" in warning for warning in result.warnings)


def test_has_readable_text_requires_real_content(tmp_path):
    from PIL import Image
    path = tmp_path / "blank.png"
    Image.new("RGB", (40, 40), "white").save(path)
    assert not has_readable_text(extract(path, path.read_bytes()))
    assert has_readable_text(extract(path, path.read_bytes(), ocr=lambda b, n: "text"))
