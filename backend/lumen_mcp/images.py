"""
Report pages as images, for the host model to read.

Handwriting, stamps, photos of screens and faint scans are where OCR is weakest
and where the host's own vision model is strongest.  Showing it the page keeps
the report on the machine and with the model the user is already talking to
(no extra cloud call from Lumen).  The host transcribes what it reads and sends
the text back through ``analyze_report_text`` so Lumen's validation still runs.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import List, Optional, Sequence

from pdf2image import convert_from_path, pdfinfo_from_path
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core import errors

MAX_SIDE_PX = 1568          # larger images are downscaled by vision models anyway
JPEG_QUALITY = 82
PDF_DPI = 150
MAX_PAGES_PER_CALL = 4      # each page costs ~1.5k tokens of context


def page_count(path: Path) -> int:
    if path.suffix.lower() != ".pdf":
        return 1
    try:
        return int(pdfinfo_from_path(str(path))["Pages"])
    except Exception as exc:
        raise errors.UserFacingError(errors.PDF_DAMAGED) from exc


def choose_pages(total: int, requested: Optional[Sequence[int]]) -> List[int]:
    """1-based page numbers to show: those asked for, else the first few."""
    if requested:
        bad = [p for p in requested if not 1 <= p <= total]
        if bad:
            raise errors.UserFacingError(f"This file has {total} page(s); there is no page {bad[0]}.")
        pages = sorted(set(requested))
    else:
        pages = list(range(1, total + 1))
    return pages[:MAX_PAGES_PER_CALL]


def render_page(path: Path, page: int) -> bytes:
    """One page as upright, downscaled JPEG bytes."""
    if path.suffix.lower() == ".pdf":
        try:
            img = convert_from_path(str(path), dpi=PDF_DPI, first_page=page, last_page=page)[0]
        except Exception as exc:
            raise errors.UserFacingError(errors.PDF_DAMAGED) from exc
    else:
        try:
            img = Image.open(path)
        except UnidentifiedImageError as exc:
            raise errors.UserFacingError(errors.IMAGE_UNREADABLE) from exc
        img = ImageOps.exif_transpose(img) or img      # phones store rotation in EXIF
    img = img.convert("RGB")
    img.thumbnail((MAX_SIDE_PX, MAX_SIDE_PX), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue()


def to_base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


INSTRUCTIONS = (
    "{name}: showing page(s) {shown} of {total}.{more} Transcribe every lab result and medicine you can read, one per "
    "line exactly as written (name, value, unit, printed range), then call analyze_report_text with from_image=true. "
    "If a digit or word is unclear, leave that line out and say so; a wrong number is worse than a missing one. "
    "Handwriting is easily misread, so tell the user to confirm anything handwritten."
)
