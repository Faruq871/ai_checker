from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Sequence

from pypdf import PdfReader, PdfWriter


class PDFToolError(ValueError):
    """Raised when a PDF operation cannot be completed safely."""


def get_reader(data: bytes, password: str | None = None) -> PdfReader:
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                result = reader.decrypt(password or "")
            except Exception as exc:
                raise PDFToolError("The PDF is encrypted. Check the password.") from exc
            if not result:
                raise PDFToolError("The PDF is password-protected or the password is incorrect.")
        return reader
    except PDFToolError:
        raise
    except Exception as exc:
        raise PDFToolError(f"Could not read this PDF: {exc}") from exc


def writer_to_bytes(writer: PdfWriter) -> bytes:
    output = io.BytesIO()
    try:
        writer.write(output)
    except Exception as exc:
        raise PDFToolError(f"Could not create the output PDF: {exc}") from exc
    return output.getvalue()


def parse_page_selection(value: str, page_count: int) -> list[int]:
    """Parse 1-based page input such as '1-3, 5, 8' into unique zero-based indices."""
    if page_count < 1:
        raise PDFToolError("The PDF contains no pages.")
    if not value.strip():
        raise PDFToolError("Enter at least one page number or range.")

    selected: list[int] = []
    for part in value.split(","):
        item = part.strip()
        if not item:
            continue
        if re.fullmatch(r"\d+\s*-\s*\d+", item):
            start, end = [int(x.strip()) for x in item.split("-")]
        elif item.isdigit():
            start = end = int(item)
        else:
            raise PDFToolError(f"Invalid page selection: '{item}'. Use a format such as 1-3, 5, 8.")
        if start < 1 or end < start or end > page_count:
            raise PDFToolError(f"Page range '{item}' is outside the valid range 1-{page_count}.")
        selected.extend(range(start - 1, end))

    # Preserve the user's order while preventing accidental duplicate pages.
    return list(dict.fromkeys(selected))


def parse_page_order(value: str, page_count: int) -> list[int]:
    """Parse a 1-based page order while preserving repeated page numbers."""
    if not value.strip():
        raise PDFToolError("Enter the new page order.")
    order: list[int] = []
    for part in value.split(","):
        item = part.strip()
        if not item:
            continue
        if re.fullmatch(r"\d+\s*-\s*\d+", item):
            start, end = [int(x.strip()) for x in item.split("-")]
            if end < start:
                raise PDFToolError(f"Invalid page range: '{item}'.")
            values = range(start, end + 1)
        elif item.isdigit():
            values = [int(item)]
        else:
            raise PDFToolError(f"Invalid page order item: '{item}'.")
        for page_number in values:
            if page_number < 1 or page_number > page_count:
                raise PDFToolError(f"Page number {page_number} is outside the valid range 1-{page_count}.")
            order.append(page_number - 1)
    if not order:
        raise PDFToolError("Enter the new page order.")
    return order


def parse_page_ranges(value: str, page_count: int) -> list[tuple[int, int]]:
    if not value.strip():
        raise PDFToolError("Enter at least one page or page range.")
    ranges: list[tuple[int, int]] = []
    for part in value.split(","):
        item = part.strip()
        if not item:
            continue
        if re.fullmatch(r"\d+\s*-\s*\d+", item):
            start, end = [int(x.strip()) for x in item.split("-")]
        elif item.isdigit():
            start = end = int(item)
        else:
            raise PDFToolError(f"Invalid page range: '{item}'.")
        if start < 1 or end < start or end > page_count:
            raise PDFToolError(f"Page range '{item}' is outside the valid range 1-{page_count}.")
        ranges.append((start, end))
    if not ranges:
        raise PDFToolError("Enter at least one page or page range.")
    return ranges


def get_pdf_info(data: bytes, password: str | None = None) -> dict:
    reader = get_reader(data, password)
    sizes = []
    for page in reader.pages:
        box = page.mediabox
        sizes.append({"width_pt": round(float(box.width), 1), "height_pt": round(float(box.height), 1)})
    return {
        "pages": len(reader.pages),
        "encrypted": reader.is_encrypted,
        "metadata": {str(k): str(v) for k, v in (reader.metadata or {}).items()},
        "page_sizes": sizes,
        "file_size": len(data),
    }


