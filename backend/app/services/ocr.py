"""
Text extraction from uploaded PDFs and photos.

    extract_pages(file_path) -> List[PageContent]

Per page, the cheapest reliable tier is used:
  1. PDF text layer (pdfplumber) — exact, used when the page has real text.
  2. Rasterised page → document_classifier.classify_page:
       "paddle_table" → PaddleOCR PPStructure (ruled tables)
       "tesseract"    → Tesseract (PSM 3, Otsu binarisation)
  3. Vision LLM when the page has ECG/echo/radiology sections or the OCR
     output is too sparse to trust.

Each PageContent records which tier produced it (extraction_tier), which
later sets every value's confidence.
"""

from __future__ import annotations

import os
from typing import List, Optional

import pdfplumber
import pytesseract
from pdf2image import convert_from_path
from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError

from app.core import errors
from app.core.config import settings
from app.core.logging import get_logger
from app.models.extraction import PageContent
from app.services.document_classifier import classify_page, detect_sections, needs_vision_tier

logger = get_logger(__name__)

PDF_RASTER_DPI = 300
TESSERACT_CONFIG = "--psm 3 -c preserve_interword_spaces=1"

# A PDF page whose text layer is thinner than this (just a header, watermark
# or page number over a scanned image) is OCR'd as well.
MIN_NATIVE_CHARS = 80

# Phone photos are often small or downscaled by messaging apps; Tesseract
# reads best when body text is ~30px tall, i.e. roughly a 2000px-long page.
TARGET_LONG_SIDE_PX = 2000

_VISION_SECTIONS = {"ecg", "echo", "radiology"}


def extract_pages(file_path: str) -> List[PageContent]:
    """Extract per-page text from a PDF or image.

    Raises UserFacingError for files the patient can fix (locked or damaged
    PDF, too many pages, unreadable image).
    """
    if os.path.splitext(file_path)[1].lower() == ".pdf":
        return _extract_pdf(file_path)
    return [_extract_scanned_page(_open_photo(file_path), page_num=1, dpi=None)]


# ---------------------------------------------------------------------------
#  PDFs
# ---------------------------------------------------------------------------

def _extract_pdf(file_path: str) -> List[PageContent]:
    with _open_pdf(file_path) as pdf:
        if len(pdf.pages) > settings.MAX_PDF_PAGES:
            raise errors.UserFacingError(errors.too_many_pages(len(pdf.pages), settings.MAX_PDF_PAGES))
        pages = (_extract_pdf_page(file_path, pdf_page, i) for i, pdf_page in enumerate(pdf.pages, start=1))
        return [page for page in pages if page is not None]


def _open_pdf(file_path: str):
    try:
        return pdfplumber.open(file_path)
    except Exception as exc:
        message = str(exc).lower()
        if "password" in message or "encrypt" in message or type(exc).__name__.startswith("PDFPassword"):
            raise errors.UserFacingError(errors.PDF_PASSWORD_PROTECTED) from exc
        raise errors.UserFacingError(errors.PDF_DAMAGED) from exc


def _extract_pdf_page(file_path: str, pdf_page, page_num: int) -> Optional[PageContent]:
    native = pdf_page.extract_text() or ""
    native_chars = _char_count(native)
    if native_chars >= MIN_NATIVE_CHARS:
        return _text_page(native, page_num)

    # Scanned (or nearly empty) page — OCR it, but keep the text layer if
    # rasterising fails or OCR reads less than the text layer had.
    scanned = None
    try:
        images = convert_from_path(file_path, dpi=PDF_RASTER_DPI, first_page=page_num, last_page=page_num)
        if images:
            scanned = _extract_scanned_page(images[0], page_num, dpi=PDF_RASTER_DPI)
    except Exception as exc:
        logger.warning("Rasterising page %d failed (%s)", page_num, exc)

    if scanned is not None and _char_count(scanned.raw_text) > native_chars:
        return scanned
    if native.strip():
        return _text_page(native, page_num)
    return scanned


def _text_page(text: str, page_num: int) -> PageContent:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return PageContent(page_num=page_num, lines=lines, raw_text=text.strip())


def _char_count(text: str) -> int:
    return len("".join(text.split()))


# ---------------------------------------------------------------------------
#  Images (photos and rasterised PDF pages)
# ---------------------------------------------------------------------------

def _open_photo(file_path: str) -> Image.Image:
    """Open an uploaded image upright and at a size Tesseract can read."""
    try:
        img = Image.open(file_path)
    except UnidentifiedImageError as exc:
        raise errors.UserFacingError(errors.IMAGE_UNREADABLE) from exc
    try:
        # Phones store rotation in EXIF; without this, portrait photos are OCR'd sideways.
        img = ImageOps.exif_transpose(img) or img
        long_side = max(img.size)
        if long_side < TARGET_LONG_SIDE_PX:
            scale = TARGET_LONG_SIDE_PX / long_side
            img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    except Exception as exc:  # a cosmetic step must never block OCR
        logger.debug("Photo preparation skipped: %s", exc)
    return img


def _extract_scanned_page(img: Image.Image, page_num: int, dpi: Optional[int]) -> PageContent:
    """Route one page image to the right OCR tier, then maybe the vision tier."""
    try:
        tier = classify_page(img)
    except Exception:
        tier = "tesseract"
    if tier == "paddle_table":
        page = _structural_extract(img, page_num, dpi)
    else:
        page = _image_to_page_content(img, page_num, dpi)

    page.detected_sections = detect_sections(page.raw_text)
    if _VISION_SECTIONS.intersection(page.detected_sections) or needs_vision_tier(page):
        page = _vision_extract(img, page_num, page.detected_sections or ["general"], fallback=page)
    return page


