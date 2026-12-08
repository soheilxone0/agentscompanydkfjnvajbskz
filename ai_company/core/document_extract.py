"""Format-agnostic document extraction for the company knowledge base.

The goal is that a founder can hand over *any* ordinary business file and have
its contents become searchable text. This module converts a file into text plus
accounting metadata (pages, sheets, slides, warnings) so the caller can tell the
difference between "read completely" and "partially read".

Honest boundaries, stated in the returned ``warnings`` rather than implied:

* Text is extracted, not *understood*. Indexing is not comprehension.
* Scanned pages and photographs need OCR. OCR here means either a locally
  installed ``tesseract`` binary or an explicitly configured vision model; with
  neither, the page is reported as unread rather than silently dropped.
* Audio is transcribed when a speech-to-text backend is configured (an
  OpenAI-compatible endpoint or a local whisper binary); otherwise the file is
  catalogued by metadata and the report says it was not read. For video, only
  the audio track is transcribed, extracted with ffmpeg when it is installed;
  frames are never described. Container metadata is always read.
* Legacy binary Office formats (``.doc``, ``.xls``, ``.ppt``) are recognized and
  rejected with an actionable message instead of being decoded as garbage.
* Every parser runs on bounded input and raises :class:`ExtractionError` with a
  sanitized message; parser internals never reach the user or the logs.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# Character budget for one file, mirroring the knowledge-base limit. Callers
# pass the real limit; these are only defaults for direct unit use.
DEFAULT_MAX_CHARS = 20_000_000
# Archives are expanded member-by-member; cap both the count and the total.
MAX_ARCHIVE_MEMBERS = 500
MAX_ARCHIVE_CHARS = 8_000_000
MAX_ATTACHMENT_BYTES = 40_000_000
MAX_SPREADSHEET_CELLS = 400_000
MAX_SLIDES = 500
MAX_SHEET_ROWS = 50_000


class ExtractionError(ValueError):
    """A user-safe extraction failure. The message is shown to the founder."""


@dataclass
class Extracted:
    """Result of reading one file.

    ``pages`` is populated only for formats that have a real page concept
    (PDF, and OCR'd images as a single page). Office documents keep their
    per-sheet/per-slide text inline in ``text`` with clear separators.
    """

    text: str
    kind: str
    pages: Optional[List[str]] = None
    pages_without_text: List[int] = field(default_factory=list)
    ocr_pages: List[int] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    # True when the configured character limit cut the content short. The API
    # turns this into a 413 rather than indexing a partial document silently.
    truncated: bool = False

    def page_count(self) -> Optional[int]:
        return len(self.pages) if self.pages is not None else None


# --------------------------------------------------------------------------- types
TEXT_EXT = {
    ".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".html", ".htm", ".svg",
    ".srt", ".vtt", ".sql", ".py", ".js", ".ts", ".css", ".sh", ".bat", ".ps1",
    ".ipynb", ".eml", ".tex", ".asciidoc", ".adoc",
}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".ogg", ".oga", ".flac", ".opus", ".aac", ".wma", ".aiff", ".amr"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp"}
ARCHIVE_EXT = {".zip"}
LEGACY_OFFICE = {".doc": "an old Word 97-2003 file", ".xls": "an old Excel 97-2003 file",
                 ".ppt": "an old PowerPoint 97-2003 file"}
OFFICE_EXT = {".pdf", ".docx", ".xlsx", ".xlsm", ".pptx"}

SUPPORTED_EXT = TEXT_EXT | IMAGE_EXT | AUDIO_EXT | VIDEO_EXT | ARCHIVE_EXT | OFFICE_EXT
# Formats a container (ZIP or EML) can hold and that must be parsed, not
# skipped as opaque bytes. Images are included so an attached scan is OCR'd.
DOCUMENT_EXT = OFFICE_EXT | ARCHIVE_EXT | IMAGE_EXT | {'.eml', '.ipynb'}

# Human-readable list used in error messages. It names every family that is
# actually parsed; keep it in step with the sets above, since it is the text a
# founder reads when an upload fails.
SUPPORTED_LABEL = ("PDF, Word (.docx), Excel (.xlsx/.xlsm), PowerPoint (.pptx), text/Markdown/RST/"
                   "AsciiDoc/LaTeX, CSV/TSV/JSON/JSONL/YAML/TOML/INI/SQL/SRT/VTT, XML/HTML/SVG, "
                   "source code and shell scripts, email (.eml), Jupyter notebooks, images "
                   "(PNG/JPEG/WebP/GIF/BMP/TIFF), audio (MP3/WAV/M4A/OGG/FLAC/OPUS/AAC/AIFF/AMR/3GP), "
                   "video (MP4/MKV/MOV/AVI/WebM/FLV/WMV/MPEG/M4V), and ZIP archives")

# Callback signature: (image_bytes, filename) -> extracted text. Injected by the
# knowledge base so this module stays free of network/model dependencies.
OcrFunc = Callable[[bytes, str], str]
# Callback signature: (audio_bytes, filename, mime_type) -> text. Injected by
# the knowledge base so this module needs no network or model knowledge.
TranscribeFunc = Callable[[bytes, str, str], str]


def detect_kind(path: Path) -> str:
    """Classify by extension, then by magic bytes when the name is unknown."""
    suffix = path.suffix.lower()
    if suffix in OFFICE_EXT:
        return suffix.lstrip(".")
    if suffix in LEGACY_OFFICE:
        return "legacy_office"
    if suffix in TEXT_EXT:
        return "text"
    if suffix in IMAGE_EXT:
        return "image"
    if suffix in AUDIO_EXT:
        return "audio"
    if suffix in VIDEO_EXT:
        return "video"
    if suffix in ARCHIVE_EXT:
        return "archive"
    return "unknown"


def sniff_magic(raw: bytes) -> str:
    """Identify a file from its first bytes when the extension is missing/lying."""
    head = raw[:16]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image"
    if head.startswith(b"\xff\xd8\xff"):
        return "image"
    if head.startswith(b"GIF8"):
        return "image"
    if head.startswith(b"BM"):
        return "image"
    if head.startswith(b"RIFF") and raw[8:12] in (b"WEBP", b"WAVE", b"AVI "):
        return "image" if raw[8:12] == b"WEBP" else ("audio" if raw[8:12] == b"WAVE" else "video")
    if head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        return "image"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "legacy_office"
    if head.startswith(b"ID3") or head.startswith(b"OggS") or head.startswith(b"fLaC"):
        return "audio"
    if raw[4:8] == b"ftyp":
        return "video"
    return "unknown"


def _decode_text(raw: bytes) -> str:
    """Decode UTF-8 with BOM handling, falling back to common legacy encodings.

    UTF-16 is attempted **only** when a byte-order mark is present: without one
    it happily decodes arbitrary binary data, which would turn an unsupported
    file into pages of plausible-looking garbage.
    """
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace").replace("\x00", "")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16").replace("\x00", "")
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8").replace("\x00", "")
    except UnicodeDecodeError:
        pass
    for encoding in ("cp1256", "windows-1252"):
        try:
            return raw.decode(encoding).replace("\x00", "")
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace").replace("\x00", "")


def _looks_binary(text: str) -> bool:
    """Detect non-text payloads that survived decoding.

    Two independent signals, because legacy single-byte codecs (cp1256,
    windows-1252) decode *any* byte sequence into printable characters:

    * a high share of the Unicode replacement character, and
    * a high share of C0 control characters, which real documents do not carry.
    A short sample is enough; binary headers repeat their structure.
    """
    if not text:
        return False
    sample = text[:4000]
    if sample.count("\ufffd") > max(8, len(sample) * 0.1):
        return True
    controls = sum(1 for ch in sample if ord(ch) < 32 and ch not in "\n\r\t\f\v")
    return controls > max(4, len(sample) * 0.02)


def _limit(text: str, max_chars: int, warnings: List[str], label: str) -> str:
    if len(text) <= max_chars:
        return text
    warnings.append(f"{label} exceeded the {max_chars:,}-character limit; the remainder was not indexed.")
    return text[:max_chars]


def _cut(text: str, max_chars: int) -> tuple[str, bool]:
    return (text, False) if len(text) <= max_chars else (text[:max_chars], True)


# ------------------------------------------------------------------------ PDF
def _extract_pdf(raw: bytes, path: Path, max_chars: int, ocr: Optional[OcrFunc],
                 warnings: List[str]) -> Extracted:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency is pinned
        raise ExtractionError("PDF support is not installed on this server") from exc
    try:
        reader = PdfReader(io.BytesIO(raw))
        if getattr(reader, "is_encrypted", False):
            # An empty user password is common for "protected" exports.
            try:
                reader.decrypt("")
            except Exception:
                raise ExtractionError("This PDF is encrypted; decrypt it before uploading") from None
        pages: List[str] = []
        total = 0
        truncated = False
        for page in reader.pages[:5000]:
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""
            total += len(text) + 1
            if total > max_chars:
                warnings.append(f"PDF exceeded the {max_chars:,}-character limit; later pages were not indexed.")
                truncated = True
                break
            pages.append(text)
    except ExtractionError:
        raise
    except Exception:
        # Generic on purpose: parser exceptions can echo file contents or paths.
        raise ExtractionError("Could not parse PDF") from None

    blank = [i for i, page in enumerate(pages, 1) if not page.strip()]
    ocr_pages: List[int] = []
    if blank:
        if ocr is None:
            warnings.append(
                f"{len(blank)} of {len(pages)} PDF page(s) have no text layer (scanned or image-only). "
                "OCR is not configured, so their content was not read."
            )
        else:
            recovered, failed = _ocr_pdf_pages(raw, pages, blank, ocr, warnings)
            ocr_pages = recovered
            if failed:
                warnings.append(
                    f"{len(failed)} page(s) could not be OCR'd (page numbers: {', '.join(map(str, failed[:20]))})."
                )
            blank = failed
    return Extracted(text="\n".join(pages), kind="pdf", pages=pages, pages_without_text=blank,
                     ocr_pages=ocr_pages, warnings=warnings, truncated=truncated,
                     metadata={"pdf_pages": len(pages), "ocr_pages": len(ocr_pages)})


def _ocr_pdf_pages(raw: bytes, pages: List[str], blank: List[int], ocr: OcrFunc,
                   warnings: List[str]) -> tuple[List[int], List[int]]:
    """Render blank pages to images and OCR them. Returns (recovered, failed)."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        warnings.append("PDF page rendering is unavailable (pypdfium2 not installed); OCR was skipped.")
        return [], blank
    recovered: List[int] = []
    failed: List[int] = []
    try:
        document = pdfium.PdfDocument(io.BytesIO(raw))
    except Exception:
        warnings.append("Could not render the PDF for OCR; scanned pages were not read.")
        return [], blank
    try:
        for page_no in blank:
            if page_no < 1 or page_no > len(document):
                failed.append(page_no)
                continue
            try:
                bitmap = document[page_no - 1].render(scale=2)
                image = bitmap.to_pil()
                buffer = io.BytesIO()
                image.convert("RGB").save(buffer, format="PNG", optimize=True)
                text = ocr(buffer.getvalue(), f"page-{page_no}.png")
            except Exception:
                logger.warning("OCR failed for PDF page %s", page_no)
                failed.append(page_no)
                continue
            if text and text.strip():
                pages[page_no - 1] = text
                recovered.append(page_no)
            else:
                failed.append(page_no)
    finally:
        try:
            document.close()
        except Exception:
            pass
    return recovered, failed


# ----------------------------------------------------------------------- DOCX
def _extract_docx(raw: bytes) -> Extracted:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("DOCX support is not installed on this server") from exc
    try:
        # DOCX is a ZIP: reject extreme expansion before the parser loads it.
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > 2000 or sum(entry.file_size for entry in entries) > 50 * 1024 * 1024:
                raise ExtractionError("This DOCX expands beyond the safe limit")
        document = docx.Document(io.BytesIO(raw))
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        blocks: List[str] = []
        for child in document.element.body.iterchildren():
            if child.tag == qn("w:p"):
                blocks.append(Paragraph(child, document).text)
            elif child.tag == qn("w:tbl"):
                table = Table(child, document)
                blocks.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
        # Headers and footers often carry the company name, dates and references.
        for section in document.sections:
            for part in (section.header, section.footer):
                try:
                    text = "\n".join(p.text for p in part.paragraphs if p.text.strip())
                except Exception:
                    continue
                if text.strip():
                    blocks.append(text)
        text = "\n".join(blocks)
        images = _count_zip_media(raw)
    except ExtractionError:
        raise
    except Exception:
        raise ExtractionError("Could not parse DOCX") from None
    warnings: List[str] = []
    if images:
        warnings.append(f"The DOCX contains {images} embedded image(s); their content is not extracted.")
    return Extracted(text=text, kind="docx", warnings=warnings, metadata={"embedded_images": images})


def _count_zip_media(raw: bytes) -> int:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            return sum(1 for name in archive.namelist()
                       if name.startswith(("word/media/", "ppt/media/", "xl/media/")))
    except Exception:
        return 0


# ---------------------------------------------------------------------- XLSX
def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value).replace("\n", " ").strip()
    return text


