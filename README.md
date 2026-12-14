# AI PDF Checker & PDF Tools

A Streamlit application for checking AI-writing signals in documents and performing common PDF operations.

## Features

### AI PDF Checker

- Extracts text from PDF, DOCX, XLSX, XLS, PPTX, CSV, TXT, Markdown, HTML, RTF, JSON, Jupyter Notebook, and common source-code files.
- Analyzes the extracted text in segments using the existing `AIDetector` class.
- Displays document-level estimates and per-segment scores.
- Exports the segment report to CSV.

Scanned PDFs and image-only documents are not OCR-processed. Excel extraction is limited to 5,000 rows and 100 columns per sheet.

### PDF Tools

- **Compress:** lossless optimization with pikepdf; optional stronger compression with Ghostscript.
- **Merge:** combine multiple PDFs in upload order.
- **Split:** create one PDF per page or split custom page ranges into a ZIP archive.
- **Convert:** PDF to DOCX/PNG/TXT; Word, Excel and PowerPoint to PDF; Excel to CSV; CSV to Excel; and selected text formats to PDF/TXT.

Some conversions require external software:

- LibreOffice is required for Office/HTML/RTF to PDF conversion.
- Ghostscript is required for the stronger PDF compression presets.
- `pdf2docx` is used for PDF to DOCX conversion. Its upstream project is no longer actively maintained, so treat this conversion as best-effort.

## Setup

Keep your existing `detector.py` file in the same folder as `app.py`. It must expose `AIDetector` and `DetectorError`, and `AIDetector.predict(text)` must return `ai_score` and `human_score` values.

```bash
python -m venv .venv
```

Activate the environment, then install dependencies:

```bash
pip install -r requirements.txt
```

Run the app:

```bash
streamlit run app.py
```

## Important limitations

- AI-detection scores are estimates, not proof of authorship or calibrated probabilities.
- Scanned PDFs require OCR, which is not included.
- PDF-to-DOCX conversion may not perfectly retain the original layout.
- Lossless PDF optimization may not reduce a file that is already optimized. Ghostscript can reduce embedded images, but may reduce image quality.
- Markdown-to-PDF currently renders the Markdown source as plain text rather than applying GitHub Markdown styling.
