from __future__ import annotations

from pathlib import Path

import streamlit as st

from pdf_engine import (
    add_image_stamp, add_page_numbers, add_text_watermark, compress_pdf, crop_pdf,
    extract_pages_to_zip, extract_pdf_images_zip, find_ghostscript,
    get_pdf_info, images_to_pdf, merge_pdfs, office_to_pdf, ocr_pdf_to_text, parse_page_order, redact_text,
    parse_page_ranges, parse_page_selection, pdf_to_images_zip,
    pdf_to_text, protect_pdf, remove_pages, repair_pdf, reorder_pdf,
    rotate_pdf, split_pdf_to_zip, text_to_pdf, unlock_pdf, update_pdf_metadata,
)

st.set_page_config(page_title="PDF Toolkit", page_icon="📄", layout="wide")

st.markdown("""
<style>
.block-container {padding-top: 2rem; padding-bottom: 3rem; max-width: 1400px;}
[data-testid="stSidebar"] {border-right: 1px solid rgba(128,128,128,.18);}
.tool-card {padding: 1rem 1.1rem; border: 1px solid rgba(128,128,128,.25); border-radius: 12px;}
.small-note {font-size: .86rem; opacity: .78;}
</style>
""", unsafe_allow_html=True)

st.title("PDF Toolkit")
st.caption("A local PDF workspace for organizing, converting, optimizing, editing, and securing documents.")

TOOLS = {
    "Organize PDF": ["Merge PDF", "Split PDF", "Organize PDF", "Remove Pages", "Extract Pages", "Rotate PDF"],
    "Optimize PDF": ["Compress PDF", "Repair PDF", "PDF Information"],
    "Convert PDF": ["PDF to Word", "PDF to Images", "PDF to Text", "Images to PDF", "Office to PDF", "Text to PDF"],
    "Edit PDF": ["Add Watermark", "Add Signature / Image Stamp", "Add Page Numbers", "Crop PDF", "Redact Text", "Edit Metadata", "Extract Images"],
    "Protect PDF": ["Protect PDF", "Unlock PDF"],
    "OCR": ["OCR PDF to Text"],
    "AI Checker": ["AI Content Checker"],
}

with st.sidebar:
    st.title("Workspace")
    section = st.radio("Category", list(TOOLS), label_visibility="collapsed")
    tool = st.selectbox("Choose a tool", TOOLS[section], label_visibility="collapsed")
    st.divider()
    st.caption("Files are processed by this Python application. If deployed on a server, uploaded files are processed on that server.")


def uploaded_pdf(label: str, key: str):
    file = st.file_uploader(label, type=["pdf"], key=key)
    if file:
        st.caption(f"{file.name} · {file.size / 1024:,.1f} KB")
    return file


def download(data: bytes, filename: str, mime: str = "application/octet-stream", label: str | None = None):
    st.download_button(label or f"Download {filename}", data=data, file_name=filename, mime=mime,
                       use_container_width=True, key=f"download_{filename}_{len(data)}")


def run_action(button_label: str, key: str, callback, filename: str, mime: str = "application/pdf"):
    if st.button(button_label, type="primary", use_container_width=True, key=key):
        try:
            with st.spinner("Processing document..."):
                result = callback()
            st.success("Done. Your output is ready.")
            download(result, filename, mime)
        except Exception as exc:
            st.error(str(exc))



# -----------------------------------------------------------------------------
# Organize PDF
# -----------------------------------------------------------------------------
if tool == "Merge PDF":
    st.header("Merge PDF")
    st.write("Combine multiple PDF files into a single document. The upload order determines the final page order.")
    files = st.file_uploader("Select at least two PDF files", type=["pdf"], accept_multiple_files=True, key="merge_files")
    if files:
        for index, item in enumerate(files, start=1):
            st.write(f"{index}. {item.name}")
        run_action("Merge PDFs", "merge_run", lambda: merge_pdfs([(f.name, f.getvalue()) for f in files]),
                   "merged_document.pdf", "application/pdf")