def _extract_xlsx(raw: bytes) -> Extracted:
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("Excel support is not installed on this server") from exc
    # Two passes on purpose. data_only=True yields the cached results Excel
    # saved, which is what a reader wants — but a file written by a script or a
    # service has no cache at all, and every formula would come back as None.
    # The second pass recovers the formula text so those cells are never
    # silently blank.
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
        formulas = None
        try:
            formula_book = openpyxl.load_workbook(io.BytesIO(raw), data_only=False, read_only=True)
            formulas = {sheet.title: sheet for sheet in formula_book.worksheets}
        except Exception:
            formula_book = None
    except Exception:
        raise ExtractionError("Could not parse this spreadsheet; the file may be corrupt or password-protected") from None
    warnings: List[str] = []
    sections: List[str] = []
    sheets: List[str] = []
    cells = 0
    formula_cells = 0
    try:
        for sheet in workbook.worksheets:
            sheets.append(sheet.title)
            rows: List[str] = [f"### Sheet: {sheet.title}"]
            kept = 0
            mirror = (formulas or {}).get(sheet.title)
            mirror_rows = mirror.iter_rows(values_only=True) if mirror is not None else None
            for row in sheet.iter_rows(values_only=True):
                if kept >= MAX_SHEET_ROWS:
                    warnings.append(f"Sheet '{sheet.title}' exceeded {MAX_SHEET_ROWS:,} rows; the rest was not indexed.")
                    break
                cells += len(row)
                if cells > MAX_SPREADSHEET_CELLS:
                    warnings.append("The workbook exceeded the total cell limit; later sheets were not indexed.")
                    break
                raw_row = next(mirror_rows, None) if mirror_rows is not None else None
                values = [_cell_text(value) for value in row]
                if raw_row is not None and any(not v for v in values):
                    # Only look at the formula pass where the result is missing.
                    for index, value in enumerate(values):
                        if value or index >= len(raw_row):
                            continue
                        candidate = raw_row[index]
                        if isinstance(candidate, str) and candidate.startswith("="):
                            values[index] = f"{candidate} (not calculated yet)"
                            formula_cells += 1
                if not any(values):
                    continue
                rows.append(", ".join(values).rstrip(", "))
                kept += 1
            if kept:
                sections.append("\n".join(rows))
            if cells > MAX_SPREADSHEET_CELLS:
                break
    except Exception:
        warnings.append("Part of the workbook could not be read.")
    finally:
        for book in (workbook, formula_book if formulas is not None else None):
            try:
                book.close()
            except Exception:
                pass
    if formula_cells:
        warnings.append(
            f"{formula_cells} formula cell(s) had no saved result, so their formula text is shown instead. "
            "Open and save the file in Excel/LibreOffice to let it calculate them.")
    if not sections:
        warnings.append("The workbook contained no readable cell values.")
    return Extracted(text="\n\n".join(sections), kind="xlsx", warnings=warnings,
                     metadata={"sheets": sheets, "cells_read": cells, "formula_cells_without_result": formula_cells,
                               "note": "Formula results are used when the file stores them; otherwise the formula text is kept."})


