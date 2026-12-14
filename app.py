from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Iterable
from xml.sax.saxutils import escape

import pandas as pd
import streamlit as st
from bs4 import BeautifulSoup
from docx import Document
from pypdf import PdfReader, PdfWriter
from pptx import Presentation
from reportlab.lib import pagesizes
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
from striprtf.striprtf import rtf_to_text

from detector import AIDetector, DetectorError



# Streamlit setup

st.set_page_config(page_title="AI Content Checker & PDF Tools", layout="wide")

st.title("AI Content Checker & PDF Tools")
st.caption("Analyze documents for AI-writing signals and perform common PDF tasks.")

SUPPORTED_EXTENSIONS = [
    "pdf", "docx", "xlsx", "xls", "csv", "txt", "md", "markdown",
    "html", "htm", "pptx", "rtf", "json", "xml", "yaml", "yml",
    "py", "ipynb", "sql", "js", "ts", "log", "rst", "tex", "toml", "ini",
]
TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".json", ".xml", ".yaml", ".yml",
    ".py", ".ipynb", ".sql", ".js", ".ts", ".log", ".rst", ".tex",
    ".toml", ".ini", ".csv",
}



# Shared document extraction helpers

def decode_text(data: bytes) -> str:
    """Decode common text encodings without failing on imperfect files."""
    for encoding in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def get_pdf_reader(data: bytes) -> PdfReader:
    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted:
        try:
            decrypted = reader.decrypt("")
        except Exception as exc:
            raise ValueError("This PDF is password-protected.") from exc
        if not decrypted:
            raise ValueError("This PDF is password-protected. Entering a password is not supported yet.")
    return reader


def extract_pdf_text(data: bytes) -> tuple[str, int]:
    reader = get_pdf_reader(data)
    pages: list[str] = []
    for page_number, page in enumerate(reader.pages, start=1):
        try:
            page_text = page.extract_text() or ""
        except Exception:
            page_text = ""
        if page_text.strip():
            pages.append(f"[Page {page_number}]\n{page_text.strip()}")
    return "\n\n".join(pages), len(reader.pages)


def extract_docx_text(data: bytes) -> tuple[str, int]:
    document = Document(io.BytesIO(data))
    sections: list[str] = []

    for paragraph in document.paragraphs:
        value = paragraph.text.strip()
        if value:
            sections.append(value)

    for table_number, table in enumerate(document.tables, start=1):
        rows = []
        for row in table.rows:
            cells = [cell.text.replace("\n", " ").strip() for cell in row.cells]
            rows.append("\t".join(cells))
        if rows:
            sections.append(f"[Table {table_number}]\n" + "\n".join(rows))

    return "\n\n".join(sections), max(1, len(document.paragraphs) + len(document.tables))


def extract_excel_text(data: bytes, suffix: str) -> tuple[str, int]:
    try:
        workbook = pd.ExcelFile(io.BytesIO(data))
    except Exception as exc:
        raise ValueError(f"Could not read this Excel file: {exc}") from exc

    sections: list[str] = []
    for sheet_name in workbook.sheet_names:
        try:
            frame = pd.read_excel(workbook, sheet_name=sheet_name, nrows=5000)
            frame = frame.iloc[:, :100].fillna("")
            sections.append(f"[Sheet: {sheet_name}]\n{frame.to_csv(index=False, sep=chr(9))}")
        except Exception as exc:
            sections.append(f"[Sheet: {sheet_name}] Could not read sheet: {exc}")

    note = "\n\n[Extraction limit: up to 5,000 rows and 100 columns per sheet.]"
    return "\n\n".join(sections) + note, len(workbook.sheet_names)


def extract_pptx_text(data: bytes) -> tuple[str, int]:
    presentation = Presentation(io.BytesIO(data))
    sections: list[str] = []

    for slide_number, slide in enumerate(presentation.slides, start=1):
        slide_parts: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text.strip():
                slide_parts.append(shape.text.strip())
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    slide_parts.append("\t".join(cell.text.strip() for cell in row.cells))
        if slide_parts:
            sections.append(f"[Slide {slide_number}]\n" + "\n".join(slide_parts))

    return "\n\n".join(sections), len(presentation.slides)