elif tool == "Split PDF":
    st.header("Split PDF")
    st.write("Split a document into individual pages or custom page ranges. The result is downloaded as a ZIP file.")
    file = uploaded_pdf("Choose a PDF", "split_file")
    if file:
        data = file.getvalue()
        info = get_pdf_info(data)
        st.info(f"This document contains {info['pages']} pages.")
        mode = st.radio("Split method", ["Every page into a separate PDF", "Custom page ranges", "Fixed page intervals"], horizontal=True)
        ranges_text = ""
        interval = 1
        if mode == "Custom page ranges":
            ranges_text = st.text_input("Page ranges", placeholder="1-3, 4, 8-10", key="split_ranges")
        elif mode == "Fixed page intervals":
            interval = st.number_input("Pages per output file", min_value=1, max_value=info["pages"], value=min(5, info["pages"]), step=1)
        def split_callback():
            if mode == "Every page into a separate PDF":
                ranges = [(n, n) for n in range(1, info["pages"] + 1)]
            elif mode == "Custom page ranges":
                ranges = parse_page_ranges(ranges_text, info["pages"])
            else:
                ranges = [(start, min(start + int(interval) - 1, info["pages"]))
                          for start in range(1, info["pages"] + 1, int(interval))]
            return split_pdf_to_zip(data, ranges, Path(file.name).stem)
        run_action("Split PDF", "split_run", split_callback, f"{Path(file.name).stem}_split.zip", "application/zip")

elif tool == "Organize PDF":
    st.header("Organize PDF")
    st.write("Reorder pages by entering the complete new sequence. You can also omit pages to remove them.")
    file = uploaded_pdf("Choose a PDF", "organize_file")
    if file:
        data = file.getvalue()
        info = get_pdf_info(data)
        st.info(f"Page count: {info['pages']}. Use every page number you want to keep, in the order you want them to appear.")
        st.caption("Example: 3, 1, 2, 4-6. Repeating a page number duplicates that page.")
        order_text = st.text_input("New page order", placeholder=f"1-{info['pages']}", key="organize_order")
        def organize_callback():
            order = parse_page_order(order_text or f"1-{info['pages']}", info["pages"])
            return reorder_pdf(data, order)
        run_action("Apply page order", "organize_run", organize_callback,
                   f"{Path(file.name).stem}_organized.pdf", "application/pdf")
        st.caption("This tool preserves selected pages and their sequence. Use Remove Pages for a dedicated deletion workflow.")

elif tool == "Remove Pages":
    st.header("Remove Pages")
    file = uploaded_pdf("Choose a PDF", "remove_file")
    if file:
        data = file.getvalue()
        count = get_pdf_info(data)["pages"]
        st.info(f"This document contains {count} pages.")
        selection = st.text_input("Pages to remove", placeholder="2, 4-6", key="remove_selection")
        run_action("Remove selected pages", "remove_run",
                   lambda: remove_pages(data, parse_page_selection(selection, count)),
                   f"{Path(file.name).stem}_pages_removed.pdf", "application/pdf")

elif tool == "Extract Pages":
    st.header("Extract Pages")
    st.write("Export selected pages as separate PDF files in one ZIP archive.")
    file = uploaded_pdf("Choose a PDF", "extract_file")
    if file:
        data = file.getvalue()
        count = get_pdf_info(data)["pages"]
        selection = st.text_input("Pages to extract", placeholder="1, 3-5, 8", key="extract_selection")
        run_action("Extract pages", "extract_run",
                   lambda: extract_pages_to_zip(data, parse_page_selection(selection, count), Path(file.name).stem),
                   f"{Path(file.name).stem}_extracted_pages.zip", "application/zip")

elif tool == "Rotate PDF":
    st.header("Rotate PDF")
    file = uploaded_pdf("Choose a PDF", "rotate_file")
    if file:
        data = file.getvalue()
        count = get_pdf_info(data)["pages"]
        target = st.radio("Pages to rotate", ["All pages", "Selected pages"], horizontal=True)
        selection = st.text_input("Selected pages", placeholder="1, 3-5", disabled=target == "All pages", key="rotate_selection")
        angle = st.selectbox("Clockwise rotation", [90, 180, 270])
        def rotate_callback():
            pages = parse_page_selection(selection, count) if target == "Selected pages" else list(range(count))
            return rotate_pdf(data, pages, int(angle))
        run_action("Rotate PDF", "rotate_run", rotate_callback,
                   f"{Path(file.name).stem}_rotated.pdf", "application/pdf")