# ---------------------------------------------------------------------- PPTX
def _extract_pptx(raw: bytes, ocr: Optional[OcrFunc]) -> Extracted:
    try:
        from pptx import Presentation
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError("PowerPoint support is not installed on this server") from exc
    try:
        presentation = Presentation(io.BytesIO(raw))
    except Exception:
        raise ExtractionError("Could not parse this presentation; the file may be corrupt") from None
    warnings: List[str] = []
    slides: List[str] = []
    images = 0
    for index, slide in enumerate(presentation.slides, 1):
        if index > MAX_SLIDES:
            warnings.append(f"The deck exceeded {MAX_SLIDES} slides; the rest was not indexed.")
            break
        parts: List[str] = [f"### Slide {index}"]
        for shape in slide.shapes:
            try:
                if shape.shape_type == 13 or getattr(shape, "image", None) is not None:  # PICTURE
                    images += 1
                    if ocr is not None:
                        text = _ocr_picture(shape, ocr, warnings, index)
                        if text:
                            parts.append(f"[Image text] {text}")
                    continue
                if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                    parts.append(shape.text_frame.text.strip())
                if getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        parts.append(" | ".join(cell.text for cell in row.cells))
            except Exception:
                continue
        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
                parts.append("[Speaker notes] " + slide.notes_slide.notes_text_frame.text.strip())
        except Exception:
            pass
        slides.append("\n".join(parts))
    if images:
        warnings.append(f"The deck contains {images} image(s); text inside them is read only when OCR is configured.")
    return Extracted(text="\n\n".join(slides), kind="pptx", warnings=warnings,
                     metadata={"slides": len(slides), "images": images})