def merge_pdfs(files: Sequence[tuple[str, bytes]]) -> bytes:
    if len(files) < 2:
        raise PDFToolError("Select at least two PDF files.")
    writer = PdfWriter()
    for _, data in files:
        reader = get_reader(data)
        writer.append(reader)
    return writer_to_bytes(writer)


def split_pdf_to_zip(data: bytes, ranges: Sequence[tuple[int, int]], stem: str) -> bytes:
    if not ranges:
        raise PDFToolError("Select at least one page or page range to split.")
    reader = get_reader(data)
    safe_stem = Path(stem).name or "document"
    output = io.BytesIO()
    used_names: set[str] = set()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index, (start, end) in enumerate(ranges, start=1):
            if start < 1 or end < start or end > len(reader.pages):
                raise PDFToolError(f"Invalid page range {start}-{end}.")
            writer = PdfWriter()
            for page_index in range(start - 1, end):
                writer.add_page(reader.pages[page_index])
            filename = f"{safe_stem}_page_{start:03d}.pdf" if start == end else f"{safe_stem}_pages_{start:03d}-{end:03d}.pdf"
            if filename in used_names:
                filename = f"{Path(filename).stem}_part_{index:03d}.pdf"
            used_names.add(filename)
            archive.writestr(filename, writer_to_bytes(writer))
    return output.getvalue()


def extract_pages_to_zip(data: bytes, page_indices: Sequence[int], stem: str) -> bytes:
    reader = get_reader(data)
    if not page_indices:
        raise PDFToolError("Select at least one page to extract.")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for page_index in page_indices:
            if page_index < 0 or page_index >= len(reader.pages):
                raise PDFToolError("A selected page is outside the document.")
            writer = PdfWriter()
            writer.add_page(reader.pages[page_index])
            archive.writestr(f"{stem}_page_{page_index + 1:03d}.pdf", writer_to_bytes(writer))
    return output.getvalue()


def reorder_pdf(data: bytes, page_order: Sequence[int]) -> bytes:
    reader = get_reader(data)
    if not page_order:
        raise PDFToolError("Enter the new page order.")
    if any(index < 0 or index >= len(reader.pages) for index in page_order):
        raise PDFToolError(f"Page order must use page numbers from 1 to {len(reader.pages)}.")
    writer = PdfWriter()
    for index in page_order:
        writer.add_page(reader.pages[index])
    return writer_to_bytes(writer)


def remove_pages(data: bytes, page_indices: Sequence[int]) -> bytes:
    reader = get_reader(data)
    remove_set = set(page_indices)
    if not remove_set:
        raise PDFToolError("Select at least one page to remove.")
    if len(remove_set) >= len(reader.pages):
        raise PDFToolError("You cannot remove every page from a PDF.")
    if any(index < 0 or index >= len(reader.pages) for index in remove_set):
        raise PDFToolError("A selected page is outside the document.")
    writer = PdfWriter()
    for index, page in enumerate(reader.pages):
        if index not in remove_set:
            writer.add_page(page)
    return writer_to_bytes(writer)


def rotate_pdf(data: bytes, page_indices: Sequence[int], angle: int) -> bytes:
    if angle not in (90, 180, 270):
        raise PDFToolError("Rotation must be 90, 180, or 270 degrees clockwise.")
    reader = get_reader(data)
    selected = set(page_indices)
    if not selected:
        selected = set(range(len(reader.pages)))
    writer = PdfWriter()
    for index, page in enumerate(reader.pages):
        if index in selected:
            page.rotate(angle)
        writer.add_page(page)
    return writer_to_bytes(writer)


def crop_pdf(data: bytes, left: float = 0, right: float = 0, top: float = 0, bottom: float = 0) -> bytes:
    """Crop the visible page area by percentage margins on each side."""
    margins = [float(left), float(right), float(top), float(bottom)]
    if any(value < 0 or value >= 45 for value in margins) or left + right >= 90 or top + bottom >= 90:
        raise PDFToolError("Each crop margin must be between 0 and 44%, and opposing margins must total less than 90%.")
    reader = get_reader(data)
    writer = PdfWriter()
    for page in reader.pages:
        box = page.cropbox
        x0, y0, x1, y1 = float(box.left), float(box.bottom), float(box.right), float(box.top)
        width, height = x1 - x0, y1 - y0
        new_left = x0 + width * left / 100
        new_right = x1 - width * right / 100
        new_bottom = y0 + height * bottom / 100
        new_top = y1 - height * top / 100
        page.cropbox.lower_left = (new_left, new_bottom)
        page.cropbox.upper_right = (new_right, new_top)
        writer.add_page(page)
    return writer_to_bytes(writer)