# -----------------------------------------------------------------------------
# Optimize PDF
# -----------------------------------------------------------------------------
elif tool == "Compress PDF":
    st.header("Compress PDF")
    st.write("Reduce file size. Lossless optimization avoids intentional image downsampling; Ghostscript presets may reduce image quality.")
    file = uploaded_pdf("Choose a PDF", "compress_file")
    methods = ["Lossless optimization (pikepdf)"]
    if find_ghostscript():
        methods += ["Smallest file (lower image quality)", "Balanced compression", "Higher quality (less compression)"]
    else:
        st.info("Ghostscript was not found. Install it to enable stronger compression presets.")
    method = st.selectbox("Compression level", methods)
    if file:
        original = file.getvalue()
        if st.button("Compress PDF", type="primary", use_container_width=True, key="compress_run"):
            try:
                with st.spinner("Optimizing PDF..."):
                    result = compress_pdf(original, method)
                reduction = (1 - len(result) / len(original)) * 100 if original else 0
                c1, c2, c3 = st.columns(3)
                c1.metric("Original", f"{len(original) / 1024:,.1f} KB")
                c2.metric("Compressed", f"{len(result) / 1024:,.1f} KB")
                c3.metric("Size change", f"{reduction:+.1f}%")
                if reduction < 0:
                    st.warning("The output is larger than the original. This can happen when the source was already optimized.")
                download(result, f"{Path(file.name).stem}_compressed.pdf", "application/pdf")
            except Exception as exc:
                st.error(str(exc))

elif tool == "Repair PDF":
    st.header("Repair PDF")
    st.write("Attempts to read and rewrite a PDF structure. This may fix some minor structural issues, but it cannot recover every damaged file.")
    file = uploaded_pdf("Choose a PDF", "repair_file")
    if file:
        run_action("Attempt repair", "repair_run", lambda: repair_pdf(file.getvalue()),
                   f"{Path(file.name).stem}_repaired.pdf", "application/pdf")

elif tool == "PDF Information":
    st.header("PDF Information")
    file = uploaded_pdf("Choose a PDF", "info_file")
    if file:
        try:
            info = get_pdf_info(file.getvalue())
            a, b, c = st.columns(3)
            a.metric("Pages", info["pages"])
            b.metric("File size", f"{info['file_size'] / 1024:,.1f} KB")
            c.metric("Encrypted", "Yes" if info["encrypted"] else "No")
            st.subheader("Metadata")
            st.json(info["metadata"])
            st.subheader("Page dimensions")
            st.dataframe([{"Page": i + 1, **size} for i, size in enumerate(info["page_sizes"])],
                         use_container_width=True, hide_index=True)
        except Exception as exc:
            st.error(str(exc))