def _ocr_picture(shape: Any, ocr: OcrFunc, warnings: List[str], slide_no: int) -> str:
    try:
        blob = shape.image.blob
        if len(blob) > 12_000_000:
            return ""
        return ocr(blob, f"slide-{slide_no}-image.png") or ""
    except Exception:
        return ""


# --------------------------------------------------------------------- media
def _extract_image(raw: bytes, path: Path, ocr: Optional[OcrFunc], warnings: List[str]) -> Extracted:
    info: Dict[str, Any] = {}
    try:
        from PIL import Image
        with Image.open(io.BytesIO(raw)) as image:
            info = {"width": image.width, "height": image.height, "mode": image.mode,
                    "format": image.format}
    except ImportError:
        pass
    except Exception:
        raise ExtractionError("Could not read this image; it may be corrupt") from None
    if ocr is None:
        warnings.append("Image content was not read: OCR needs a local tesseract binary or a configured "
                        "vision model. Only file metadata is indexed.")
        return Extracted(text="", kind="image", warnings=warnings, metadata=info)
    try:
        text = ocr(raw, path.name)
    except ExtractionError:
        raise
    except Exception:
        text = ""
    if not text.strip():
        warnings.append("OCR found no readable text in this image (it may be a photograph or diagram).")
        return Extracted(text="", kind="image", warnings=warnings, metadata=info)
    return Extracted(text=text, kind="image", pages=[text], ocr_pages=[1], warnings=warnings,
                     metadata={**info, "ocr": True})


