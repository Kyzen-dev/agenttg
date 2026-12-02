import pytest

from agenttg.docs.extract import DocumentError, extract_text, split_chunks


def test_extract_txt(tmp_path):
    path = tmp_path / "note.txt"
    path.write_text("فصل اول\n_inline content_\nفصل دوم", encoding="utf-8")
    pages = extract_text(path)
    assert pages == [(1, "فصل اول\n_inline content_\nفصل دوم")]


def test_split_chunks_keeps_content():
    text = "جملهٔ " * 500
    chunks = split_chunks(text, size=100)
    assert len(chunks) > 1
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


def test_reject_unsupported(tmp_path):
    path = tmp_path / "x.bin"
    path.write_bytes(b"abc")
    with pytest.raises(DocumentError):
        extract_text(path)