def extract_notebook_text(data: bytes) -> tuple[str, int]:
    try:
        notebook = json.loads(decode_text(data))
    except json.JSONDecodeError as exc:
        raise ValueError("This Jupyter Notebook file is not valid JSON.") from exc

    sections: list[str] = []
    cells = notebook.get("cells", [])
    for index, cell in enumerate(cells, start=1):
        source = cell.get("source", "")
        if isinstance(source, list):
            source = "".join(source)
        if str(source).strip():
            cell_type = cell.get("cell_type", "cell")
            sections.append(f"[{cell_type.title()} cell {index}]\n{source.strip()}")
    return "\n\n".join(sections), len(cells)


def extract_document_text(file_name: str, data: bytes) -> tuple[str, int, str]:
    suffix = Path(file_name).suffix.lower()

    if suffix == ".pdf":
        text, units = extract_pdf_text(data)
        return text, units, "pages"
    if suffix == ".docx":
        text, units = extract_docx_text(data)
        return text, units, "document elements"
    if suffix in {".xlsx", ".xls"}:
        text, units = extract_excel_text(data, suffix)
        return text, units, "sheets"
    if suffix == ".pptx":
        text, units = extract_pptx_text(data)
        return text, units, "slides"
    if suffix in {".html", ".htm"}:
        soup = BeautifulSoup(decode_text(data), "html.parser")
        for element in soup(["script", "style", "noscript"]):
            element.decompose()
        text = soup.get_text(separator="\n", strip=True)
        return text, 1, "HTML document"
    if suffix == ".rtf":
        return rtf_to_text(decode_text(data)), 1, "document"
    if suffix == ".ipynb":
        text, units = extract_notebook_text(data)
        return text, units, "notebook cells"
    if suffix in TEXT_EXTENSIONS:
        return decode_text(data), 1, "text file"

    raise ValueError(f"Unsupported file format: {suffix or 'unknown'}")


def split_text(text: str, max_chars: int = 1200) -> list[str]:
    """Split text by paragraphs, then by word boundaries for oversized blocks."""
    paragraphs = [re.sub(r"\s+", " ", part).strip() for part in re.split(r"\n+", text)]
    paragraphs = [part for part in paragraphs if part]
    chunks: list[str] = []
    current = ""

    for paragraph in paragraphs:
        while len(paragraph) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            cut = paragraph.rfind(" ", 0, max_chars)
            if cut < 1:
                cut = max_chars
            chunks.append(paragraph[:cut].strip())
            paragraph = paragraph[cut:].strip()

        candidate = f"{current} {paragraph}".strip()
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = paragraph

    if current:
        chunks.append(current)
    return chunks


@st.cache_resource(show_spinner="Loading the AI detection model...")
def load_detector() -> AIDetector:
    return AIDetector()



# PDF utility helpers

def find_ghostscript() -> str | None:
    for command in ("gs", "gswin64c", "gswin32c"):
        path = shutil.which(command)
        if path:
            return path
    return None


def find_libreoffice() -> str | None:
    for command in ("soffice", "libreoffice", "soffice.exe"):
        path = shutil.which(command)
        if path:
            return path
    common_paths = [
        Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
        Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
    ]
    return next((str(path) for path in common_paths if path.exists()), None)