def _extract_audio(raw: bytes, path: Path, warnings: List[str],
                   transcribe: Optional[TranscribeFunc] = None) -> Extracted:
    info: Dict[str, Any] = {}
    try:
        import mutagen
        parsed = mutagen.File(io.BytesIO(raw))
        if parsed is not None:
            if getattr(parsed, "info", None) is not None:
                info["duration_seconds"] = round(float(getattr(parsed.info, "length", 0.0)), 2)
                for key in ("bitrate", "sample_rate", "channels"):
                    value = getattr(parsed.info, key, None)
                    if value:
                        info[key] = int(value)
            tags = getattr(parsed, "tags", None)
            if tags:
                info["tags"] = {str(k)[:40]: str(v)[:200] for k, v in list(tags.items())[:30]}
    except ImportError:
        pass
    except Exception:
        pass
    if info:
        summary = ", ".join(f"{key}={value}" for key, value in info.items() if key != "tags")
        header = f"Audio file: {path.name} ({summary})"
    else:
        header = f"Audio file: {path.name}"
    transcript = ""
    if transcribe is not None:
        try:
            transcript = (transcribe(raw, path.name, _audio_mime(path.suffix.lower())) or "").strip()
        except Exception:
            logger.warning("Transcription failed for %s", path.name)
            transcript = ""
        if transcript:
            info["transcribed"] = True
            return Extracted(text=f"{header}\n\n[Transcript]\n{transcript}", kind="audio",
                             warnings=warnings, metadata=info)
        warnings.append("The audio was sent for transcription but no speech was recognised "
                        "(silence, music, or an unsupported language).")
    else:
        warnings.append("Audio was catalogued but not transcribed; configure a speech-to-text model "
                        "(COMPANY_TRANSCRIBE_BASE_URL or a local whisper binary) to read what is said.")
    return Extracted(text=header, kind="audio", warnings=warnings, metadata=info)


def _audio_mime(suffix: str) -> str:
    return {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4",
            ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
            ".flac": "audio/flac", ".aac": "audio/aac", ".aiff": "audio/aiff",
            ".amr": "audio/amr", ".3gp": "audio/3gpp"}.get(suffix, "application/octet-stream")


def _extract_video(raw: bytes, path: Path, warnings: List[str],
                   transcribe: Optional[TranscribeFunc] = None) -> Extracted:
    info: Dict[str, Any] = {}
    try:
        import mutagen
        parsed = mutagen.File(io.BytesIO(raw))
        if parsed is not None and getattr(parsed, "info", None) is not None:
            info["duration_seconds"] = round(float(getattr(parsed.info, "length", 0.0)), 2)
    except ImportError:
        pass
    except Exception:
        pass
    header = f"Video file: {path.name}"
    if info:
        header += " (" + ", ".join(f"{k}={v}" for k, v in info.items()) + ")"
    if transcribe is not None:
        extracted = _video_audio_track(raw, path, warnings)
        if extracted is not None:
            track, suffix = extracted
            try:
                transcript = (transcribe(track, path.stem + suffix, _audio_mime(suffix)) or "").strip()
            except Exception:
                logger.warning("Video transcription failed for %s", path.name)
                transcript = ""
            if transcript:
                info["audio_transcribed"] = True
                return Extracted(text=f"{header}\n\n[Spoken audio transcript]\n{transcript}", kind="video",
                                 warnings=warnings, metadata=info)
            warnings.append("The video's audio track was sent for transcription but no speech was recognised.")
    else:
        warnings.append("Video was catalogued but not analysed: its audio track was not transcribed and "
                        "its frames were not described. Configure speech-to-text for the soundtrack, or "
                        "extract frames separately.")
    return Extracted(text=header, kind="video", warnings=warnings, metadata=info)


