                    x, y = w - target_width - 24, h - target_height - 24
                elif position == "Bottom left":
                    x, y = 24, 24
                elif position == "Center":
                    x, y = (w - target_width) / 2, (h - target_height) / 2
                else:
                    x, y = w - target_width - 24, 24
                canvas.drawImage(image, x, y, width=target_width, height=target_height,
                                 preserveAspectRatio=True, anchor="c", mask="auto")
                canvas.restoreState()
            overlay = _overlay_pdf(width, height, draw)
            page.merge_page(overlay.pages[0])
        writer.add_page(page)
    return writer_to_bytes(writer)


def protect_pdf(data: bytes, user_password: str, owner_password: str | None = None) -> bytes:
    if not user_password:
        raise PDFToolError("Enter a password for the protected PDF.")
    reader = get_reader(data)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    try:
        writer.encrypt(user_password, owner_password=owner_password or user_password, algorithm="AES-256")
    except Exception as exc:
        raise PDFToolError(f"Could not encrypt this PDF. Check that the cryptography dependency is installed: {exc}") from exc
    return writer_to_bytes(writer)


def unlock_pdf(data: bytes, password: str) -> bytes:
    reader = get_reader(data, password)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    if reader.metadata:
        writer.add_metadata({str(k): str(v) for k, v in reader.metadata.items() if v is not None})
    return writer_to_bytes(writer)


def update_pdf_metadata(data: bytes, metadata: dict[str, str], remove_existing: bool = False) -> bytes:
    reader = get_reader(data)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    if reader.metadata and not remove_existing:
        current = {str(k): str(v) for k, v in reader.metadata.items() if v is not None}
        current.update({f"/{k.lstrip('/')}": v for k, v in metadata.items() if v})
        writer.add_metadata(current)
    else:
        writer.add_metadata({f"/{k.lstrip('/')}": v for k, v in metadata.items() if v})
    return writer_to_bytes(writer)


def ocr_pdf_to_text(data: bytes, language: str = "eng", dpi: int = 200) -> str:
    if not 72 <= int(dpi) <= 600:
        raise PDFToolError("OCR resolution must be between 72 and 600 DPI.")
    try:
        import pymupdf
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        raise PDFToolError("OCR requires PyMuPDF, pytesseract, and Pillow. Install the optional OCR packages.") from exc
    output = []
    document = None
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
        for index, page in enumerate(document, start=1):
            pix = page.get_pixmap(dpi=int(dpi), alpha=False)
            with Image.open(io.BytesIO(pix.tobytes("png"))) as image:
                text = pytesseract.image_to_string(image, lang=language)
            output.append(f"[Page {index}]\n{text.strip()}")
    except Exception as exc:
        raise PDFToolError(f"OCR failed. Make sure the Tesseract application and language data are installed: {exc}") from exc
    finally:
        if document is not None:
            document.close()
    return "\n\n".join(output)


def pdf_preview_images(data: bytes, max_pages: int = 12, dpi: int = 65) -> list[bytes]:
    try:
        import pymupdf
    except ImportError as exc:
        raise PDFToolError("Install PyMuPDF to preview PDF pages: pip install pymupdf") from exc
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
        images = [page.get_pixmap(dpi=dpi, alpha=False).tobytes("png") for page in list(document)[:max_pages]]
        document.close()
        return images
    except Exception as exc:
        raise PDFToolError(f"Could not render page previews: {exc}") from exc
