from unittest.mock import Mock, patch

import pytest

from app.services.ocr import extract_pages


def _words(*words):
    """Fake pytesseract.image_to_data output: (text, block, line, left, top)."""
    keys = ("text", "block_num", "par_num", "line_num", "left", "top", "width", "height")
    data = {k: [] for k in keys}
    for text, block, line, left, top in words:
        for k, v in zip(keys, (text, block, 1, line, left, top, 10 * len(text), 20)):
            data[k].append(v)
    return data


@patch("app.services.ocr.pytesseract.image_to_data", return_value=_words(
    ("Sample", 1, 1, 0, 0), ("extracted", 1, 1, 80, 0), ("text", 1, 1, 190, 0),
))
@patch("app.services.ocr.Image.open")
def test_image_goes_through_tesseract(mock_image_open, mock_tesseract):
    mock_image_open.return_value = Mock()
    with patch("app.services.ocr._preprocess_image", side_effect=lambda img: img), \
         patch("app.services.ocr.classify_page", return_value="tesseract"):
        [page] = extract_pages("test.jpg")

    assert page.raw_text == "Sample extracted text"
    assert page.extraction_tier == "tesseract"
    mock_image_open.assert_called_once_with("test.jpg")
    mock_tesseract.assert_called_once()


@patch("app.services.ocr.pdfplumber.open")
def test_digital_pdf_uses_text_layer(mock_pdf_open):
    text = "Hemoglobin 13.5 g/dL 13.0 - 17.0\n" * 5
    pdf_page = Mock()
    pdf_page.extract_text.return_value = text
    pdf = Mock(pages=[pdf_page])
    pdf.__enter__ = Mock(return_value=pdf)
    pdf.__exit__ = Mock(return_value=None)
    mock_pdf_open.return_value = pdf

    [page] = extract_pages("test.pdf")

    assert page.raw_text == text.strip()
    assert page.extraction_tier == "digital_text"


def test_missing_file_propagates():
    with patch("app.services.ocr.Image.open", side_effect=FileNotFoundError("File not found")):
        with pytest.raises(FileNotFoundError):
            extract_pages("test.txt")


def test_columns_split_into_blocks_are_rejoined_as_rows():
    """PSM 3 can return a table one column per block; rows must be rebuilt."""
    from app.services.ocr import _layout_rows

    data = _words(
        ("Haemoglobin", 1, 1, 0, 100), ("Platelets", 1, 2, 0, 140),   # names column
        ("10.8", 2, 1, 300, 102), ("1.45", 2, 2, 300, 141),           # values column
        ("g/dL", 3, 1, 450, 99), ("lakhs/cumm", 3, 2, 450, 142),      # units column
    )
    assert _layout_rows(data) == "Haemoglobin  10.8  g/dL\nPlatelets  1.45  lakhs/cumm"


def test_layout_ignores_empty_words():
    from app.services.ocr import _layout_rows

    assert _layout_rows(_words(("", 1, 1, 0, 0), ("  ", 1, 1, 10, 0))) == ""