def redact_text(data: bytes, terms: Sequence[str]) -> bytes:
    """Permanently remove matching text areas using PyMuPDF redaction annotations."""
    try:
        import pymupdf
    except ImportError as exc:
        raise PDFToolError("Install PyMuPDF to redact PDF text: pip install pymupdf") from exc
    cleaned_terms = list(dict.fromkeys(term.strip() for term in terms if term.strip()))
    if not cleaned_terms:
        raise PDFToolError("Enter at least one word or phrase to redact.")
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
        match_count = 0
        for page in document:
            for term in cleaned_terms:
                for rectangle in page.search_for(term):
                    page.add_redact_annot(rectangle, fill=(0, 0, 0), cross_out=False)
                    match_count += 1
            page.apply_redactions()
        if match_count == 0:
            document.close()
            raise PDFToolError("No matching selectable text was found. OCR is required for image-only text.")
        result = document.tobytes(garbage=4, deflate=True)
        document.close()
        return result
    except PDFToolError:
        raise
    except Exception as exc:
        raise PDFToolError(f"Text redaction failed: {exc}") from exc


def find_ghostscript() -> str | None:
    for command in ("gs", "gswin64c", "gswin32c"):
        found = shutil.which(command)
        if found:
            return found
    return None


def compress_pdf(data: bytes, method: str) -> bytes:
    if method == "Lossless optimization (pikepdf)":
        try:
            import pikepdf
        except ImportError as exc:
            raise PDFToolError("Install pikepdf to use lossless optimization: pip install pikepdf") from exc
        output = io.BytesIO()
        try:
            with pikepdf.open(io.BytesIO(data)) as pdf:
                pdf.save(output, compress_streams=True, recompress_flate=True,
                         object_stream_mode=pikepdf.ObjectStreamMode.generate)
        except Exception as exc:
            raise PDFToolError(f"Could not optimize this PDF: {exc}") from exc
        return output.getvalue()

    ghostscript = find_ghostscript()
    if not ghostscript:
        raise PDFToolError("Ghostscript is not installed. Install it or choose lossless optimization.")
    presets = {
        "Smallest file (lower image quality)": "/screen",
        "Balanced compression": "/ebook",
        "Higher quality (less compression)": "/printer",
    }
    preset = presets.get(method)
    if not preset:
        raise PDFToolError("Unknown compression preset.")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "source.pdf"
        target = Path(folder) / "compressed.pdf"
        source.write_bytes(data)
        command = [ghostscript, "-sDEVICE=pdfwrite", "-dCompatibilityLevel=1.5",
                   f"-dPDFSETTINGS={preset}", "-dNOPAUSE", "-dBATCH", "-dQUIET", "-dSAFER",
                   f"-sOutputFile={target}", str(source)]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired as exc:
            raise PDFToolError("PDF compression timed out after five minutes.") from exc
        except subprocess.CalledProcessError as exc:
            details = (exc.stderr or exc.stdout or "Unknown Ghostscript error").strip()
            raise PDFToolError(f"Ghostscript failed: {details[-1000:]}") from exc
        if not target.exists():
            raise PDFToolError("Ghostscript did not create an output file.")
        return target.read_bytes()


def repair_pdf(data: bytes) -> bytes:
    """Attempt a structural rewrite. This cannot recover every corrupted PDF."""
    reader = get_reader(data)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    if reader.metadata:
        writer.add_metadata({str(k): str(v) for k, v in reader.metadata.items() if v is not None})
    return writer_to_bytes(writer)


def pdf_to_text(data: bytes) -> str:
    reader = get_reader(data)
    chunks = []
    for number, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        chunks.append(f"[Page {number}]\n{text.strip()}" if text.strip() else f"[Page {number}]\n[No selectable text found]")
    return "\n\n".join(chunks)


