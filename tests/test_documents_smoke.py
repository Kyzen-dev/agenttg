from telegram.ext import CommandHandler

from agenttg.main import build_deps
from agenttg.telegram.app import build_application
from agenttg.telegram.document_handlers import on_docs


async def test_documents_wiring(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    settings.db.sqlite_path = tmp_path / "core.db"
    deps = await build_deps(settings)
    assert deps.docs is not None
    app = build_application(settings, deps)
    names = {c for h in app.handlers[0] if isinstance(h, CommandHandler) for c in h.commands}
    assert "docs" in names and "forgetdoc" in names
    text, _ = await on_docs(deps, 111)
    assert "سندی" in text