# -----------------------------------------------------------------------------
# Convert PDF
# -----------------------------------------------------------------------------
elif tool == "PDF to Word":
    st.header("PDF to Word")
    st.write("Converts a PDF into an editable DOCX file. Complex layouts, columns, tables, and scanned pages may not convert perfectly.")
    file = uploaded_pdf("Choose a PDF", "pdf_word_file")
    if file:
        if st.button("Convert to Word", type="primary", use_container_width=True, key="pdf_word_run"):
            try:
                from pdf2docx import Converter
                with st.spinner("Converting PDF to DOCX..."):
                    import tempfile
                    with tempfile.TemporaryDirectory() as folder:
                        source = Path(folder) / "source.pdf"
                        target = Path(folder) / "converted.docx"
                        source.write_bytes(file.getvalue())
                        converter = Converter(str(source))
                        try:
                            converter.convert(str(target))
                        finally:
                            converter.close()
                        result = target.read_bytes()
                download(result, f"{Path(file.name).stem}.docx",
                         "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            except ImportError:
                st.error("Install pdf2docx: pip install pdf2docx")
            except Exception as exc:
                st.error(f"Conversion failed: {exc}")

elif tool == "PDF to Images":
    st.header("PDF to Images")
    file = uploaded_pdf("Choose a PDF", "pdf_images_file")
    dpi = st.slider("Image resolution (DPI)", 72, 300, 150, step=12)
    image_format = st.selectbox("Image format", ["PNG", "JPG"])
    if file:
        run_action("Convert pages to images", "pdf_images_run",
                   lambda: pdf_to_images_zip(file.getvalue(), Path(file.name).stem, int(dpi), image_format),
                   f"{Path(file.name).stem}_images.zip", "application/zip")

elif tool == "PDF to Text":
    st.header("PDF to Text")
    file = uploaded_pdf("Choose a PDF", "pdf_text_file")
    if file:
        if st.button("Extract text", type="primary", use_container_width=True, key="pdf_text_run"):
            try:
                result = pdf_to_text(file.getvalue())
                st.text_area("Extracted text", result, height=320)
                download(result.encode("utf-8-sig"), f"{Path(file.name).stem}.txt", "text/plain")
            except Exception as exc:
                st.error(str(exc))

elif tool == "Images to PDF":
    st.header("Images to PDF")
    st.write("Combine JPG, JPEG, and PNG images into a single PDF. Upload order determines page order.")
    files = st.file_uploader("Select images", type=["png", "jpg", "jpeg"], accept_multiple_files=True, key="images_to_pdf_files")
    if files:
        for i, f in enumerate(files, start=1):
            st.write(f"{i}. {f.name}")
        run_action("Create PDF", "images_pdf_run", lambda: images_to_pdf([(f.name, f.getvalue()) for f in files]),
                   "images_combined.pdf", "application/pdf")

elif tool == "Office to PDF":
    st.header("Office to PDF")
    st.write("Convert Word, Excel, and PowerPoint documents to PDF using LibreOffice.")
    file = st.file_uploader("Choose an Office document", type=["doc", "docx", "xls", "xlsx", "ppt", "pptx", "odt", "ods", "odp"], key="office_pdf_file")
    if file:
        run_action("Convert to PDF", "office_pdf_run", lambda: office_to_pdf(file.getvalue(), file.name),
                   f"{Path(file.name).stem}.pdf", "application/pdf")

elif tool == "Text to PDF":
    st.header("Text to PDF")
    source = st.radio("Text source", ["Upload a file", "Paste text"], horizontal=True)
    text_value = ""
    filename = "document"
    if source == "Upload a file":
        file = st.file_uploader("Choose TXT or Markdown", type=["txt", "md", "markdown"], key="text_pdf_file")
        if file:
            text_value = file.getvalue().decode("utf-8-sig", errors="replace")
            filename = Path(file.name).stem
    else:
        text_value = st.text_area("Paste your text", height=240, key="text_pdf_input")
    if text_value.strip():
        run_action("Create PDF", "text_pdf_run", lambda: text_to_pdf(text_value),
                   f"{filename}.pdf", "application/pdf")

# -----------------------------------------------------------------------------
# Edit PDF
# -----------------------------------------------------------------------------
elif tool == "Add Watermark":
    st.header("Add Watermark")
    file = uploaded_pdf("Choose a PDF", "watermark_file")
    if file:
        text = st.text_input("Watermark text", value="CONFIDENTIAL", max_chars=100)
        opacity = st.slider("Opacity", 0.05, 0.80, 0.18, 0.05)
        font_size = st.slider("Font size", 12, 100, 46)
        angle = st.selectbox("Angle", [0, 30, 45, 60, 90], index=2)
        if st.button("Apply watermark", type="primary", use_container_width=True, key="watermark_run"):
            try:
                result = add_text_watermark(file.getvalue(), text, opacity, font_size, angle)
                download(result, f"{Path(file.name).stem}_watermarked.pdf", "application/pdf")
            except Exception as exc:
                st.error(str(exc))

elif tool == "Add Signature / Image Stamp":
    st.header("Add Signature / Image Stamp")
    st.write("Place a transparent PNG signature, logo, or other image on every page. This adds a visual mark; it is not a cryptographic digital signature.")
    file = uploaded_pdf("Choose a PDF", "signature_pdf_file")
    signature = st.file_uploader("Upload signature or image (PNG/JPG)", type=["png", "jpg", "jpeg"], key="signature_image_file")
    position = st.selectbox("Position", ["Bottom right", "Bottom left", "Top right", "Top left", "Center"])
    width_percent = st.slider("Image width relative to page", 2, 60, 18)
    if file and signature:
        run_action("Apply image stamp", "signature_stamp_run",
                   lambda: add_image_stamp(file.getvalue(), signature.getvalue(), width_percent, position),
                   f"{Path(file.name).stem}_stamped.pdf", "application/pdf")

elif tool == "Crop PDF":
    st.header("Crop PDF")
    st.write("Crop the visible page area by entering margins as percentages of the current page size.")
    file = uploaded_pdf("Choose a PDF", "crop_pdf_file")
    if file:
        left, right = st.columns(2)
        top, bottom = st.columns(2)
        left_margin = left.number_input("Left margin (%)", 0.0, 44.0, 0.0, 1.0)
        right_margin = right.number_input("Right margin (%)", 0.0, 44.0, 0.0, 1.0)
        top_margin = top.number_input("Top margin (%)", 0.0, 44.0, 0.0, 1.0)
        bottom_margin = bottom.number_input("Bottom margin (%)", 0.0, 44.0, 0.0, 1.0)
        run_action("Crop PDF", "crop_pdf_run",
                   lambda: crop_pdf(file.getvalue(), left_margin, right_margin, top_margin, bottom_margin),
                   f"{Path(file.name).stem}_cropped.pdf", "application/pdf")

elif tool == "Redact Text":
    st.header("Redact Text")
    st.warning("Redaction permanently removes matched selectable text areas from the output. Check the resulting PDF before sharing it. Image-only text requires OCR and is not redacted by this tool.")
    file = uploaded_pdf("Choose a PDF", "redact_pdf_file")
    terms_text = st.text_area("Words or phrases to redact (one per line)", height=120, key="redact_terms")
    if file:
        terms = [line for line in terms_text.splitlines() if line.strip()]
        run_action("Redact matching text", "redact_pdf_run",
                   lambda: redact_text(file.getvalue(), terms),
                   f"{Path(file.name).stem}_redacted.pdf", "application/pdf")

elif tool == "Add Page Numbers":
    st.header("Add Page Numbers")
    file = uploaded_pdf("Choose a PDF", "page_numbers_file")
    if file:
        start = st.number_input("Starting number", min_value=0, value=1, step=1)
        position = st.selectbox("Position", ["Bottom center", "Bottom left", "Bottom right", "Top center"])
        prefix = st.text_input("Prefix", placeholder="Page ")
        suffix = st.text_input("Suffix", placeholder=" / 20")
        size = st.slider("Font size", 6, 24, 10)
        run_action("Add page numbers", "page_numbers_run",
                   lambda: add_page_numbers(file.getvalue(), int(start), position, prefix, suffix, int(size)),
                   f"{Path(file.name).stem}_numbered.pdf", "application/pdf")

elif tool == "Edit Metadata":
    st.header("Edit PDF Metadata")
    file = uploaded_pdf("Choose a PDF", "metadata_file")
    if file:
        try:
            metadata = get_pdf_info(file.getvalue())["metadata"]
            with st.expander("Current metadata"):
                st.json(metadata)
        except Exception as exc:
            st.warning(str(exc))
        title = st.text_input("Title")
        author = st.text_input("Author")
        subject = st.text_input("Subject")
        keywords = st.text_input("Keywords")
        creator = st.text_input("Creator")
        remove_existing = st.checkbox("Remove existing metadata before applying these values")
        values = {"Title": title, "Author": author, "Subject": subject,
                  "Keywords": keywords, "Creator": creator}
        run_action("Save metadata", "metadata_run",
                   lambda: update_pdf_metadata(file.getvalue(), values, remove_existing),
                   f"{Path(file.name).stem}_metadata.pdf", "application/pdf")

elif tool == "Extract Images":
    st.header("Extract Images from PDF")
    st.write("Extract embedded raster images and package them in a ZIP file. Vector artwork and page backgrounds may not be extracted as images.")
    file = uploaded_pdf("Choose a PDF", "extract_images_file")
    if file:
        run_action("Extract images", "extract_images_run",
                   lambda: extract_pdf_images_zip(file.getvalue(), Path(file.name).stem),
                   f"{Path(file.name).stem}_images.zip", "application/zip")

# -----------------------------------------------------------------------------
# Security
# -----------------------------------------------------------------------------
elif tool == "Protect PDF":
    st.header("Protect PDF")
    st.write("Encrypt a PDF with a password. Anyone opening the output will need the password.")
    file = uploaded_pdf("Choose a PDF", "protect_file")
    password = st.text_input("User password", type="password", key="protect_password")
    confirm = st.text_input("Confirm password", type="password", key="protect_confirm")
    if file:
        if st.button("Protect PDF", type="primary", use_container_width=True, key="protect_run"):
            if not password:
                st.error("Enter a password.")
            elif password != confirm:
                st.error("The passwords do not match.")
            else:
                try:
                    result = protect_pdf(file.getvalue(), password)
                    download(result, f"{Path(file.name).stem}_protected.pdf", "application/pdf")
                except Exception as exc:
                    st.error(str(exc))

elif tool == "Unlock PDF":
    st.header("Unlock PDF")
    st.write("Remove password encryption from a PDF when you know its password and are authorized to modify it.")
    file = uploaded_pdf("Choose a password-protected PDF", "unlock_file")
    password = st.text_input("Current password", type="password", key="unlock_password")
    if file:
        run_action("Unlock PDF", "unlock_run", lambda: unlock_pdf(file.getvalue(), password),
                   f"{Path(file.name).stem}_unlocked.pdf", "application/pdf")

# -----------------------------------------------------------------------------
# OCR
# -----------------------------------------------------------------------------
elif tool == "OCR PDF to Text":
    st.header("OCR PDF to Text")
    st.write("Recognize text in scanned pages and export it as a TXT file. This requires the Tesseract application and language data on your computer/server.")
    file = uploaded_pdf("Choose a scanned or image-based PDF", "ocr_file")
    language = st.selectbox("OCR language", ["eng", "ind", "eng+ind"], index=0,
                            help="Install the matching Tesseract language data before choosing Indonesian.")
    dpi = st.slider("OCR resolution", 120, 350, 200, step=25)
    if file:
        if st.button("Run OCR", type="primary", use_container_width=True, key="ocr_run"):
            try:
                with st.spinner("Recognizing text on each page..."):
                    text_result = ocr_pdf_to_text(file.getvalue(), language, int(dpi))
                st.text_area("OCR result", text_result, height=320)
                download(text_result.encode("utf-8-sig"), f"{Path(file.name).stem}_ocr.txt", "text/plain")
            except Exception as exc:
                st.error(str(exc))

# -----------------------------------------------------------------------------
# AI Checker (optional integration with the user's detector.py)
# -----------------------------------------------------------------------------
elif tool == "AI Content Checker":
    st.header("AI Content Checker")
    st.warning("An AI detector provides an estimate, not proof of authorship. False positives and false negatives are possible.")
    try:
        from detector import AIDetector, DetectorError
    except Exception as exc:
        st.error("The AI checker needs your existing detector.py module. Put detector.py in the same folder as app.py.")
        st.caption(f"Import detail: {exc}")
    else:
        st.write("Upload a text-based document to estimate AI-writing signals. This panel uses the detector module from your existing project.")
        file = st.file_uploader("Choose TXT, Markdown, or PDF", type=["txt", "md", "markdown", "pdf"], key="ai_check_file")
        if file:
            if st.button("Analyze document", type="primary", use_container_width=True, key="ai_check_run"):
                try:
                    payload = file.getvalue()
                    if file.name.lower().endswith(".pdf"):
                        text_value = pdf_to_text(payload)
                    else:
                        text_value = payload.decode("utf-8-sig", errors="replace")
                    text_value = " ".join(text_value.split())
                    if len(text_value) < 300:
                        st.error("At least 300 characters are required for a more meaningful analysis.")
                    else:
                        detector = AIDetector()
                        prediction = detector.predict(text_value[:12000])
                        ai_score = float(prediction["ai_score"]) * 100
                        human_score = float(prediction["human_score"]) * 100
                        c1, c2 = st.columns(2)
                        c1.metric("AI signal", f"{ai_score:.1f}%")
                        c2.metric("Human signal", f"{human_score:.1f}%")
                        st.caption("Scores are model outputs, not calibrated probabilities or evidence of who wrote the text.")
                except (ValueError, DetectorError) as exc:
                    st.error(str(exc))
                except Exception as exc:
                    st.error(f"Analysis failed: {exc}")

st.divider()
st.caption("PDF Toolkit · Streamlit · Local-first processing · Not affiliated with iLovePDF")
