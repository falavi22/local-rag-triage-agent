from pathlib import Path
import pymupdf

# Location of PDF documents
DOCUMENTS_DIR = Path(__file__).resolve().parent.parent / "documents"


# Extract text from a PDF
def extract_pdf_text(pdf_path):
    with pymupdf.open(pdf_path) as pdf:
        text = ""
        for page in pdf:
            text += page.get_text()
        return text


# Process all PDFs only when this file runs directly
if __name__ == "__main__":
    for pdf_path in sorted(DOCUMENTS_DIR.glob("*.pdf")):
        text = extract_pdf_text(pdf_path)

        print(f"\nFile: {pdf_path.name}")
        print(text[:500])