def compress_pdf(data: bytes, method: str) -> bytes:
    if method == "Lossless optimization (pikepdf)":
        try:
            import pikepdf
        except ImportError as exc:
            raise ValueError("Install pikepdf first: pip install pikepdf") from exc

        output = io.BytesIO()
        try:
            with pikepdf.open(io.BytesIO(data)) as pdf:
                pdf.save(
                    output,
                    compress_streams=True,
                    recompress_flate=True,
                    object_stream_mode=pikepdf.ObjectStreamMode.generate,
                )
        except Exception as exc:
            raise ValueError(f"Could not optimize this PDF: {exc}") from exc
        return output.getvalue()

    ghostscript = find_ghostscript()
    if not ghostscript:
        raise ValueError("Ghostscript was not found. Install Ghostscript or choose lossless optimization.")

    preset_map = {
        "Smallest file (lower image quality)": "/screen",
        "Balanced compression": "/ebook",
        "Higher quality (less compression)": "/printer",
    }
    preset = preset_map.get(method, "/ebook")

    with tempfile.TemporaryDirectory() as temp_dir:
        input_path = Path(temp_dir) / "input.pdf"
        output_path = Path(temp_dir) / "compressed.pdf"
        input_path.write_bytes(data)
        command = [
            ghostscript,
            "-sDEVICE=pdfwrite",
            "-dCompatibilityLevel=1.5",
            f"-dPDFSETTINGS={preset}",
            "-dNOPAUSE",
            "-dBATCH",
            "-dQUIET",
            "-dSAFER",
            f"-sOutputFile={output_path}",
            str(input_path),
        ]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("PDF compression timed out after 5 minutes.") from exc
        except subprocess.CalledProcessError as exc:
            details = (exc.stderr or exc.stdout or "Unknown Ghostscript error").strip()
            raise ValueError(f"Ghostscript could not compress this PDF: {details[-1200:]}") from exc
        if not output_path.exists():
            raise ValueError("Ghostscript did not produce an output PDF.")
        return output_path.read_bytes()


def merge_pdf_files(files: Iterable[tuple[str, bytes]]) -> bytes:
    writer = PdfWriter()
    readers: list[PdfReader] = []
    file_count = 0

    for _, data in files:
        reader = get_pdf_reader(data)
        readers.append(reader)
        writer.append(reader)
        file_count += 1

    if file_count < 2:
        raise ValueError("Select at least two PDF files to merge.")

    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def parse_page_ranges(value: str, page_count: int) -> list[tuple[int, int]]:
    """Parse user input like '1-3, 5, 8-10' into inclusive page ranges."""
    ranges: list[tuple[int, int]] = []
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if not parts:
        raise ValueError("Enter at least one page or page range.")

    for part in parts:
        if "-" in part:
            bits = [bit.strip() for bit in part.split("-")]
            if len(bits) != 2 or not all(bit.isdigit() for bit in bits):
                raise ValueError(f"Invalid page range: {part}")
            start, end = map(int, bits)
        else:
            if not part.isdigit():
                raise ValueError(f"Invalid page number: {part}")
            start = end = int(part)

        if start < 1 or end < 1 or start > end or end > page_count:
            raise ValueError(f"Page range '{part}' is outside 1-{page_count}.")
        ranges.append((start, end))

    return ranges


def split_pdf_to_zip(data: bytes, ranges: list[tuple[int, int]], stem: str) -> bytes:
    reader = get_pdf_reader(data)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index, (start, end) in enumerate(ranges, start=1):
            writer = PdfWriter()
            for page_number in range(start - 1, end):
                writer.add_page(reader.pages[page_number])
            page_buffer = io.BytesIO()
            writer.write(page_buffer)
            if start == end:
                filename = f"{stem}_page_{start:03d}.pdf"
            else:
                filename = f"{stem}_pages_{start:03d}-{end:03d}.pdf"
            archive.writestr(filename, page_buffer.getvalue())
    return output.getvalue()


def pdf_to_images_zip(data: bytes, stem: str) -> bytes:
    try:
        import pymupdf
    except ImportError as exc:
        raise ValueError("Install PyMuPDF first: pip install pymupdf") from exc

    output = io.BytesIO()
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for index, page in enumerate(document, start=1):
                pixmap = page.get_pixmap(dpi=150, alpha=False)
                archive.writestr(f"{stem}_page_{index:03d}.png", pixmap.tobytes("png"))
        document.close()
    except Exception as exc:
        raise ValueError(f"Could not convert PDF pages to images: {exc}") from exc
    return output.getvalue()