def _image_to_page_content(img: Image.Image, page_num: int, dpi: Optional[int] = PDF_RASTER_DPI) -> PageContent:
    raw_text = _ocr_image(img, dpi).strip()
    lines = [ln for ln in raw_text.splitlines() if ln.strip()]
    return PageContent(page_num=page_num, lines=lines, raw_text=raw_text, extraction_tier="tesseract")


def _ocr_image(img: Image.Image, dpi: Optional[int] = PDF_RASTER_DPI) -> str:
    """Tesseract with PSM 3 (auto layout: Indian reports mix a patient block
    with multi-column tables), then rows rebuilt from word positions."""
    config = TESSERACT_CONFIG + (f" --dpi {dpi}" if dpi else "")
    data = pytesseract.image_to_data(_preprocess_image(img), config=config, output_type=pytesseract.Output.DICT)
    return _layout_rows(data)


# Two Tesseract lines whose vertical extents overlap by at least this share
# of the shorter one are printed on the same row.
_SAME_ROW_OVERLAP = 0.5


def _layout_rows(data: dict) -> str:
    """Reassemble table rows from Tesseract's word boxes.

    With wide column gaps, PSM 3 often segments a table into one block per
    column, so plain text output reads "all names, then all units, then all
    ranges" and every row loses its unit, flag and range.  Each Tesseract line
    is still correct within its block, so lines whose vertical extents overlap
    are joined left-to-right into one row.  Column gaps become two spaces.
    """
    lines: dict[tuple, list[int]] = {}
    for i, word in enumerate(data["text"]):
        if word and word.strip():
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            lines.setdefault(key, []).append(i)

    segments = []  # (top, bottom, left, text)
    for idxs in lines.values():
        idxs.sort(key=lambda i: data["left"][i])
        segments.append((
            min(data["top"][i] for i in idxs),
            max(data["top"][i] + data["height"][i] for i in idxs),
            data["left"][idxs[0]],
            " ".join(data["text"][i].strip() for i in idxs),
        ))

    rows: list[list] = []  # [top, bottom, [(left, text), ...]]
    for top, bottom, left, text in sorted(segments):
        for row in rows:
            overlap = min(bottom, row[1]) - max(top, row[0])
            if overlap >= _SAME_ROW_OVERLAP * min(bottom - top, row[1] - row[0]):
                row[2].append((left, text))
                row[0], row[1] = min(top, row[0]), max(bottom, row[1])
                break
        else:
            rows.append([top, bottom, [(left, text)]])

    rows.sort(key=lambda r: r[0])
    return "\n".join("  ".join(text for _, text in sorted(row[2])) for row in rows)


def _preprocess_image(img: Image.Image) -> Image.Image:
    """Greyscale → denoise → contrast stretch → binarise with a per-image (Otsu) threshold,
    so dim phone photos and over-exposed scans both keep their text."""
    img = img.convert("L").filter(ImageFilter.MedianFilter())
    img = ImageOps.autocontrast(img, cutoff=1)
    threshold = _otsu_threshold(img)
    return img.point(lambda x: 0 if x < threshold else 255, "1")


def _otsu_threshold(gray: Image.Image) -> int:
    """The black/white cut-off that best separates ink from paper."""
    hist = gray.histogram()[:256]
    total = sum(hist)
    if not total:
        return 160
    sum_total = sum(i * h for i, h in enumerate(hist))
    sum_bg = weight_bg = 0
    best_var, threshold = 0.0, 160
    for t in range(256):
        weight_bg += hist[t]
        if weight_bg == 0:
            continue
        weight_fg = total - weight_bg
        if weight_fg == 0:
            break
        sum_bg += t * hist[t]
        mean_bg = sum_bg / weight_bg
        mean_fg = (sum_total - sum_bg) / weight_fg
        between = weight_bg * weight_fg * (mean_bg - mean_fg) ** 2
        if between > best_var:
            best_var, threshold = between, t
    return threshold


def _structural_extract(img: Image.Image, page_num: int, dpi: Optional[int] = PDF_RASTER_DPI) -> PageContent:
    """PaddleOCR table extraction, falling back to Tesseract.  Imported lazily:
    PaddleOCR is heavy and only needed when a page reaches this tier."""
    try:
        from app.services.structural_ocr import extract_page_content
        page = extract_page_content(img, page_num)
        if page.lines:
            page.extraction_tier = "paddle_table"
            return page
        logger.warning("Structural OCR returned no lines for page %d, falling back to Tesseract", page_num)
    except Exception as exc:
        logger.warning("Structural OCR failed for page %d (%s), falling back to Tesseract", page_num, exc)
    return _image_to_page_content(img, page_num, dpi)


def _vision_extract(img: Image.Image, page_num: int, section_types: list, fallback: PageContent) -> PageContent:
    """Vision-LLM extraction; keeps the OCR result if disabled, failing or empty."""
    if not settings.VISION_ENABLED:
        return fallback
    try:
        from app.services.vision_extractor import extract_page_content as vision_extract
        page = vision_extract(img, page_num, section_types)
        if page.lines:
            page.detected_sections = fallback.detected_sections
            page.extraction_tier = "vlm"
            return page
        logger.warning("Vision OCR returned no lines for page %d, keeping OCR result", page_num)
    except Exception as exc:
        logger.warning("Vision OCR failed for page %d (%s), keeping OCR result", page_num, exc)
    return fallback