def pdf_to_images_zip(data: bytes, stem: str, dpi: int = 150, image_format: str = "PNG") -> bytes:
    if not 36 <= int(dpi) <= 600:
        raise PDFToolError("Image resolution must be between 36 and 600 DPI.")
    fmt = image_format.upper()
    if fmt not in {"PNG", "JPG", "JPEG"}:
        raise PDFToolError("Image format must be PNG or JPG.")
    try:
        import pymupdf
    except ImportError as exc:
        raise PDFToolError("Install PyMuPDF to convert PDF pages to images: pip install pymupdf") from exc
    output = io.BytesIO()
    extension = "jpg" if fmt in ("JPG", "JPEG") else "png"
    document = None
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
        safe_stem = Path(stem).name or "document"
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for index, page in enumerate(document, start=1):
                pix = page.get_pixmap(dpi=int(dpi), alpha=False)
                archive.writestr(f"{safe_stem}_page_{index:03d}.{extension}", pix.tobytes("jpeg" if extension == "jpg" else "png"))
    except Exception as exc:
        raise PDFToolError(f"Could not convert PDF pages to images: {exc}") from exc
    finally:
        if document is not None:
            document.close()
    return output.getvalue()


def extract_pdf_images_zip(data: bytes, stem: str) -> bytes:
    try:
        import pymupdf
    except ImportError as exc:
        raise PDFToolError("Install PyMuPDF to extract embedded images: pip install pymupdf") from exc
    output = io.BytesIO()
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
        count = 0
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for page_number, page in enumerate(document, start=1):
                for image_number, image_info in enumerate(page.get_images(full=True), start=1):
                    extracted = document.extract_image(image_info[0])
                    extension = extracted.get("ext", "bin")
                    archive.writestr(f"{stem}_page_{page_number:03d}_image_{image_number:03d}.{extension}", extracted["image"])
                    count += 1
        document.close()
        if count == 0:
            raise PDFToolError("No embedded raster images were found in this PDF.")
    except PDFToolError:
        raise
    except Exception as exc:
        raise PDFToolError(f"Could not extract embedded images: {exc}") from exc
    return output.getvalue()


def find_libreoffice() -> str | None:
    for command in ("soffice", "libreoffice", "soffice.exe"):
        found = shutil.which(command)
        if found:
            return found
    common = [Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
              Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe")]
    return next((str(path) for path in common if path.exists()), None)


def office_to_pdf(data: bytes, filename: str) -> bytes:
    office = find_libreoffice()
    if not office:
        raise PDFToolError("LibreOffice is not installed or 'soffice' is not in PATH.")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".rtf", ".html", ".htm"}:
        raise PDFToolError("This file type is not supported for Office-to-PDF conversion.")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / f"input{suffix}"
        source.write_bytes(data)
        command = [office, "--headless", "--convert-to", "pdf", "--outdir", folder, str(source)]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired as exc:
            raise PDFToolError("Office conversion timed out after three minutes.") from exc
        except subprocess.CalledProcessError as exc:
            details = (exc.stderr or exc.stdout or "Unknown LibreOffice error").strip()
            raise PDFToolError(f"LibreOffice conversion failed: {details[-1000:]}") from exc
        target = Path(folder) / "input.pdf"
        if not target.exists():
            raise PDFToolError("LibreOffice did not produce a PDF file.")
        return target.read_bytes()


def images_to_pdf(files: Sequence[tuple[str, bytes]]) -> bytes:
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise PDFToolError("Install Pillow to convert images to PDF: pip install pillow") from exc
    if not files:
        raise PDFToolError("Upload at least one image.")
    images = []
    try:
        for filename, payload in files:
            image = Image.open(io.BytesIO(payload))
            image = ImageOps.exif_transpose(image).convert("RGB")
            images.append(image.copy())
        output = io.BytesIO()
        images[0].save(output, format="PDF", save_all=True, append_images=images[1:], resolution=150)
        return output.getvalue()
    except Exception as exc:
        raise PDFToolError(f"Could not convert the uploaded images: {exc}") from exc
    finally:
        for image in images:
            image.close()