def _video_audio_track(raw: bytes, path: Path, warnings: List[str]) -> Optional[tuple[bytes, str]]:
    """Pull the audio track out with ffmpeg, if it is installed.

    Only the soundtrack is passed to the transcription model: sending whole
    videos would exceed any sane request size, and frames need a different
    model. ffmpeg is never installed or downloaded automatically.
    """
    import shutil
    import subprocess
    import tempfile
    binary = shutil.which("ffmpeg")
    if not binary:
        warnings.append("ffmpeg was not found, so the video's audio track could not be extracted "
                        "for transcription.")
        return None
    with tempfile.TemporaryDirectory(prefix="ravinqa-video-") as folder:
        source = Path(folder) / ("input" + (path.suffix or ".mp4"))
        target = Path(folder) / "audio.m4a"
        source.write_bytes(raw)
        try:
            completed = subprocess.run(
                [binary, "-nostdin", "-y", "-loglevel", "error", "-i", str(source),
                 "-vn", "-ac", "1", "-ar", "16000", str(target)],
                capture_output=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired):
            warnings.append("The video's audio track could not be extracted.")
            return None
        if completed.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
            warnings.append("This video appears to have no audio track.")
            return None
        return target.read_bytes(), ".m4a"


# ------------------------------------------------------------------- archives
def _extract_zip(raw: bytes, max_chars: int, ocr: Optional[OcrFunc],
                 warnings: List[str],
                 transcribe: Optional[TranscribeFunc] = None) -> Extracted:
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except Exception:
        raise ExtractionError("Could not read this ZIP archive") from None
    parts: List[str] = []
    used = 0
    members = [entry for entry in archive.infolist() if not entry.is_dir()]
    if len(members) > MAX_ARCHIVE_MEMBERS:
        warnings.append(f"The archive has {len(members)} files; only the first {MAX_ARCHIVE_MEMBERS} were read.")
        members = members[:MAX_ARCHIVE_MEMBERS]
    unreadable: List[str] = []
    for entry in members:
        if used >= MAX_ARCHIVE_CHARS or len(parts) >= MAX_ARCHIVE_MEMBERS:
            break
        name = Path(entry.filename.replace("\\", "/")).name
        suffix = Path(name).suffix.lower()
        if entry.file_size > MAX_ATTACHMENT_BYTES:
            unreadable.append(entry.filename)
            continue
        try:
            with archive.open(entry) as handle:
                payload = handle.read(MAX_ATTACHMENT_BYTES)
        except Exception:
            unreadable.append(entry.filename)
            continue
        if suffix in TEXT_EXT and not _looks_binary(_decode_text(payload[:2_000_000])):
            text = _decode_text(payload)
        elif suffix in DOCUMENT_EXT:
            # A ZIP often holds the real deliverable: a .docx, a .pptx or a
            # nested archive. Those are parsed with the same extractor rather
            # than skipped as "binary".
            try:
                inner = extract(Path(name), payload, max(1, MAX_ARCHIVE_CHARS - used),
                                ocr=ocr, transcribe=transcribe)
            except ExtractionError as exc:
                unreadable.append(f"{entry.filename} ({str(exc)[:80]})")
                continue
            text = inner.text or ""
            warnings.extend(f"{entry.filename}: {warning}" for warning in inner.warnings[:3])
        else:
            continue
        text = (text or "").strip()
        if not text:
            continue
        block = f"### {entry.filename}\n{text}"
        used += len(block)
        parts.append(block)
    if unreadable:
        warnings.append("Some archive members could not be read: " + "; ".join(unreadable[:10]))
    if not parts:
        warnings.append("The archive contained no readable documents; members were listed only.")
    return Extracted(text="\n\n".join(parts), kind="zip", warnings=warnings,
                     metadata={"members": [entry.filename for entry in members[:200]],
                               "members_read": len(parts)})


