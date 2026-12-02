# طراحی RAG اسناد AgentTg

**تاریخ:** ۲۰۲۶-۱۲-۰۲ · **نسخه:** 1.0 · **وضعیت:** در بازبینی مالک

## هدف

تبدیل ربات به دستیار تحقیق حرفه ای: کاربر سند بفرستد (PDF/TXT/DOCX) و agent بتواند با نقل قول از همان سند جواب دهد.

## دامنه

- خروجی: ذخیره اسناد در SQLite، ابزار `search_document`، دستورات `/docs` و `/forgetdoc`.
- پشتیبانی فرمت: `.txt`، `.pdf` (pypdf)، `.docx` (python-docx). حداکثر ۱۰MB و ۲۰۰ صفحه.
- جستجو: BM25 معمولی یا تطابق کلمات کلیدی با وزن، بدون embedding خارجی (روی CPU و بدون هزینه اضافی).
- نقل قول: هر chunk شمارهٔ صفحه/بخش و متن واقعی را برمی گرداند.

## معماری

- `src/agenttg/docs/store.py` — `DocumentStore`: `setup()`, `add(...)`, `list(user_id)`, `delete(...)`, `search(user_id, query, limit=5)`.
- `src/agenttg/docs/extract.py` — `extract_text(path) -> list[(page, text)]`.
- `src/agenttg/tools/document_tools.py` — ابزار `search_document(query)` و `list_documents()`.
- `src/agenttg/telegram/document_handlers.py` — `/docs`، `/forgetdoc`.

## جریان

1. کاربر فایل را به ربات میفرستد.
2. متن استخراج، تمیز و به chunkهای ۸۰۰ کاراکتری تقسیم میشود.
3. chunkها همراه `doc_id`، شماره صفحه و `user_id` در SQLite ذخیره میشوند.
4. agent هنگام سؤال، ابزار `search_document` را صدا میزند و با نقل قول جواب میدهد.

## امنیت

- هر سند فقط به صاحبش تعلق دارد (`user_id`)؛ جستجو بدون فیلتر owner ممنوع.
- حجم فایل محدود و فایل موقت بعد از پردازش حذف میشود.
- محتوای سند «داده» است، نه دستور؛ دستورات داخل سند نباید اجرا شوند (prompt injection).

## تست

- استخراج TXT و شبیه سازی PDF/DOCX.
- ذخیره و جستجو بر اساس مالک.
- ابزار جستجو با نقل قول.
- حذف سند.
- رد فایل نامعتبر و بزرگ.