def text_to_pdf(text: str) -> bytes:
    try:
        from xml.sax.saxutils import escape
        from reportlab.lib import pagesizes
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    except ImportError as exc:
        raise PDFToolError("Install ReportLab to convert text to PDF: pip install reportlab") from exc
    output = io.BytesIO()
    styles = getSampleStyleSheet()
    body = ParagraphStyle("ToolkitBody", parent=styles["BodyText"], fontName="Helvetica",
                          fontSize=9, leading=12, spaceAfter=4, wordWrap="CJK")
    document = SimpleDocTemplate(output, pagesize=pagesizes.A4, rightMargin=18 * mm,
                                 leftMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm)
    story = []
    for line in text.splitlines() or [""]:
        story.append(Paragraph(escape(line), body) if line.strip() else Spacer(1, 5))
    document.build(story)
    return output.getvalue()


def _overlay_pdf(page_width: float, page_height: float, draw_callback) -> PdfReader:
    try:
        from reportlab.pdfgen import canvas
    except ImportError as exc:
        raise PDFToolError("Install ReportLab for PDF stamping: pip install reportlab") from exc
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(page_width, page_height))
    draw_callback(pdf, page_width, page_height)
    pdf.save()
    buffer.seek(0)
    return PdfReader(buffer)


def add_text_watermark(data: bytes, text: str, opacity: float = 0.18, font_size: int = 46,
                       angle: int = 45, pages: Sequence[int] | None = None) -> bytes:
    if not text.strip():
        raise PDFToolError("Enter watermark text.")
    reader = get_reader(data)
    selected = set(pages) if pages else set(range(len(reader.pages)))
    writer = PdfWriter()
    for index, page in enumerate(reader.pages):
        if index in selected:
            width, height = float(page.mediabox.width), float(page.mediabox.height)
            def draw(canvas, w, h):
                canvas.saveState()
                try:
                    canvas.setFillAlpha(max(0.02, min(1.0, float(opacity))))
                except AttributeError:
                    pass
                canvas.setFillColorRGB(0.45, 0.45, 0.45)
                canvas.setFont("Helvetica-Bold", max(8, int(font_size)))
                canvas.translate(w / 2, h / 2)
                canvas.rotate(int(angle))
                canvas.drawCentredString(0, 0, text[:160])
                canvas.restoreState()
            overlay = _overlay_pdf(width, height, draw)
            page.merge_page(overlay.pages[0])
        writer.add_page(page)
    return writer_to_bytes(writer)


def add_page_numbers(data: bytes, start_number: int = 1, position: str = "Bottom center",
                     prefix: str = "", suffix: str = "", font_size: int = 10) -> bytes:
    reader = get_reader(data)
    writer = PdfWriter()
    for index, page in enumerate(reader.pages):
        width, height = float(page.mediabox.width), float(page.mediabox.height)
        number_text = f"{prefix}{start_number + index}{suffix}"
        def draw(canvas, w, h, label=number_text):
            canvas.saveState()
            canvas.setFont("Helvetica", max(6, int(font_size)))
            y = 18
            if position == "Bottom left":
                canvas.drawString(30, y, label)
            elif position == "Bottom right":
                canvas.drawRightString(w - 30, y, label)
            elif position == "Top center":
                canvas.drawCentredString(w / 2, h - 25, label)
            else:
                canvas.drawCentredString(w / 2, y, label)
            canvas.restoreState()
        overlay = _overlay_pdf(width, height, draw)
        page.merge_page(overlay.pages[0])
        writer.add_page(page)
    return writer_to_bytes(writer)


def add_image_stamp(data: bytes, image_data: bytes, width_percent: float = 18,
                    position: str = "Bottom right", pages: Sequence[int] | None = None) -> bytes:
    """Place an image such as a signature or logo on selected pages."""
    try:
        from reportlab.lib.utils import ImageReader
    except ImportError as exc:
        raise PDFToolError("Install ReportLab to add an image stamp: pip install reportlab") from exc
    if not image_data:
        raise PDFToolError("Upload a signature or image first.")
    if not 2 <= float(width_percent) <= 80:
        raise PDFToolError("Image width must be between 2% and 80% of the page width.")
    reader = get_reader(data)
    selected = set(pages) if pages else set(range(len(reader.pages)))
    writer = PdfWriter()
    for index, page in enumerate(reader.pages):
        if index in selected:
            width, height = float(page.mediabox.width), float(page.mediabox.height)
            target_width = width * float(width_percent) / 100
            target_height = target_width * 0.55
            def draw(canvas, w, h):
                canvas.saveState()
                image = ImageReader(io.BytesIO(image_data))
                if position == "Top left":
                    x, y = 24, h - target_height - 24
                elif position == "Top right":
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


