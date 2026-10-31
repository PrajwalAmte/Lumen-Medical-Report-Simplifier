from unittest.mock import Mock, patch

import pytest

from app.services.ocr import extract_pages


@patch("app.services.ocr.pytesseract.image_to_string", return_value="Sample extracted text")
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
