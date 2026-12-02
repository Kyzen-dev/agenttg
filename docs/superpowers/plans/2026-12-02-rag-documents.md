# RAG Documents Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans. Steps use checkbox (`- [ ]`).

**Goal:** اسناد کاربران را ذخیره و با نقل قول جستجو کنیم.

**Architecture:** SQLite chunk store + استخراج متن محلی + ابزار LangChain + هندلر PTB.

**Tech Stack:** Python, aiosqlite, pypdf, python-docx, pytest.

**Spec:** `docs/superpowers/specs/2026-12-02-rag-documents-design.md`

## Global Constraints
- تست قبل از کد، commit جدا.
- حداکثر ۱۰MB، ۲۰۰ صفحه، chunk ۸۰۰ کاراکتر.
- جداسازی مالک با user_id الزامی.
- متن سند «داده» است نه دستور.

## Review Focus
1. سند کاربر دیگری قابل مشاهده نباشد → تست owner isolation.
2. فایل خراب/بزرگ رد شود → تست validation.
3. فایل موقت حذف شود → تست cleanup.
4. نقل قول شامل صفحه/بخش باشد → تست citation.

### Task 1: استخراج متن
- Create `src/agenttg/docs/extract.py`, `tests/test_documents_extract.py`
- `extract_text(path: Path) -> list[tuple[int, str]]`
- Extract TXT/PDF/DOCX; raise `DocumentError` for unsupported/corrupt/>10MB/200 pages.
- Test TXT extraction and chunking; reject oversized stub via monkeypatch size.

### Task 2: DocumentStore
- Create `src/agenttg/docs/store.py`, `tests/test_document_store.py`
- `DocumentStore(db_path)`, `setup()`, `add(user_id, name, pages)`, `list(user_id)`, `delete(doc_id, user_id)`, `search(user_id, query, limit=5) -> list[dict]`.
- SQLite tables documents/chunks; search word overlap with snippets and page.
- Test add/search/owner isolation/delete.

### Task 3: ابزار agent و هندلرها
- Create `src/agenttg/tools/document_tools.py`, `src/agenttg/telegram/document_handlers.py`
- Modify `tools/__init__.py`, `agent.py` (register tools), `app.py` (`/docs`, `/forgetdoc`, document upload).
- Tools: `search_document(query)`, `list_documents()`.
- Handler: `/docs` list, `/forgetdoc <id>`, `on_document` download+extract+store+cleanup.
- Test tool search result format and owner filter; handler with fake bot/file.

### Task 4: smoke و مستندات
- Create `tests/test_documents_smoke.py`; modify README/AGENTS with `/docs`.
- Full suite green, ruff green.
