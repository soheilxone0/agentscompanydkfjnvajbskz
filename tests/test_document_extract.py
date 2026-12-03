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


def test_spreadsheet_formulas_are_never_silently_blank(tmp_path):
    """A script-written XLSX has no cached results; the formula must survive.

    Excel saves both the formula and its last calculated value. Anything
    generated by openpyxl/pandas/an API saves only the formula, so a reader
    that trusts cached values alone turns those cells into blanks and the
    founder never learns that a number existed.
    """
    import openpyxl
    from ai_company.core.document_extract import extract

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "P&L"
    sheet.append(["Line", "Q1"])
    sheet.append(["Revenue", 120000])
    sheet.append(["COGS", -45000])
    sheet["B4"] = "=B2+B3"
    written = tmp_path / "script.xlsx"
    book.save(written)

    result = extract(written, written.read_bytes(), 20_000_000)
    assert "Revenue, 120000" in result.text and "COGS, -45000" in result.text
    # The formula is kept and labelled, not dropped.
    assert "=B2+B3" in result.text
    assert "(not calculated yet)" in result.text
    assert result.metadata["formula_cells_without_result"] == 1
    assert any("no saved result" in warning for warning in result.warnings)


def test_spreadsheet_uses_cached_formula_results_when_present(tmp_path):
    """When the file does store results, those are what get read."""
    import re
    import zipfile
    import openpyxl
    from ai_company.core.document_extract import extract

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Line", "Q1"])
    sheet.append(["Revenue", 120000])
    sheet.append(["COGS", -45000])
    sheet["B4"] = "=B2+B3"
    source = tmp_path / "plain.xlsx"
    book.save(source)
    cached = tmp_path / "cached.xlsx"
    with zipfile.ZipFile(source) as zin, zipfile.ZipFile(cached, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = data.decode("utf-8")
                text = re.sub(r'<c r="B4"[^>]*>.*?</c>', '<c r="B4"><f>B2+B3</f><v>75000</v></c>', text)
                data = text.encode("utf-8")
            zout.writestr(item, data)

    result = extract(cached, cached.read_bytes(), 20_000_000)
    assert "75000" in result.text and "=B2+B3" not in result.text
    assert result.metadata["formula_cells_without_result"] == 0
    assert result.warnings == []


def test_spreadsheet_keeps_sheet_names_and_merged_text(tmp_path):
    """Sheet names are structure a reader must see, and merged text must not vanish."""
    import openpyxl
    from ai_company.core.document_extract import extract

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "2026 P&L"
    sheet["A1"] = "Income Statement"
    sheet.merge_cells("A1:C1")
    sheet.append(["Line", "Q1", "Q2"])
    second = book.create_sheet("Headcount")
    second.append(["Engineer", 4])
    written = tmp_path / "sheets.xlsx"
    book.save(written)

    result = extract(written, written.read_bytes(), 20_000_000)
    assert "### Sheet: 2026 P&L" in result.text
    assert "### Sheet: Headcount" in result.text
    assert "Income Statement" in result.text
    assert result.metadata["sheets"] == ["2026 P&L", "Headcount"]


def test_zip_reads_documents_not_only_plain_text(tmp_path):
    """A delivery archive normally holds the deliverable, not a .txt file.

    Listing an entry and moving on would leave the XLSX/DOCX — the part anyone
    actually wants — out of the index, while still reporting success.
    """
    import io
    import zipfile
    import openpyxl
    from docx import Document
    from ai_company.core.document_extract import extract

    book = openpyxl.Workbook()
    book.active.append(["Item", "EUR"])
    book.active.append(["Ads", 5000])
    workbook_bytes = io.BytesIO()
    book.save(workbook_bytes)
    document = Document()
    document.add_paragraph("Statement of work: winter campaign by week 46.")
    document_bytes = io.BytesIO()
    document.save(document_bytes)
    nested = io.BytesIO()
    with zipfile.ZipFile(nested, "w") as job:
        job.writestr("terms.txt", "Payment due in 30 days.")
    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, "w") as job:
        job.writestr("budget.xlsx", workbook_bytes.getvalue())
        job.writestr("sow.docx", document_bytes.getvalue())
        job.writestr("legal/terms.zip", nested.getvalue())

    result = extract(tmp_path / "bundle.zip", bundle.getvalue(), 20_000_000)
    assert "Ads, 5000" in result.text, "the spreadsheet inside the archive was not read"
    assert "winter campaign by week 46" in result.text, "the DOCX inside the archive was not read"
    assert "Payment due in 30 days" in result.text, "the nested archive was not read"
    assert result.metadata["members_read"] == 3
    assert result.warnings == []


