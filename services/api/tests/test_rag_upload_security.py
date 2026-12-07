"""Upload hardening: content sniffing, zip-bomb caps, extension policy."""
import zipfile
from io import BytesIO

import pytest
from starlette.datastructures import Headers, UploadFile

from app.modules.rag import service


# --- content sniffing -----------------------------------------------------


def test_pdf_must_really_be_a_pdf():
    assert service.sniff_error("pdf", b"%PDF-1.7\n...") is None
    assert service.sniff_error("pdf", b"just some text") is not None


def test_zip_containers_need_the_zip_header():
    assert service.sniff_error("docx", b"PK\x03\x04rest") is None
    assert service.sniff_error("docx", b"%PDF-1.7") is not None
    assert service.sniff_error("xlsx", b"plain text") is not None


def test_text_types_reject_binary_content():
    assert service.sniff_error("txt", b"hello, world") is None
    assert service.sniff_error("md", b"# Title\n\nbody") is None
    # A renamed binary is refused even though .txt is allowed.
    assert service.sniff_error("txt", b"%PDF-1.7") is not None
    assert service.sniff_error("csv", b"MZ\x90\x00") is not None
    assert service.sniff_error("txt", b"text\x00with a nul") is not None


# --- zip-bomb cap ---------------------------------------------------------


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_a_normal_archive_passes():
    service.assert_safe_zip_container(_zip({"a.txt": b"hello"}), label="DOCX")


def test_a_compression_bomb_is_refused_before_parsing():
    bomb = _zip({"bomb.xml": b"\x00" * (2 * 1024 * 1024)})

    with pytest.raises(ValueError, match="compression ratio|above the"):
        service.assert_safe_zip_container(bomb, label="DOCX")


def test_an_expansion_over_the_cap_is_refused(monkeypatch):
    monkeypatch.setattr(service, "MAX_CONTAINER_UNCOMPRESSED_BYTES", 10)
    monkeypatch.setattr(service, "MAX_CONTAINER_RATIO", 10_000)

    with pytest.raises(ValueError, match="above the"):
        service.assert_safe_zip_container(_zip({"a.txt": b"x" * 100}), label="XLSX")


def test_a_broken_archive_is_a_user_error():
    with pytest.raises(ValueError, match="not a valid"):
        service.assert_safe_zip_container(b"not a zip", label="DOCX")


# --- extension policy -----------------------------------------------------


@pytest.mark.asyncio
async def test_sql_is_no_longer_accepted(db, user_id):
    """It was only ever parsed as text; accepting it implied execution."""
    from app.modules.users.models import User

    user = await db.get(User, user_id)
    file = UploadFile(
        file=BytesIO(b"INSERT INTO t (a) VALUES (1);"),
        filename="dump.sql",
        headers=Headers({}),
    )

    with pytest.raises(ValueError, match="Unsupported file type"):
        await service.upload_document("bank-1", file, user, db)


@pytest.mark.asyncio
async def test_a_renamed_file_is_rejected_before_storage(db, user_id):
    from app.modules.users.models import User

    user = await db.get(User, user_id)
    file = UploadFile(
        file=BytesIO(b"%PDF-1.7 not text at all"),
        filename="notes.txt",
        headers=Headers({}),
    )

    with pytest.raises(ValueError, match="File rejected"):
        await service.upload_document("bank-1", file, user, db)