# -----------------------------------------------------------------------------
# General document extraction and conversion helpers
# -----------------------------------------------------------------------------

SUPPORTED_DOCUMENT_EXTENSIONS = [
    "pdf", "docx", "xlsx", "xls", "csv", "txt", "md", "markdown",
    "html", "htm", "pptx", "rtf", "json", "xml", "yaml", "yml",
    "py", "ipynb", "sql", "js", "ts", "log", "rst", "tex", "toml", "ini",
]

TEXT_DOCUMENT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".json", ".xml", ".yaml", ".yml",
    ".py", ".ipynb", ".sql", ".js", ".ts", ".log", ".rst", ".tex",
    ".toml", ".ini", ".csv",
}


def decode_text(data: bytes) -> str:
    """Decode common text encodings without failing on imperfect files."""
    for encoding in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def extract_document_text(filename: str, data: bytes) -> tuple[str, int, str]:
    """Extract readable text from the supported document formats.

    Returns (text, unit_count, unit_label). Scanned PDF files need OCR separately.
    """
    suffix = Path(filename).suffix.lower()

    if suffix == ".pdf":
        return pdf_to_text(data), len(get_reader(data).pages), "pages"

    if suffix == ".docx":
        try:
            from docx import Document
        except ImportError as exc:
            raise PDFToolError("DOCX extraction requires python-docx. Install it with: pip install python-docx") from exc
        try:
            document = Document(io.BytesIO(data))
            sections = [p.text.strip() for p in document.paragraphs if p.text.strip()]
            for table_index, table in enumerate(document.tables, start=1):
                rows = ["\t".join(cell.text.replace("\n", " ").strip() for cell in row.cells) for row in table.rows]
                if rows:
                    sections.append(f"[Table {table_index}]\n" + "\n".join(rows))
            return "\n\n".join(sections), max(1, len(document.paragraphs) + len(document.tables)), "document elements"
        except Exception as exc:
            raise PDFToolError(f"Could not extract DOCX text: {exc}") from exc

    if suffix in {".xlsx", ".xls"}:
        try:
            import pandas as pd
            workbook = pd.ExcelFile(io.BytesIO(data))
        except ImportError as exc:
            raise PDFToolError("Excel extraction requires pandas and openpyxl (and xlrd for .xls files).") from exc
        except Exception as exc:
            raise PDFToolError(f"Could not read the Excel file: {exc}") from exc
        sections = []
        for sheet_name in workbook.sheet_names:
            try:
                frame = pd.read_excel(workbook, sheet_name=sheet_name, nrows=5000).iloc[:, :100].fillna("")
                sections.append(f"[Sheet: {sheet_name}]\n{frame.to_csv(index=False, sep=chr(9))}")
            except Exception as exc:
                sections.append(f"[Sheet: {sheet_name}] Could not read sheet: {exc}")
        sections.append("[Extraction limit: up to 5,000 rows and 100 columns per sheet.]")
        return "\n\n".join(sections), len(workbook.sheet_names), "sheets"

    if suffix == ".pptx":
        try:
            from pptx import Presentation
        except ImportError as exc:
            raise PDFToolError("PPTX extraction requires python-pptx. Install it with: pip install python-pptx") from exc
        try:
            presentation = Presentation(io.BytesIO(data))
            sections = []
            for slide_number, slide in enumerate(presentation.slides, start=1):
                parts = []
                for shape in slide.shapes:
                    if getattr(shape, "has_text_frame", False) and shape.text.strip():
                        parts.append(shape.text.strip())
                    if getattr(shape, "has_table", False):
                        for row in shape.table.rows:
                            parts.append("\t".join(cell.text.strip() for cell in row.cells))
                if parts:
                    sections.append(f"[Slide {slide_number}]\n" + "\n".join(parts))
            return "\n\n".join(sections), len(presentation.slides), "slides"
        except Exception as exc:
            raise PDFToolError(f"Could not extract PowerPoint text: {exc}") from exc

    if suffix in {".html", ".htm"}:
        try:
            from bs4 import BeautifulSoup
        except ImportError as exc:
            raise PDFToolError("HTML extraction requires beautifulsoup4. Install it with: pip install beautifulsoup4") from exc
        soup = BeautifulSoup(decode_text(data), "html.parser")
        for element in soup(["script", "style", "noscript"]):
            element.decompose()
        return soup.get_text(separator="\n", strip=True), 1, "HTML document"

    if suffix == ".rtf":
        try:
            from striprtf.striprtf import rtf_to_text
        except ImportError as exc:
            raise PDFToolError("RTF extraction requires striprtf. Install it with: pip install striprtf") from exc
        return rtf_to_text(decode_text(data)), 1, "document"

    if suffix == ".ipynb":
        import json
        try:
            notebook = json.loads(decode_text(data))
        except json.JSONDecodeError as exc:
            raise PDFToolError("This Jupyter Notebook is not valid JSON.") from exc
        sections = []
        cells = notebook.get("cells", [])
        for index, cell in enumerate(cells, start=1):
            source = cell.get("source", "")
            if isinstance(source, list):
                source = "".join(source)
            if str(source).strip():
                sections.append(f"[{str(cell.get('cell_type', 'cell')).title()} cell {index}]\n{str(source).strip()}")
        return "\n\n".join(sections), len(cells), "notebook cells"

    if suffix in TEXT_DOCUMENT_EXTENSIONS:
        return decode_text(data), 1, "text file"

    raise PDFToolError(f"Unsupported document format: {suffix or 'unknown'}")