def office_to_pdf(data: bytes, file_name: str) -> bytes:
    office = find_libreoffice()
    if not office:
        raise ValueError(
            "LibreOffice was not found. Install LibreOffice and make sure 'soffice' is available in PATH."
        )

    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        input_path = temp_path / Path(file_name).name
        input_path.write_bytes(data)
        command = [office, "--headless", "--convert-to", "pdf", "--outdir", str(temp_path), str(input_path)]
        try:
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Document conversion timed out after 3 minutes.") from exc
        except subprocess.CalledProcessError as exc:
            details = (exc.stderr or exc.stdout or "Unknown LibreOffice error").strip()
            raise ValueError(f"LibreOffice could not convert this file: {details[-1200:]}") from exc

        output_path = temp_path / f"{input_path.stem}.pdf"
        if not output_path.exists():
            raise ValueError("LibreOffice did not produce a PDF file.")
        return output_path.read_bytes()


def text_to_pdf(text: str) -> bytes:
    output = io.BytesIO()
    styles = getSampleStyleSheet()
    body = ParagraphStyle(
        "DocumentBody",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        spaceAfter=3,
        wordWrap="CJK",
    )
    document = SimpleDocTemplate(
        output,
        pagesize=pagesizes.A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
    )
    story = []
    for line in text.splitlines() or [""]:
        if line.strip():
            story.append(Paragraph(escape(line), body))
        else:
            story.append(Spacer(1, 4))
    document.build(story)
    return output.getvalue()


def excel_to_csv_zip(data: bytes, stem: str) -> bytes:
    workbook = pd.ExcelFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for sheet_name in workbook.sheet_names:
            frame = pd.read_excel(workbook, sheet_name=sheet_name)
            safe_sheet = re.sub(r"[^A-Za-z0-9_-]+", "_", sheet_name).strip("_") or "sheet"
            archive.writestr(
                f"{stem}_{safe_sheet}.csv",
                frame.to_csv(index=False).encode("utf-8-sig"),
            )
    return output.getvalue()


def convert_document(data: bytes, file_name: str, action: str) -> tuple[bytes, str, str]:
    suffix = Path(file_name).suffix.lower()
    stem = Path(file_name).stem

    if action == "pdf_docx":
        try:
            from pdf2docx import Converter
        except ImportError as exc:
            raise ValueError("Install pdf2docx first: pip install pdf2docx") from exc
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "input.pdf"
            output_path = Path(temp_dir) / f"{stem}.docx"
            input_path.write_bytes(data)
            converter = Converter(str(input_path))
            try:
                converter.convert(str(output_path))
            finally:
                converter.close()
            return output_path.read_bytes(), f"{stem}.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    if action == "pdf_png":
        return pdf_to_images_zip(data, stem), f"{stem}_pages.zip", "application/zip"

    if action == "pdf_txt":
        text, _ = extract_pdf_text(data)
        return text.encode("utf-8-sig"), f"{stem}.txt", "text/plain"

    if action == "office_pdf":
        return office_to_pdf(data, file_name), f"{stem}.pdf", "application/pdf"

    if action == "csv_xlsx":
        frame = pd.read_csv(io.BytesIO(data), encoding="utf-8-sig")
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            frame.to_excel(writer, index=False, sheet_name="Data")
        return output.getvalue(), f"{stem}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    if action == "excel_csv":
        return excel_to_csv_zip(data, stem), f"{stem}_csv_sheets.zip", "application/zip"

    if action == "docx_txt":
        text, _ = extract_docx_text(data)
        return text.encode("utf-8-sig"), f"{stem}.txt", "text/plain"

    if action == "html_txt":
        soup = BeautifulSoup(decode_text(data), "html.parser")
        for element in soup(["script", "style", "noscript"]):
            element.decompose()
        text = soup.get_text(separator="\n", strip=True)
        return text.encode("utf-8-sig"), f"{stem}.txt", "text/plain"

    if action == "rtf_txt":
        text = rtf_to_text(decode_text(data))
        return text.encode("utf-8-sig"), f"{stem}.txt", "text/plain"

    if action == "md_txt":
        return decode_text(data).encode("utf-8-sig"), f"{stem}.txt", "text/plain"

    if action == "text_pdf":
        text = decode_text(data)
        return text_to_pdf(text), f"{stem}.pdf", "application/pdf"

    raise ValueError(f"Unsupported conversion action for {suffix}.")


