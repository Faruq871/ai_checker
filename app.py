from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pandas as pd
import streamlit as st

from pdf_engine import (
    SUPPORTED_DOCUMENT_EXTENSIONS,
    add_image_stamp,
    add_page_numbers,
    add_text_watermark,
    compress_pdf,
    document_to_pdf,
    crop_pdf,
    csv_to_xlsx,
    excel_sheets_to_csv_zip,
    extract_document_text,
    extract_pages_to_zip,
    extract_pdf_images_zip,
    find_ghostscript,
    get_pdf_info,
    images_to_pdf,
    merge_pdfs,
    json_to_csv,
    office_to_pdf,
    ocr_pdf_to_text,
    parse_page_order,
    parse_page_ranges,
    parse_page_selection,
    pdf_to_docx,
    pdf_to_images_zip,
    pdf_to_text,
    notebook_to_python,
    protect_pdf,
    remove_pages,
    repair_pdf,
    redact_text,
    reorder_pdf,
    rotate_pdf,
    split_pdf_to_zip,
    text_to_pdf,
    unlock_pdf,
    xml_to_csv,
    update_pdf_metadata,
)


# -----------------------------------------------------------------------------
# Streamlit configuration and navigation
# -----------------------------------------------------------------------------

st.set_page_config(page_title="PDF Toolkit", page_icon="📄", layout="wide")
st.markdown(
    """
    <style>
    .block-container {padding-top: 1.8rem; padding-bottom: 3rem; max-width: 1450px;}
    [data-testid="stSidebar"] {border-right: 1px solid rgba(128,128,128,.18);}
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("PDF Toolkit")
st.caption("A local-first document workspace for PDF operations, batch conversion, and AI-writing analysis.")

TOOLS = {
    "Organize PDF": ["Merge PDF", "Split PDF", "Organize PDF", "Remove Pages", "Extract Pages", "Rotate PDF"],
    "Optimize PDF": ["Compress PDF", "Repair PDF", "PDF Information"],
    "Convert Files": [
        "PDF to Word", "PDF to Images", "PDF to Text", "Images to PDF", "Office to PDF",
        "Documents to PDF", "Documents to Images", "Text to PDF", "CSV to Excel", "Excel to CSV",
        "JSON to CSV", "XML to CSV", "Notebook to Python", "Documents to Text",
    ],
    "Edit PDF": [
        "Add Watermark", "Add Signature / Image Stamp", "Add Page Numbers", "Crop PDF",
        "Redact Text", "Edit Metadata", "Extract Images",
    ],
    "Protect PDF": ["Protect PDF", "Unlock PDF"],
    "OCR": ["OCR PDF to Text"],
    "AI Checker": ["AI Content Checker"],
}

with st.sidebar:
    st.title("Workspace")
    section = st.radio("Category", list(TOOLS), label_visibility="collapsed")
    tool = st.selectbox("Choose a tool", TOOLS[section], label_visibility="collapsed")
    st.divider()
    st.caption("Batch upload is enabled wherever the operation can sensibly be applied to more than one file.")
    st.caption("When run locally, files are processed on your computer. A hosted deployment processes files on its server.")


# -----------------------------------------------------------------------------
# Shared upload, batch, and download helpers
# -----------------------------------------------------------------------------

PDF_TYPES = ["pdf"]
IMAGE_TYPES = ["png", "jpg", "jpeg", "tif", "tiff", "bmp", "webp"]
OFFICE_TYPES = ["doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp", "rtf", "html", "htm"]
TEXT_TYPES = [
    "txt", "md", "markdown", "csv", "json", "xml", "yaml", "yml", "py", "ipynb",
    "sql", "js", "ts", "log", "rst", "tex", "toml", "ini",
]
DOCUMENT_TO_PDF_TYPES = sorted(set(SUPPORTED_DOCUMENT_EXTENSIONS) - {"pdf"}) + ["doc", "ppt", "odt", "ods", "odp"]
DOCUMENT_TO_IMAGE_TYPES = ["pdf"] + DOCUMENT_TO_PDF_TYPES


def upload_many(label: str, file_types: list[str], key: str):
    files = st.file_uploader(label, type=file_types, accept_multiple_files=True, key=key)
    if files:
        st.caption(f"{len(files)} file(s) selected · {sum(f.size for f in files) / (1024 * 1024):,.2f} MB total")
        st.dataframe(
            [{"#": i, "File": f.name, "Size": f"{f.size / 1024:,.1f} KB"} for i, f in enumerate(files, start=1)],
            use_container_width=True,
            hide_index=True,
        )
    return files


def upload_one(label: str, file_types: list[str], key: str):
    files = upload_many(label, file_types, key)
    if files and len(files) > 1:
        st.warning("This input is a single shared asset. Only the first uploaded file will be used.")
    return files[0] if files else None


def save_result(state_key: str, data: bytes, filename: str, mime: str):
    st.session_state[state_key] = {"data": data, "filename": filename, "mime": mime}


def show_result(state_key: str):
    result = st.session_state.get(state_key)
    if result:
        st.download_button(
            f"Download {result['filename']}",
            data=result["data"],
            file_name=result["filename"],
            mime=result["mime"],
            use_container_width=True,
            key=f"download_{state_key}",
        )


def safe_stem(filename: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", Path(filename).stem).strip("._") or "document"


def run_batch(
    files,
    state_key: str,
    button_label: str,
    processor,
    output_suffix: str,
    output_mime: str = "application/pdf",
    *,
    always_archive: bool = False,
    archive_name: str | None = None,
):
    """Run a shared operation against every uploaded file.

    One successful input downloads as its natural output. Multiple inputs are
    collected into a ZIP. ZIP outputs are nested by source filename to avoid
    collisions and preserve each document's output structure.
    """
    if not files:
        return
    if st.button(button_label, type="primary", use_container_width=True, key=f"run_{state_key}"):
        outputs: list[tuple[str, bytes]] = []
        errors: list[dict[str, str]] = []
        progress = st.progress(0)
        status = st.empty()
        for index, file in enumerate(files, start=1):
            status.write(f"Processing {index} of {len(files)}: {file.name}")
            try:
                result = processor(file.name, file.getvalue())
                if not isinstance(result, bytes) or not result:
                    raise ValueError("The operation returned an empty result.")
                output_name = f"{safe_stem(file.name)}{output_suffix}"
                outputs.append((output_name, result))
            except Exception as exc:
                errors.append({"File": file.name, "Error": str(exc)})
            progress.progress(index / len(files))

        status.empty()
        progress.empty()
        if not outputs:
            st.error("No files could be processed.")
            if errors:
                st.dataframe(errors, use_container_width=True, hide_index=True)
            return

        if len(files) == 1 and len(outputs) == 1 and not always_archive:
            output_name, payload = outputs[0]
            save_result(state_key, payload, output_name, output_mime)
        else:
            archive_buffer = io.BytesIO()
            with zipfile.ZipFile(archive_buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for output_name, payload in outputs:
                    if output_mime == "application/zip":
                        try:
                            with zipfile.ZipFile(io.BytesIO(payload)) as nested:
                                for member in nested.namelist():
                                    if member.endswith("/"):
                                        continue
                                    archive.writestr(f"{Path(output_name).stem}/{member}", nested.read(member))
                        except zipfile.BadZipFile:
                            archive.writestr(output_name, payload)
                    else:
                        archive.writestr(output_name, payload)
                if errors:
                    import csv
                    error_text = io.StringIO()
                    writer = csv.DictWriter(error_text, fieldnames=["File", "Error"])
                    writer.writeheader()
                    writer.writerows(errors)
                    archive.writestr("batch_errors.csv", error_text.getvalue().encode("utf-8-sig"))
            final_name = archive_name or f"{state_key}_batch.zip"
            save_result(state_key, archive_buffer.getvalue(), final_name, "application/zip")

        st.success(f"Processed {len(outputs)} of {len(files)} file(s).")
        if errors:
            st.warning(f"{len(errors)} file(s) could not be processed. Their errors are included in the ZIP report when multiple files were selected.")
            st.dataframe(errors, use_container_width=True, hide_index=True)
    show_result(state_key)


def run_single(button_label: str, key: str, callback, filename: str, mime: str):
    if st.button(button_label, type="primary", use_container_width=True, key=f"run_{key}"):
        try:
            with st.spinner("Processing..."):
                result = callback()
            save_result(key, result, filename, mime)
            st.success("Completed. Your output is ready.")
        except Exception as exc:
            st.error(str(exc))
    show_result(key)


def split_text(text: str, max_chars: int = 1200) -> list[str]:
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
def load_detector():
    from detector import AIDetector
    return AIDetector()


# -----------------------------------------------------------------------------
# Organize PDF
# -----------------------------------------------------------------------------

if tool == "Merge PDF":
    st.header("Merge PDF")
    st.write("Combine two or more PDFs in upload order. The result is one PDF document.")
    files = upload_many("Select two or more PDF files", PDF_TYPES, "merge_files")
    if files:
        run_single("Merge PDFs", "merge_result", lambda: merge_pdfs([(f.name, f.getvalue()) for f in files]),
                   "merged_document.pdf", "application/pdf")

elif tool == "Split PDF":
    st.header("Split PDF")
    st.write("Split one or many PDFs into separate pages or selected page ranges. The batch result is a ZIP.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "split_files")
    mode = st.radio("Split method", ["Every page", "Custom page ranges", "Fixed page intervals"], horizontal=True)
    ranges_text = st.text_input("Page ranges", placeholder="1-3, 5, 8-10", disabled=mode != "Custom page ranges", key="split_ranges")
    interval = st.number_input("Pages per output file", min_value=1, value=5, step=1, disabled=mode != "Fixed page intervals")
    def split_one(name, data):
        count = get_pdf_info(data)["pages"]
        if mode == "Every page":
            ranges = [(n, n) for n in range(1, count + 1)]
        elif mode == "Custom page ranges":
            ranges = parse_page_ranges(ranges_text, count)
        else:
            ranges = [(start, min(start + int(interval) - 1, count)) for start in range(1, count + 1, int(interval))]
        return split_pdf_to_zip(data, ranges, safe_stem(name))
    run_batch(files, "split_result", "Split PDF(s)", split_one, "_split.zip", "application/zip", archive_name="split_pdfs.zip")

elif tool == "Organize PDF":
    st.header("Organize PDF")
    st.write("Apply the same page order to each uploaded PDF. Repeated page numbers duplicate a page.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "organize_files")
    order_text = st.text_input("New page order", placeholder="Example: 3, 1, 2, 4-6", key="organize_order")
    def organize_one(name, data):
        count = get_pdf_info(data)["pages"]
        order = parse_page_order(order_text or f"1-{count}", count)
        return reorder_pdf(data, order)
    run_batch(files, "organize_result", "Apply page order to all PDFs", organize_one, "_organized.pdf")

elif tool == "Remove Pages":
    st.header("Remove Pages")
    st.write("Remove the same page selection from each uploaded PDF.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "remove_files")
    selection = st.text_input("Pages to remove", placeholder="2, 4-6", key="remove_selection")
    def remove_one(name, data):
        count = get_pdf_info(data)["pages"]
        return remove_pages(data, parse_page_selection(selection, count))
    run_batch(files, "remove_result", "Remove selected pages", remove_one, "_pages_removed.pdf")

elif tool == "Extract Pages":
    st.header("Extract Pages")
    st.write("Extract the same selected pages from each PDF. Multiple outputs are combined into one ZIP.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "extract_files")
    selection = st.text_input("Pages to extract", placeholder="1, 3-5, 8", key="extract_selection")
    def extract_one(name, data):
        count = get_pdf_info(data)["pages"]
        return extract_pages_to_zip(data, parse_page_selection(selection, count), safe_stem(name))
    run_batch(files, "extract_result", "Extract selected pages", extract_one, "_extracted.zip", "application/zip", archive_name="extracted_pages.zip")

elif tool == "Rotate PDF":
    st.header("Rotate PDF")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "rotate_files")
    target = st.radio("Pages to rotate", ["All pages", "Selected pages"], horizontal=True)
    selection = st.text_input("Selected pages", placeholder="1, 3-5", disabled=target == "All pages", key="rotate_selection")
    angle = st.selectbox("Clockwise rotation", [90, 180, 270])
    def rotate_one(name, data):
        count = get_pdf_info(data)["pages"]
        pages = parse_page_selection(selection, count) if target == "Selected pages" else list(range(count))
        return rotate_pdf(data, pages, int(angle))
    run_batch(files, "rotate_result", "Rotate PDF(s)", rotate_one, "_rotated.pdf")


# -----------------------------------------------------------------------------
# Optimize PDF
# -----------------------------------------------------------------------------

elif tool == "Compress PDF":
    st.header("Compress PDF")
    st.write("Compress one or many PDFs. Lossless optimization preserves image quality; Ghostscript presets may reduce it.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "compress_files")
    methods = ["Lossless optimization (pikepdf)"]
    if find_ghostscript():
        methods += ["Smallest file (lower image quality)", "Balanced compression", "Higher quality (less compression)"]
    else:
        st.info("Ghostscript was not found. Lossless optimization remains available when pikepdf is installed.")
    method = st.selectbox("Compression level", methods)
    def compress_one(name, data):
        return compress_pdf(data, method)
    run_batch(files, "compress_result", "Compress PDF(s)", compress_one, "_compressed.pdf")

elif tool == "Repair PDF":
    st.header("Repair PDF")
    st.write("Attempt a structural rewrite of each PDF. This may fix minor issues but cannot recover every damaged file.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "repair_files")
    run_batch(files, "repair_result", "Attempt repair on all files", lambda name, data: repair_pdf(data), "_repaired.pdf")

elif tool == "PDF Information":
    st.header("PDF Information")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "info_files")
    if files and st.button("Read PDF information", type="primary", use_container_width=True, key="read_pdf_info"):
        rows = []
        for file in files:
            try:
                info = get_pdf_info(file.getvalue())
                rows.append({
                    "File": file.name,
                    "Pages": info["pages"],
                    "Size (KB)": round(info["file_size"] / 1024, 1),
                    "Encrypted": info["encrypted"],
                    "Title": info["metadata"].get("/Title", ""),
                    "Author": info["metadata"].get("/Author", ""),
                })
            except Exception as exc:
                rows.append({"File": file.name, "Error": str(exc)})
        st.dataframe(rows, use_container_width=True, hide_index=True)
        st.session_state["pdf_info_rows"] = rows
    if st.session_state.get("pdf_info_rows"):
        csv_data = pd.DataFrame(st.session_state["pdf_info_rows"]).to_csv(index=False).encode("utf-8-sig")
        st.download_button("Download information report (CSV)", csv_data, "pdf_information.csv", "text/csv", use_container_width=True)


# -----------------------------------------------------------------------------
# Convert documents
# -----------------------------------------------------------------------------

elif tool == "PDF to Word":
    st.header("PDF to Word")
    st.write("Convert one or many PDFs to editable DOCX files. Complex layouts and scanned pages may not convert perfectly.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "pdf_word_files")
    run_batch(files, "pdf_word_result", "Convert PDF(s) to Word", lambda name, data: pdf_to_docx(data, name), " .docx".strip())

elif tool == "PDF to Images":
    st.header("PDF to Images")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "pdf_images_files")
    dpi = st.slider("Image resolution (DPI)", 72, 400, 150, step=25)
    image_format = st.selectbox("Image format", ["PNG", "JPG"])
    run_batch(files, "pdf_images_result", "Convert PDF(s) to images", lambda name, data: pdf_to_images_zip(data, safe_stem(name), int(dpi), image_format), "_images.zip", "application/zip", archive_name="pdf_images.zip")

elif tool == "PDF to Text":
    st.header("PDF to Text")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "pdf_text_files")
    run_batch(files, "pdf_text_result", "Extract text from PDF(s)", lambda name, data: pdf_to_text(data).encode("utf-8-sig"), " .txt".strip(), "text/plain")

elif tool == "Images to PDF":
    st.header("Images to PDF")
    st.write("Combine multiple images into one multi-page PDF. Image order follows the upload order.")
    files = upload_many("Choose image file(s)", IMAGE_TYPES, "images_to_pdf_files")
    if files:
        run_single("Convert images to one PDF", "images_pdf_result",
                   lambda: images_to_pdf([(f.name, f.getvalue()) for f in files]),
                   "images.pdf", "application/pdf")

elif tool == "Documents to PDF":
    st.header("Documents to PDF")
    st.write("Convert Office documents, spreadsheets, presentations, web pages, text files, data files, source code, and notebooks to PDF in one batch.")
    st.caption("Office/RTF/HTML files use LibreOffice. Text, code, notebook, and structured-data files are rendered as readable text PDFs.")
    files = upload_many("Choose document file(s)", DOCUMENT_TO_PDF_TYPES, "documents_pdf_files")
    run_batch(files, "documents_pdf_result", "Convert all documents to PDF",
              lambda name, data: document_to_pdf(data, name), "_converted.pdf")

elif tool == "Documents to Images":
    st.header("Documents to Images")
    st.write("Convert PDFs and supported documents into page images. Each input produces a folder-like set of PNG/JPG files inside the batch ZIP.")
    files = upload_many("Choose PDF or document file(s)", DOCUMENT_TO_IMAGE_TYPES, "documents_images_files")
    dpi = st.slider("Image resolution (DPI)", 72, 400, 150, step=25, key="documents_images_dpi")
    image_format = st.selectbox("Image format", ["PNG", "JPG"], key="documents_images_format")
    def document_images_one(name, data):
        pdf_data = data if Path(name).suffix.lower() == ".pdf" else document_to_pdf(data, name)
        return pdf_to_images_zip(pdf_data, safe_stem(name), int(dpi), image_format)
    run_batch(files, "documents_images_result", "Convert documents to images", document_images_one,
              "_images.zip", "application/zip", archive_name="document_images.zip")

elif tool == "Office to PDF":
    st.header("Office / Document to PDF")
    st.write("Batch-convert Word, Excel, PowerPoint, OpenDocument, RTF, and HTML files to PDF using LibreOffice. Use Documents to PDF for mixed Office, text, code, notebook, and data files.")
    files = upload_many("Choose Office/document file(s)", OFFICE_TYPES, "office_pdf_files")
    run_batch(files, "office_pdf_result", "Convert files to PDF", lambda name, data: office_to_pdf(data, name), " .pdf".strip())

elif tool == "Text to PDF":
    st.header("Text / Markdown / Data to PDF")
    st.write("Convert text-based files to PDF. Markdown is rendered as plain text, not as a GitHub-style document.")
    files = upload_many("Choose text or data file(s)", TEXT_TYPES, "text_pdf_files")
    def text_pdf_one(name, data):
        text, _, _ = extract_document_text(name, data)
        return text_to_pdf(text)
    run_batch(files, "text_pdf_result", "Convert files to PDF", text_pdf_one, " .pdf".strip())

elif tool == "CSV to Excel":
    st.header("CSV to Excel")
    files = upload_many("Choose CSV file(s)", ["csv"], "csv_xlsx_files")
    run_batch(files, "csv_xlsx_result", "Convert CSV file(s) to Excel", lambda name, data: csv_to_xlsx(data), " .xlsx".strip())

elif tool == "Excel to CSV":
    st.header("Excel to CSV")
    files = upload_many("Choose Excel workbook(s)", ["xlsx", "xls"], "excel_csv_files")
    run_batch(files, "excel_csv_result", "Export workbook sheets to CSV", lambda name, data: excel_sheets_to_csv_zip(data, name), "_csv_sheets.zip", "application/zip", archive_name="excel_sheets_csv.zip")

elif tool == "JSON to CSV":
    st.header("JSON to CSV")
    st.write("Convert JSON arrays or objects into flat CSV tables. Nested object fields are expanded into dotted column names.")
    files = upload_many("Choose JSON file(s)", ["json"], "json_csv_files")
    run_batch(files, "json_csv_result", "Convert JSON files to CSV",
              lambda name, data: json_to_csv(data), "_converted.csv", "text/csv")

elif tool == "XML to CSV":
    st.header("XML to CSV")
    st.write("Convert XML files containing repeated record elements into CSV tables.")
    files = upload_many("Choose XML file(s)", ["xml"], "xml_csv_files")
    run_batch(files, "xml_csv_result", "Convert XML files to CSV",
              lambda name, data: xml_to_csv(data), "_converted.csv", "text/csv")

elif tool == "Notebook to Python":
    st.header("Jupyter Notebook to Python")
    st.write("Export code cells from one or many .ipynb files to .py files. Markdown cells are preserved as Python comments.")
    files = upload_many("Choose notebook file(s)", ["ipynb"], "notebook_python_files")
    run_batch(files, "notebook_python_result", "Export notebooks to Python",
              lambda name, data: notebook_to_python(data), "_exported.py", "text/x-python")

elif tool == "Documents to Text":
    st.header("Documents to Text")
    st.write("Extract readable text from every supported document type, including PDF, DOCX, XLSX/XLS, PPTX, CSV, HTML, RTF, JSON, XML, YAML, notebooks, source code, and plain text.")
    files = upload_many("Choose document file(s)", SUPPORTED_DOCUMENT_EXTENSIONS, "documents_to_text_files")
    def text_extract_one(name, data):
        text, _, _ = extract_document_text(name, data)
        return text.encode("utf-8-sig")
    run_batch(files, "documents_text_result", "Extract text from all files", text_extract_one, " .txt".strip(), "text/plain")


# -----------------------------------------------------------------------------
# Edit PDF
# -----------------------------------------------------------------------------

elif tool == "Add Watermark":
    st.header("Add Watermark")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "watermark_files")
    text_value = st.text_input("Watermark text", value="CONFIDENTIAL")
    opacity = st.slider("Opacity", 0.02, 1.0, 0.18, 0.02)
    font_size = st.slider("Font size", 12, 100, 46)
    angle = st.slider("Angle", -90, 90, 45)
    run_batch(files, "watermark_result", "Apply watermark to PDF(s)",
              lambda name, data: add_text_watermark(data, text_value, opacity, font_size, angle), "_watermarked.pdf")

elif tool == "Add Signature / Image Stamp":
    st.header("Add Signature / Image Stamp")
    st.warning("This places an image on the PDF. It is not a certificate-backed digital signature.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "stamp_pdf_files")
    signature = upload_one("Upload signature or image", ["png", "jpg", "jpeg"], "signature_image")
    position = st.selectbox("Position", ["Bottom right", "Bottom left", "Top right", "Top left", "Center"])
    width_percent = st.slider("Image width relative to page (%)", 2, 60, 18)
    if signature:
        run_batch(files, "stamp_result", "Apply image stamp to PDF(s)",
                  lambda name, data: add_image_stamp(data, signature.getvalue(), width_percent, position), "_stamped.pdf")

elif tool == "Add Page Numbers":
    st.header("Add Page Numbers")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "page_number_files")
    start_number = st.number_input("Starting number", min_value=0, value=1, step=1)
    position = st.selectbox("Position", ["Bottom center", "Bottom left", "Bottom right", "Top center"])
    prefix = st.text_input("Prefix", placeholder="Page ")
    suffix = st.text_input("Suffix", placeholder=" / 20")
    font_size = st.slider("Font size", 6, 24, 10)
    run_batch(files, "page_number_result", "Add page numbers to PDF(s)",
              lambda name, data: add_page_numbers(data, int(start_number), position, prefix, suffix, int(font_size)), "_numbered.pdf")

elif tool == "Crop PDF":
    st.header("Crop PDF")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "crop_files")
    a, b = st.columns(2)
    c, d = st.columns(2)
    left = a.number_input("Left margin (%)", 0.0, 44.0, 0.0, 1.0)
    right = b.number_input("Right margin (%)", 0.0, 44.0, 0.0, 1.0)
    top = c.number_input("Top margin (%)", 0.0, 44.0, 0.0, 1.0)
    bottom = d.number_input("Bottom margin (%)", 0.0, 44.0, 0.0, 1.0)
    run_batch(files, "crop_result", "Crop PDF(s)", lambda name, data: crop_pdf(data, left, right, top, bottom), "_cropped.pdf")

elif tool == "Redact Text":
    st.header("Redact Text")
    st.warning("Redaction permanently removes matching selectable text. Text inside scanned images is not redacted without OCR. Review output before sharing.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "redact_files")
    terms_text = st.text_area("Words or phrases to redact (one per line)", height=120)
    terms = [line.strip() for line in terms_text.splitlines() if line.strip()]
    run_batch(files, "redact_result", "Redact matching text in PDF(s)", lambda name, data: redact_text(data, terms), "_redacted.pdf")

elif tool == "Edit Metadata":
    st.header("Edit PDF Metadata")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "metadata_files")
    title_value = st.text_input("Title")
    author = st.text_input("Author")
    subject = st.text_input("Subject")
    keywords = st.text_input("Keywords")
    creator = st.text_input("Creator")
    remove_existing = st.checkbox("Remove existing metadata before applying these values")
    metadata = {"Title": title_value, "Author": author, "Subject": subject, "Keywords": keywords, "Creator": creator}
    run_batch(files, "metadata_result", "Save metadata to PDF(s)", lambda name, data: update_pdf_metadata(data, metadata, remove_existing), "_metadata.pdf")

elif tool == "Extract Images":
    st.header("Extract Images from PDF")
    st.write("Extract embedded raster images from each PDF and package them in a ZIP archive.")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "extract_images_files")
    run_batch(files, "extract_images_result", "Extract images from PDF(s)", lambda name, data: extract_pdf_images_zip(data, safe_stem(name)), "_images.zip", "application/zip", archive_name="extracted_pdf_images.zip")


# -----------------------------------------------------------------------------
# Security
# -----------------------------------------------------------------------------

elif tool == "Protect PDF":
    st.header("Protect PDF")
    files = upload_many("Choose PDF file(s)", PDF_TYPES, "protect_files")
    password = st.text_input("New password", type="password", key="protect_password")
    confirm = st.text_input("Confirm password", type="password", key="protect_confirm")
    if files and st.button("Protect all PDFs", type="primary", use_container_width=True, key="run_protect_batch"):
        if not password:
            st.error("Enter a password.")
        elif password != confirm:
            st.error("The passwords do not match.")
        else:
            outputs, errors = [], []
            for file in files:
                try:
                    outputs.append((f"{safe_stem(file.name)}_protected.pdf", protect_pdf(file.getvalue(), password)))
                except Exception as exc:
                    errors.append({"File": file.name, "Error": str(exc)})
            if outputs:
                buffer = io.BytesIO()
                if len(outputs) == 1 and not errors:
                    save_result("protect_result", outputs[0][1], outputs[0][0], "application/pdf")
                else:
                    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                        for name, payload in outputs:
                            archive.writestr(name, payload)
                        if errors:
                            archive.writestr("batch_errors.csv", pd.DataFrame(errors).to_csv(index=False).encode("utf-8-sig"))
                    save_result("protect_result", buffer.getvalue(), "protected_pdfs.zip", "application/zip")
                st.success(f"Protected {len(outputs)} of {len(files)} PDF(s).")
            if errors:
                st.dataframe(errors, use_container_width=True, hide_index=True)
    show_result("protect_result")

elif tool == "Unlock PDF":
    st.header("Unlock PDF")
    st.write("Remove encryption only when you know the password and are authorized to modify the documents.")
    files = upload_many("Choose password-protected PDF file(s)", PDF_TYPES, "unlock_files")
    password = st.text_input("Current password", type="password", key="unlock_password")
    run_batch(files, "unlock_result", "Unlock PDF(s)", lambda name, data: unlock_pdf(data, password), "_unlocked.pdf")


# -----------------------------------------------------------------------------
# OCR
# -----------------------------------------------------------------------------

elif tool == "OCR PDF to Text":
    st.header("OCR PDF to Text")
    st.write("Recognize text from scanned PDF pages. Tesseract and the selected language data must be installed on the machine running this app.")
    files = upload_many("Choose scanned PDF file(s)", PDF_TYPES, "ocr_files")
    language = st.selectbox("OCR language", ["eng", "ind", "eng+ind"], index=0)
    dpi = st.slider("OCR resolution", 120, 350, 200, step=25)
    run_batch(files, "ocr_result", "Run OCR on PDF(s)", lambda name, data: ocr_pdf_to_text(data, language, int(dpi)).encode("utf-8-sig"), "_ocr.txt", "text/plain")
    st.caption("This exports recognized text as TXT. It does not yet create a searchable PDF with an OCR text layer.")


# -----------------------------------------------------------------------------
# AI Content Checker - restores broad format support and multi-file processing
# -----------------------------------------------------------------------------

elif tool == "AI Content Checker":
    st.header("AI Content Checker")
    st.warning(
        "This tool estimates AI-writing signals; it cannot prove who wrote a document. "
        "False positives and false negatives are possible, especially for short, edited, translated, or mixed text."
    )
    st.write("Upload multiple documents in supported formats. Each document is extracted and analyzed separately.")
    st.caption("Supported: PDF, DOCX, XLSX, XLS, CSV, PPTX, TXT, Markdown, HTML, RTF, JSON, XML, YAML, Python, notebooks, SQL, JavaScript, TypeScript, and more.")
    files = upload_many("Upload document file(s)", SUPPORTED_DOCUMENT_EXTENSIONS, "ai_document_files")

    if files and st.button("Analyze all documents", type="primary", use_container_width=True, key="ai_check_batch_run"):
        try:
            detector = load_detector()
        except Exception as exc:
            st.error(f"Could not load detector.py or its model: {exc}")
            detector = None

        if detector is not None:
            segment_rows = []
            document_rows = []
            failures = []
            progress = st.progress(0)
            status = st.empty()
            for file_index, file in enumerate(files, start=1):
                status.write(f"Extracting and analyzing {file_index} of {len(files)}: {file.name}")
                try:
                    extracted, unit_count, unit_label = extract_document_text(file.name, file.getvalue())
                    if len(extracted.strip()) < 300:
                        raise ValueError("At least 300 extracted characters are required for analysis.")
                    chunks = split_text(extracted)
                    file_segment_rows = []
                    total_chars = 0
                    weighted_ai = 0.0
                    weighted_human = 0.0
                    for segment_index, chunk in enumerate(chunks, start=1):
                        prediction = detector.predict(chunk)
                        ai_score = round(float(prediction["ai_score"]) * 100, 1)
                        human_score = round(float(prediction["human_score"]) * 100, 1)
                        segment_rows.append({
                            "File": file.name,
                            "Segment": segment_index,
                            "AI score (%)": ai_score,
                            "Human score (%)": human_score,
                            "Characters": len(chunk),
                            "Text": chunk,
                        })
                        file_segment_rows.append({"Segment": segment_index, "AI score (%)": ai_score, "Human score (%)": human_score})
                        total_chars += len(chunk)
                        weighted_ai += ai_score * len(chunk)
                        weighted_human += human_score * len(chunk)
                    document_rows.append({
                        "File": file.name,
                        "Extracted characters": len(extracted),
                        "Source units": f"{unit_count} {unit_label}",
                        "Segments": len(chunks),
                        "Average AI signal (%)": round(weighted_ai / total_chars, 1),
                        "Average human signal (%)": round(weighted_human / total_chars, 1),
                    })
                except Exception as exc:
                    failures.append({"File": file.name, "Error": str(exc)})
                progress.progress(file_index / len(files))
            status.empty()
            progress.empty()

            if document_rows:
                st.subheader("Document-level results")
                st.dataframe(document_rows, use_container_width=True, hide_index=True)
                st.subheader("Overall batch summary")
                total_chars = sum(row["Extracted characters"] for row in document_rows)
                overall_ai = sum(row["Average AI signal (%)"] * row["Extracted characters"] for row in document_rows) / total_chars
                overall_human = sum(row["Average human signal (%)"] * row["Extracted characters"] for row in document_rows) / total_chars
                a, b, c = st.columns(3)
                a.metric("Average AI signal", f"{overall_ai:.1f}%")
                b.metric("Average human signal", f"{overall_human:.1f}%")
                c.metric("Analyzed documents", len(document_rows))
                st.caption("Scores are character-weighted averages of model outputs, not calibrated probabilities of authorship.")
                st.subheader("Segment-level results")
                segment_df = pd.DataFrame(segment_rows)
                st.dataframe(segment_df.drop(columns=["Text"]), use_container_width=True, hide_index=True)
                csv_data = segment_df.to_csv(index=False).encode("utf-8-sig")
                st.download_button("Download segment report (CSV)", csv_data, "ai_detection_batch_report.csv", "text/csv", use_container_width=True)
            if failures:
                st.subheader("Files that could not be analyzed")
                st.dataframe(failures, use_container_width=True, hide_index=True)
                error_csv = pd.DataFrame(failures).to_csv(index=False).encode("utf-8-sig")
                st.download_button("Download extraction error report (CSV)", error_csv, "ai_detection_errors.csv", "text/csv", use_container_width=True)


st.divider()
st.caption("PDF Toolkit · Streamlit · Local-first processing · Independent project, not affiliated with iLovePDF")