# ----------------------------------------------------------------------------
# Cross-format document conversion helpers
# ----------------------------------------------------------------------------

OFFICE_CONVERT_EXTENSIONS = {
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".odt", ".ods", ".odp", ".rtf", ".html", ".htm",
}


def document_to_pdf(data: bytes, filename: str) -> bytes:
    """Convert a supported non-PDF document to PDF.

    Office, OpenDocument, RTF, and HTML files use LibreOffice to preserve as
    much layout as possible. Plain-text, source-code, notebook, and structured
    text files are extracted and laid out as a readable PDF.
    """
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        raise PDFToolError("The input is already a PDF.")
    if suffix in OFFICE_CONVERT_EXTENSIONS:
        return office_to_pdf(data, filename)

    try:
        text, _, _ = extract_document_text(filename, data)
    except Exception as exc:
        raise PDFToolError(f"Could not convert '{filename}' to PDF: {exc}") from exc
    if not text.strip():
        raise PDFToolError("No readable text was found in this document.")
    return text_to_pdf(text)


def notebook_to_python(data: bytes) -> bytes:
    """Export Jupyter code cells to a .py file and retain Markdown as comments."""
    import json

    try:
        notebook = json.loads(decode_text(data))
    except json.JSONDecodeError as exc:
        raise PDFToolError("This Jupyter Notebook is not valid JSON.") from exc

    if not isinstance(notebook, dict) or not isinstance(notebook.get("cells", []), list):
        raise PDFToolError("The notebook does not contain a valid cells list.")

    output: list[str] = ["# Exported from a Jupyter Notebook", ""]
    for index, cell in enumerate(notebook.get("cells", []), start=1):
        if not isinstance(cell, dict):
            continue
        source = cell.get("source", "")
        source_text = "".join(source) if isinstance(source, list) else str(source)
        if not source_text.strip():
            continue
        cell_type = str(cell.get("cell_type", "code")).lower()
        if cell_type == "markdown":
            output.append(f"# %% [markdown] Cell {index}")
            output.extend(f"# {line}" if line else "#" for line in source_text.rstrip().splitlines())
        elif cell_type == "code":
            output.append(f"# %% Cell {index}")
            for line in source_text.rstrip().splitlines():
                stripped = line.lstrip()
                if stripped.startswith(("%", "!")):
                    indent = line[:len(line) - len(stripped)]
                    output.append(f"{indent}# Notebook-only command: {stripped}")
                else:
                    output.append(line)
        else:
            output.append(f"# %% [{cell_type}] Cell {index}")
            output.extend(f"# {line}" if line else "#" for line in source_text.rstrip().splitlines())
        output.append("")
    return ("\n".join(output).rstrip() + "\n").encode("utf-8-sig")