def show_download_result(state_key: str) -> None:
    result = st.session_state.get(state_key)
    if result:
        st.download_button(
            label=f"Download {result['filename']}",
            data=result["data"],
            file_name=result["filename"],
            mime=result["mime"],
            use_container_width=True,
            key=f"download_{state_key}",
        )


def store_result(state_key: str, data: bytes, filename: str, mime: str) -> None:
    st.session_state[state_key] = {"data": data, "filename": filename, "mime": mime}



# User interface: AI content checker

def render_ai_checker() -> None:
    st.subheader("AI Content Checker")
    st.warning(
        "This tool provides an automated estimate, not proof of AI authorship. "
        "AI detectors can produce false positives and false negatives, especially "
        "on edited, translated, short, or mixed human/AI text."
    )

    with st.sidebar:
        st.subheader("AI checker")
        st.write("**Supported formats:** PDF, DOCX, XLSX, XLS, CSV, PPTX, TXT, Markdown, HTML, RTF, JSON, code and notebook files.")
        st.caption("Text-based documents are supported. Scanned PDFs and images require OCR, which is not included.")

    uploaded_file = st.file_uploader(
        "Upload a document",
        type=SUPPORTED_EXTENSIONS,
        help="Supported formats include PDF, Word, Excel, PowerPoint, CSV, TXT, Markdown, HTML, RTF, JSON and code files.",
        key="ai_document_uploader",
    )

    if uploaded_file:
        file_size_kb = uploaded_file.size / 1024
        st.info(f"Selected file: **{uploaded_file.name}** · {file_size_kb:,.1f} KB")

        if st.button("Analyze document", type="primary", use_container_width=True, key="analyze_document"):
            try:
                with st.spinner("Extracting document text..."):
                    extracted_text, unit_count, unit_label = extract_document_text(
                        uploaded_file.name,
                        uploaded_file.getvalue(),
                    )

                if not extracted_text.strip():
                    st.error(
                        "No selectable text was found. The file may contain only images, "
                        "or its text may not be extractable. OCR is not included in this version."
                    )
                    return

                if len(extracted_text.strip()) < 300:
                    st.error("The document contains too little text for a meaningful analysis (minimum 300 characters).")
                    return

                chunks = split_text(extracted_text)
                st.write(f"Extracted **{len(extracted_text):,} characters** from **{unit_count} {unit_label}**.")
                st.write(f"Analysis will use **{len(chunks)} segments**.")

                detector = load_detector()
                results = []
                progress = st.progress(0)
                status = st.empty()

                for index, chunk in enumerate(chunks, start=1):
                    status.write(f"Analyzing segment {index} of {len(chunks)}...")
                    prediction = detector.predict(chunk)
                    results.append({
                        "Segment": index,
                        "AI score (%)": round(float(prediction["ai_score"]) * 100, 1),
                        "Human score (%)": round(float(prediction["human_score"]) * 100, 1),
                        "Text": chunk,
                    })
                    progress.progress(index / len(chunks))

                status.success("Analysis completed.")
                result_df = pd.DataFrame(results)
                total_chars = sum(len(item["Text"]) for item in results)
                average_ai = sum(item["AI score (%)"] * len(item["Text"]) for item in results) / total_chars
                average_human = sum(item["Human score (%)"] * len(item["Text"]) for item in results) / total_chars

                st.divider()
                st.subheader("Overall estimate")
                metric1, metric2, metric3 = st.columns(3)
                metric1.metric("Average AI signal", f"{average_ai:.1f}%")
                metric2.metric("Average human signal", f"{average_human:.1f}%")
                metric3.metric("Analyzed segments", len(results))
                st.caption(
                    "The document score is a character-weighted mean of segment scores. "
                    "It is not a calibrated probability that the document was written by AI."
                )

                st.subheader("Segment results")
                st.dataframe(
                    result_df[["Segment", "AI score (%)", "Human score (%)"]],
                    use_container_width=True,
                    hide_index=True,
                )

                for item in results:
                    with st.expander(f"Segment {item['Segment']} — AI signal {item['AI score (%)']:.1f}%"):
                        st.text(item["Text"])

                report = result_df.to_csv(index=False).encode("utf-8-sig")
                report_name = f"{Path(uploaded_file.name).stem}_ai_check.csv"
                st.download_button(
                    "Download segment report (CSV)",
                    data=report,
                    file_name=report_name,
                    mime="text/csv",
                    use_container_width=True,
                )

            except (ValueError, DetectorError) as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"Analysis failed: {exc}")
                st.caption("Check the model download, package versions, and application logs.")



