from agenttg.telegram.inline_handlers import on_inline_query
from tests.test_telegram_handlers import make_deps


class InlineBot:
    def __init__(self):
        self.results = None

    async def answer_inline_query(self, query_id, results, cache_time=0, **kw):
        self.results = results


def _query(text):
    from types import SimpleNamespace

    return SimpleNamespace(id="q", query=text, from_user=SimpleNamespace(id=111))


async def test_inline_always_has_document_upload_path(settings, monkeypatch):
    async def fake(deps, job_id, uid, text):
        deps.user_state[uid]["inline_jobs"][job_id]["result"] = "جواب"

    monkeypatch.setattr("agenttg.telegram.inline_handlers._compute_inline", fake)
    deps = make_deps(settings)
    bot = InlineBot()
    await on_inline_query(deps, _query("سلام"), bot)
    titles = [r.title for r in bot.results]
    assert any("آماده" in t for t in titles)
    assert any("سند" in t for t in titles)
    assert any("ارسال" in t for t in titles)
