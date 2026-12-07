from io import BytesIO

from docx import Document as DocxDocument

# DoS guard: docx is a zip container; paragraph count is attacker-controlled.
MAX_DOCX_PARAGRAPHS = 100_000


async def parse_docx(content: bytes) -> str:
    # Bound the inflate BEFORE python-docx expands the zip into memory.
    from ..service import assert_safe_zip_container

    assert_safe_zip_container(content, label="DOCX")
    doc = DocxDocument(BytesIO(content))
    paragraphs = [p.text for p in doc.paragraphs[:MAX_DOCX_PARAGRAPHS] if p.text.strip()]
    return "\n".join(paragraphs)