# User interface: PDF tools

def render_pdf_tools() -> None:
    st.subheader("PDF Tools")
    st.caption("Compress, merge, split and convert PDF or Office documents.")

    compress_tab, merge_tab, split_tab, convert_tab = st.tabs(
        ["Compress", "Merge", "Split", "Convert"]
    )

    with compress_tab:
        st.markdown("**Compress PDF**")
        st.write("Reduce the size of a PDF. Lossless optimization preserves image quality; Ghostscript can reduce images more aggressively.")
        pdf_file = st.file_uploader("Choose a PDF", type=["pdf"], key="compress_pdf_upload")
        ghostscript_available = find_ghostscript() is not None
        compression_options = ["Lossless optimization (pikepdf)"]
        if ghostscript_available:
            compression_options += [
                "Smallest file (lower image quality)",
                "Balanced compression",
                "Higher quality (less compression)",
            ]
        else:
            st.info("Ghostscript is not installed. Only lossless optimization is available in this app environment.")

        method = st.selectbox("Compression method", compression_options, key="compression_method")
        if pdf_file and st.button("Compress PDF", type="primary", key="run_compress"):
            try:
                original = pdf_file.getvalue()
                compressed = compress_pdf(original, method)
                output_name = f"{Path(pdf_file.name).stem}_compressed.pdf"
                store_result("compress_result", compressed, output_name, "application/pdf")
                reduction = (1 - len(compressed) / len(original)) * 100 if original else 0
                st.success("PDF optimization completed.")
                st.write(f"Original: **{len(original) / 1024:,.1f} KB** · Output: **{len(compressed) / 1024:,.1f} KB**")
                if reduction > 0:
                    st.write(f"File size reduced by **{reduction:.1f}%**.")
                elif reduction < 0:
                    st.warning(f"The optimized file is {abs(reduction):.1f}% larger. This can happen when the source was already optimized.")
                else:
                    st.write("The output file has the same size as the original.")
            except Exception as exc:
                st.error(str(exc))
        show_download_result("compress_result")

    with merge_tab:
        st.markdown("**Merge PDF files**")
        st.write("Combine multiple PDF files into one document. Files are merged in the order shown by the uploader.")
        merge_files = st.file_uploader(
            "Choose two or more PDF files",
            type=["pdf"],
            accept_multiple_files=True,
            key="merge_pdf_uploads",
        )
        if merge_files:
            st.write("Selected files:")
            for index, item in enumerate(merge_files, start=1):
                st.write(f"{index}. {item.name}")
        if merge_files and st.button("Merge PDFs", type="primary", key="run_merge"):
            try:
                merged = merge_pdf_files((item.name, item.getvalue()) for item in merge_files)
                store_result("merge_result", merged, "merged_document.pdf", "application/pdf")
                st.success(f"Successfully merged {len(merge_files)} PDF files.")
            except Exception as exc:
                st.error(str(exc))
        show_download_result("merge_result")

    with split_tab:
        st.markdown("**Split PDF**")
        st.write("Create one PDF per page or split selected page ranges into separate files.")
        split_file = st.file_uploader("Choose a PDF to split", type=["pdf"], key="split_pdf_upload")
        split_mode = st.radio(
            "Split method",
            ["Every page into a separate PDF", "Custom page ranges"],
            key="split_mode",
        )
        page_range_input = ""
        if split_mode == "Custom page ranges":
            page_range_input = st.text_input(
                "Page ranges",
                placeholder="Example: 1-3, 5, 8-10",
                help="Page numbers start at 1. Each comma-separated item creates a separate PDF.",
                key="split_page_ranges",
            )
        if split_file and st.button("Split PDF", type="primary", key="run_split"):
            try:
                reader = get_pdf_reader(split_file.getvalue())
                page_count = len(reader.pages)
                if split_mode == "Every page into a separate PDF":
                    ranges = [(page, page) for page in range(1, page_count + 1)]
                else:
                    ranges = parse_page_ranges(page_range_input, page_count)
                archive = split_pdf_to_zip(split_file.getvalue(), ranges, Path(split_file.name).stem)
                output_name = f"{Path(split_file.name).stem}_split.zip"
                store_result("split_result", archive, output_name, "application/zip")
                st.success(f"Created {len(ranges)} PDF file(s) from {page_count} source pages.")
            except Exception as exc:
                st.error(str(exc))
        show_download_result("split_result")

    with convert_tab:
        st.markdown("**Convert files**")
        st.write("Available conversions depend on the file type. Some conversions need LibreOffice or the optional pdf2docx package.")
        convert_file = st.file_uploader(
            "Choose a file to convert",
            type=["pdf", "docx", "xlsx", "xls", "pptx", "csv", "txt", "md", "markdown", "html", "htm", "rtf"],
            key="convert_file_upload",
        )

        conversion_map = {
            ".pdf": [
                ("PDF to Word (.docx)", "pdf_docx"),
                ("PDF to PNG images (.zip)", "pdf_png"),
                ("PDF to text (.txt)", "pdf_txt"),
            ],
            ".docx": [("Word to PDF", "office_pdf"), ("Word to text (.txt)", "docx_txt")],
            ".xlsx": [("Excel to PDF", "office_pdf"), ("Excel sheets to CSV files (.zip)", "excel_csv")],
            ".xls": [("Excel to PDF", "office_pdf"), ("Excel sheets to CSV files (.zip)", "excel_csv")],
            ".pptx": [("PowerPoint to PDF", "office_pdf")],
            ".csv": [("CSV to Excel (.xlsx)", "csv_xlsx"), ("CSV to PDF", "text_pdf")],
            ".txt": [("TXT to PDF", "text_pdf")],
            ".md": [("Markdown to PDF (plain text rendering)", "text_pdf"), ("Markdown to TXT", "md_txt")],
            ".markdown": [("Markdown to PDF (plain text rendering)", "text_pdf"), ("Markdown to TXT", "md_txt")],
            ".html": [("HTML to PDF", "office_pdf"), ("HTML to text (.txt)", "html_txt")],
            ".htm": [("HTML to PDF", "office_pdf"), ("HTML to text (.txt)", "html_txt")],
            ".rtf": [("RTF to PDF", "office_pdf"), ("RTF to text (.txt)", "rtf_txt")],
        }

        if convert_file:
            suffix = Path(convert_file.name).suffix.lower()
            options = conversion_map.get(suffix, [])
            if not options:
                st.warning("No conversion has been configured for this file type.")
            else:
                labels = [label for label, _ in options]
                selected_label = st.selectbox("Convert to", labels, key=f"convert_choice_{suffix}")
                selected_action = dict(options)[selected_label]
                if st.button("Convert file", type="primary", key="run_convert"):
                    try:
                        converted, output_name, mime = convert_document(
                            convert_file.getvalue(),
                            convert_file.name,
                            selected_action,
                        )
                        store_result("convert_result", converted, output_name, mime)
                        st.success("Conversion completed.")
                    except Exception as exc:
                        st.error(str(exc))
        show_download_result("convert_result")

        st.caption(
            "Notes: PDF-to-Word conversion may not preserve the original layout perfectly. "
            "Markdown-to-PDF is rendered as plain text; it does not reproduce GitHub-style Markdown formatting."
        )



# Main navigation

with st.sidebar:
    st.title("Workspace")
    selected_page = st.radio(
        "Choose a tool",
        ["AI Content Checker", "PDF Tools"],
        label_visibility="collapsed",
    )

if selected_page == "AI Content Checker":
    render_ai_checker()
else:
    render_pdf_tools()

st.divider()
st.caption("AI Content Checker & PDF Tools · Streamlit · Local processing")