def test_email_attachment_contents_are_read():
    """A memo whose numbers live in an attached CSV must not lose the numbers."""
    from ai_company.core.document_extract import extract

    message = (
        "From: ceo@acme.test\r\nSubject: Q4 Board memo\r\nMIME-Version: 1.0\r\n"
        'Content-Type: multipart/mixed; boundary="B"\r\n\r\n--B\r\n'
        'Content-Type: text/plain; charset="utf-8"\r\n\r\nRevenue is on plan.\r\n'
        '--B\r\nContent-Type: text/csv; name="numbers.csv"\r\n'
        'Content-Disposition: attachment; filename="numbers.csv"\r\n\r\n'
        "month,rev\r\n01,10\r\n02,12\r\n--B--\r\n")
    result = extract(__import__("pathlib").Path("memo.eml"), message.encode(), 20_000_000)
    assert "Revenue is on plan." in result.text
    assert "02, 12" in result.text, "the attachment body was not read"
    assert result.metadata["attachments_read"] == ["numbers.csv"]
    assert any("Read 1 email attachment" in warning for warning in result.warnings)


def test_the_console_tells_a_founder_that_a_scan_was_not_saved():
    """The UI wording is a contract with tests/browser_recovery_layout.cjs.

    When a scanned PDF is refused, the founder must read both "not saved" and
    something about OCR. This guards the mapping against a server-side wording
    change silently breaking that message.
    """
    import re
    from pathlib import Path

    script = (Path(__file__).resolve().parents[1] / "ai_company" / "ui" / "app.js").read_text()
    match = re.search(r"function documentErrorMessage\(err\)\s*\{(.*?)\n\}", script, re.S)
    assert match, "documentErrorMessage is missing from the console"
    body = match.group(1)
    # The message the extractor raises for an unreadable scan, after the API
    # appends the OCR probe result.
    for sample in (
        "No readable content in 'scan.pdf': 1 of 1 PDF page(s) have no text layer "
        "(scanned or image-only). OCR is not configured, so their content was not read. OCR status: none",
        "The document needs at least 10 extractable characters.",
    ):
        assert re.search(r"no readable content", body, re.I), "the mapping no longer matches the extractor"
        assert "ذخیره نشد" in body
        assert "OCR" in body, "a refused scan must mention OCR"


# ------------------------------------------------------- speech-to-text (audio)
def _wav_bytes(seconds: float = 0.5, rate: int = 16000) -> bytes:
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x01" * int(rate * seconds))
    return buffer.getvalue()


def test_audio_is_transcribed_through_an_openai_compatible_endpoint(monkeypatch):
    """A recording becomes searchable text, not just a duration."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path

    from ai_company.core.config import Settings
    from ai_company.core.document_extract import extract
    from ai_company.core.knowledge import Transcriber

    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length)
            seen.update(path=self.path, auth=self.headers.get("Authorization", ""),
                        has_riff=b"RIFF" in body, size=len(body))
            payload = json.dumps({"text": "The board approved the winter budget."}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        settings = Settings()
        settings.transcribe_base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        settings.transcribe_api_key = "stt-key"
        transcriber = Transcriber(settings)
        assert transcriber.available and transcriber.backend == "endpoint"

        result = extract(Path("board.wav"), _wav_bytes(), 20_000_000, transcribe=transcriber)
        assert "board approved the winter budget" in result.text
        assert "[Transcript]" in result.text
        assert result.metadata["transcribed"] is True
        assert result.warnings == []
        # It is a real multipart POST to the documented OpenAI-shaped route.
        assert seen["path"] == "/v1/audio/transcriptions"
        assert seen["auth"] == "Bearer stt-key"
        assert seen["has_riff"] and seen["size"] > 100
    finally:
        server.shutdown()


def test_audio_without_a_backend_says_so_instead_of_pretending():
    from pathlib import Path

    from ai_company.core.document_extract import extract

    result = extract(Path("memo.m4a"), _wav_bytes(), 20_000_000)
    assert "memo.m4a" in result.text
    assert any("not transcribed" in warning for warning in result.warnings)
    assert "transcribed" not in result.metadata


def test_video_transcribes_only_its_audio_track(monkeypatch, tmp_path):
    """Frames need a different model; the soundtrack does not."""
    import os
    from pathlib import Path

    from ai_company.core.document_extract import extract

    # A stand-in ffmpeg that copies a prepared WAV to the requested output path.
    bindir = tmp_path / "bin"
    bindir.mkdir()
    track = tmp_path / "track.wav"
    track.write_bytes(_wav_bytes())
    script = bindir / "ffmpeg"
    script.write_text(
        '#!/bin/sh\nout=""\nprev=""\nfor a in "$@"; do\n'
        '  if [ "$prev" = "16000" ]; then out="$a"; fi\n  prev="$a"\ndone\n'
        f'[ -z "$out" ] && exit 1\ncp "{track}" "$out"\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")

    calls = []

    def transcribe(audio, name, mime):
        calls.append((name, mime, len(audio)))
        return "In the clip the founder approves the launch date."

    raw = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 800
    result = extract(Path("clip.mp4"), raw, 20_000_000, transcribe=transcribe)
    assert "founder approves the launch date" in result.text
    assert "[Spoken audio transcript]" in result.text
    assert result.metadata["audio_transcribed"] is True
    assert calls and calls[0][1] == "audio/mp4" and calls[0][2] > 100