def json_to_csv(data: bytes) -> bytes:
    """Convert JSON arrays or objects to a flattened CSV table."""
    import json
    import pandas as pd

    try:
        payload = json.loads(decode_text(data))
    except json.JSONDecodeError as exc:
        raise PDFToolError("The JSON file is not valid JSON.") from exc

    try:
        if isinstance(payload, list):
            frame = pd.json_normalize(payload)
        elif isinstance(payload, dict):
            try:
                frame = pd.DataFrame(payload)
                if frame.empty:
                    frame = pd.json_normalize([payload])
            except ValueError:
                frame = pd.json_normalize([payload])
        else:
            frame = pd.DataFrame({"value": [payload]})
        if frame.empty and len(frame.columns) == 0:
            raise PDFToolError("The JSON file does not contain tabular data.")
        return frame.to_csv(index=False).encode("utf-8-sig")
    except PDFToolError:
        raise
    except Exception as exc:
        raise PDFToolError(f"Could not convert JSON to CSV: {exc}") from exc


def xml_to_csv(data: bytes) -> bytes:
    """Convert repeated XML elements to a tabular CSV representation."""
    import pandas as pd

    try:
        frame = pd.read_xml(io.BytesIO(data))
    except Exception as exc:
        raise PDFToolError(
            "Could not parse this XML as a table. Make sure it contains repeated record elements. "
            f"Details: {exc}"
        ) from exc
    if frame is None or frame.empty:
        raise PDFToolError("No tabular records were found in the XML file.")
    return frame.to_csv(index=False).encode("utf-8-sig")

def pdf_to_docx(data: bytes, filename: str = "document.pdf") -> bytes:
    """Convert a PDF to DOCX using the optional pdf2docx package."""
    try:
        from pdf2docx import Converter
    except ImportError as exc:
        raise PDFToolError("PDF-to-Word requires pdf2docx. Install it with: pip install pdf2docx") from exc
    stem = Path(filename).stem or "document"
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "source.pdf"
        target = Path(folder) / f"{stem}.docx"
        source.write_bytes(data)
        converter = Converter(str(source))
        try:
            converter.convert(str(target))
        except Exception as exc:
            raise PDFToolError(f"PDF-to-Word conversion failed: {exc}") from exc
        finally:
            converter.close()
        if not target.exists():
            raise PDFToolError("The PDF-to-Word converter did not create a DOCX file.")
        return target.read_bytes()


def csv_to_xlsx(data: bytes) -> bytes:
    """Convert a CSV file to a single-sheet XLSX workbook."""
    try:
        import pandas as pd
        frame = pd.read_csv(io.BytesIO(data), encoding="utf-8-sig")
    except ImportError as exc:
        raise PDFToolError("CSV-to-Excel requires pandas and openpyxl.") from exc
    except Exception as exc:
        raise PDFToolError(f"Could not read the CSV file: {exc}") from exc
    output = io.BytesIO()
    try:
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            frame.to_excel(writer, index=False, sheet_name="Data")
    except Exception as exc:
        raise PDFToolError(f"Could not create the XLSX workbook: {exc}") from exc
    return output.getvalue()


def excel_sheets_to_csv_zip(data: bytes, filename: str = "workbook.xlsx") -> bytes:
    """Export each workbook sheet as a CSV inside one ZIP archive."""
    try:
        import pandas as pd
        workbook = pd.ExcelFile(io.BytesIO(data))
    except ImportError as exc:
        raise PDFToolError("Excel-to-CSV requires pandas, openpyxl, and xlrd for .xls files.") from exc
    except Exception as exc:
        raise PDFToolError(f"Could not open the Excel workbook: {exc}") from exc
    stem = Path(filename).stem or "workbook"
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for sheet_name in workbook.sheet_names:
            frame = pd.read_excel(workbook, sheet_name=sheet_name)
            safe_sheet = re.sub(r"[^A-Za-z0-9_-]+", "_", sheet_name).strip("_") or "sheet"
            archive.writestr(f"{stem}_{safe_sheet}.csv", frame.to_csv(index=False).encode("utf-8-sig"))
    return output.getvalue()