# ---------------------------------------------------------------------- email
def _extract_eml(raw: bytes, ocr: Optional[OcrFunc] = None, max_chars: int = 20_000_000) -> Extracted:
    import email
    from email import policy as email_policy
    try:
        message = email.message_from_bytes(raw, policy=email_policy.default)
    except Exception:
        raise ExtractionError("Could not parse this email file") from None
    headers = {key: str(message.get(key, ""))[:500]
               for key in ("From", "To", "Cc", "Date", "Subject") if message.get(key)}
    body = ""
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition", "")):
                try:
                    body = part.get_content()
                except Exception:
                    continue
                if body.strip():
                    break
    else:
        try:
            body = message.get_content()
        except Exception:
            body = ""
    attachments = [part.get_filename() for part in message.walk() if part.get_filename()]
    header_block = "\n".join(f"{key}: {value}" for key, value in headers.items())
    warnings: List[str] = []
    # Attachments are read too: a board memo whose numbers live in the attached
    # spreadsheet is the normal case, and naming the file without reading it
    # would leave the most important content out of the index.
    sections: List[str] = [body.strip()] if body.strip() else []
    read, skipped = [], []
    budget = max_chars
    for part in message.walk():
        filename = part.get_filename()
        if not filename:
            continue
        try:
            payload = part.get_payload(decode=True) or b""
        except Exception:
            skipped.append(str(filename))
            continue
        if not payload or len(payload) > MAX_ATTACHMENT_BYTES or budget <= 0:
            skipped.append(str(filename))
            continue
        try:
            inner = extract(Path(str(filename)), payload, budget, ocr=ocr)
        except ExtractionError as exc:
            skipped.append(f"{filename} ({str(exc)[:120]})")
            continue
        text = (inner.text or "").strip()
        if inner.pages:
            text = "\n".join(page for page in inner.pages if page.strip())
        if not text:
            skipped.append(str(filename))
            continue
        sections.append(f"### Attachment: {filename}\n{text}")
        budget -= len(text)
        read.append(str(filename))
    if read:
        warnings.append(f"Read {len(read)} email attachment(s): " + ", ".join(read[:10]))
    if skipped:
        warnings.append("Some attachments could not be read: " + "; ".join(skipped[:10]))
    text = f"{header_block}\n\n" + "\n\n".join(sections) if header_block else "\n\n".join(sections)
    return Extracted(text=text, kind="eml", warnings=warnings,
                     metadata={"headers": headers, "attachments": attachments[:50],
                               "attachments_read": read[:50]})


# ------------------------------------------------------------------ notebook
def _extract_notebook(raw: bytes) -> Extracted:
    try:
        notebook = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        raise ExtractionError("Could not parse this Jupyter notebook") from None
    cells = notebook.get("cells") if isinstance(notebook, dict) else None
    if not isinstance(cells, list):
        raise ExtractionError("Could not parse this Jupyter notebook")
    parts: List[str] = []
    for index, cell in enumerate(cells[:2000], 1):
        if not isinstance(cell, dict):
            continue
        source = cell.get("source")
        text = "".join(source) if isinstance(source, list) else str(source or "")
        if not text.strip():
            continue
        parts.append(f"### [{cell.get('cell_type', 'cell')} {index}]\n{text}")
    return Extracted(text="\n\n".join(parts), kind="ipynb", metadata={"cells": len(cells)})


# ------------------------------------------------------------------- dispatch
def extract(path: Path, raw: bytes, max_chars: int = DEFAULT_MAX_CHARS, *,
            ocr: Optional[OcrFunc] = None,
            transcribe: Optional[TranscribeFunc] = None) -> Extracted:
    """Extract text from one file.

    ``ocr`` is an optional callable ``(image_bytes, filename) -> text``. When it
    is ``None``, images and scanned pages are reported as unread instead of
    being silently dropped.

    ``transcribe`` is an optional callable
    ``(audio_bytes, filename, mime_type) -> text`` used for audio files and for
    a video's audio track. When it is ``None`` those files are catalogued by
    metadata only, and the warning says so.
    """
    path = Path(path)
    kind = detect_kind(path)
    suffix = path.suffix.lower()
    warnings: List[str] = []

    if kind == "legacy_office":
        raise ExtractionError(
            f"This looks like {LEGACY_OFFICE[suffix]}. Re-save it as "
            f"{ {'.doc': '.docx', '.xls': '.xlsx', '.ppt': '.pptx'}[suffix] } and upload again; "
            "the old binary format cannot be read reliably."
        )
    if kind == "unknown":
        # Fall back to magic bytes so a mislabelled file still works.
        sniffed = sniff_magic(raw)
        if sniffed == "pdf":
            return _extract_pdf(raw, path, max_chars, ocr, warnings)
        if sniffed == "image":
            return _extract_image(raw, path, ocr, warnings)
        if sniffed == "audio":
            return _extract_audio(raw, path, warnings, transcribe)
        if sniffed == "video":
            return _extract_video(raw, path, warnings, transcribe)
        if sniffed == "zip":
            return _extract_zip(raw, max_chars, ocr, warnings, transcribe)
        if sniffed == "legacy_office":
            raise ExtractionError("This is an old binary Office file; re-save it as .docx, .xlsx or .pptx.")
        if _looks_binary(_decode_text(raw[:4000])):
            raise ExtractionError(f"Unsupported file type '{suffix or 'no extension'}'. Supported: {SUPPORTED_LABEL}")

    if kind == "pdf" or suffix == ".pdf":
        return _extract_pdf(raw, path, max_chars, ocr, warnings)
    if suffix == ".docx":
        return _extract_docx(raw)
    if suffix in {".xlsx", ".xlsm"}:
        return _extract_xlsx(raw)
    if suffix == ".pptx":
        return _extract_pptx(raw, ocr)
    if suffix == ".ipynb":
        return _extract_notebook(raw)
    if suffix == ".eml":
        return _extract_eml(raw, ocr=ocr, max_chars=max_chars)
    if kind == "image":
        return _extract_image(raw, path, ocr, warnings)
    if kind == "audio":
        return _extract_audio(raw, path, warnings, transcribe)
    if kind == "video":
        return _extract_video(raw, path, warnings, transcribe)
    if kind == "archive":
        return _extract_zip(raw, max_chars, ocr, warnings, transcribe)

    # Everything else that reaches here is treated as text.
    text = _decode_text(raw)
    if _looks_binary(text):
        raise ExtractionError(f"Unsupported binary file '{path.name}'. Supported: {SUPPORTED_LABEL}")
    if suffix in {".csv", ".tsv"}:
        text = _tidy_csv(text, "\t" if suffix == ".tsv" else ",")
    bounded, truncated = _cut(text, max_chars)
    if truncated:
        warnings.append(f"The file exceeded the {max_chars:,}-character limit; the remainder was not indexed.")
    return Extracted(text=bounded, kind=suffix.lstrip(".") or "text", warnings=warnings, truncated=truncated)


def _tidy_csv(text: str, delimiter: str) -> str:
    """Normalise CSV/TSV into readable rows and bound the row count."""
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except Exception:
        return text
    if not rows:
        return text
    lines = [", ".join(cell.strip() for cell in row).rstrip(", ") for row in rows[:MAX_SHEET_ROWS] if any(row)]
    if len(rows) > MAX_SHEET_ROWS:
        lines.append(f"[Truncated: {len(rows):,} rows total]")
    return "\n".join(lines)


def summarise_warnings(extracted: Extracted) -> str:
    """Join warnings into one bounded, founder-facing sentence block."""
    if not extracted.warnings:
        return ""
    unique = list(dict.fromkeys(extracted.warnings))
    return " ".join(unique)[:1500]


def has_readable_text(extracted: Extracted) -> bool:
    return bool(extracted.text and extracted.text.strip()) or bool(
        extracted.pages and any(page.strip() for page in extracted.pages)
    )


def ocr_available(settings: Any = None) -> bool:
    """Whether any OCR backend can run, without contacting a model server.

    Reads the same settings the ingest path uses. Kept here so the API can
    describe OCR truthfully in ``/api/config`` instead of assuming it works.
    """
    if settings is None:
        return False
    provider = str(getattr(settings, "ocr_provider", "auto") or "auto").lower()
    if provider == "off":
        return False
    configured = str(getattr(settings, "tesseract_path", "") or "")
    if configured and Path(configured).is_file():
        return True
    if shutil.which("tesseract"):
        return True
    return bool(getattr(settings, "ocr_model", "") and getattr(settings, "ocr_base_url", ""))


def readable_extensions() -> List[str]:
    """Extensions this build can actually turn into text.

    Legacy Office files are excluded on purpose: they are recognised so the
    founder gets a precise "re-save as .docx" message, not because they are
    readable here. This list feeds the console's file picker so it can never
    claim more than the extractor does.
    """
    return sorted(SUPPORTED_EXT)


def usable_extensions() -> List[str]:
    """Extensions accepted for upload, including the ones we reject by name."""
    return sorted(SUPPORTED_EXT | set(LEGACY_OFFICE))


__all__ = [
    "Extracted", "ExtractionError", "OcrFunc", "SUPPORTED_EXT", "SUPPORTED_LABEL",
    "detect_kind", "extract", "has_readable_text", "sniff_magic", "summarise_warnings",
    "usable_extensions", "readable_extensions", "TranscribeFunc", "TEXT_EXT", "IMAGE_EXT", "AUDIO_EXT", "VIDEO_EXT",
]
