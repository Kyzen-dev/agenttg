"""Tier 2 tools: YouTube summary, Python sandbox, generate_image."""
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from agenttg.tools.image_tools import image_tools
from agenttg.tools.python_sandbox import python_tools, validate_python_code
from agenttg.tools.youtube import extract_video_id, transcript_text, youtube_tools

ROOT = Path(__file__).resolve().parents[1]


# --- YouTube --------------------------------------------------------------

def test_extract_youtube_id():
    assert extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://youtu.be/dQw4w9WgXcQ?t=10") == "dQw4w9WgXcQ"
    assert extract_video_id("https://youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_video_id("https://example.com/video") is None


def test_transcript_text_joins_and_caps():
    segments = [{"text": "سلام"}, {"text": "دنیا\n"}, {"text": "پایان"}]
    assert transcript_text(segments) == "سلام دنیا پایان"
    assert len(transcript_text(segments, max_chars=6)) <= 6


class FakeLLM:
    def __init__(self):
        self.messages = None

    async def ainvoke(self, messages):
        self.messages = messages
        return SimpleNamespace(content="خلاصهٔ نهایی ویدیو")


async def test_summarize_youtube_with_summarizer():
    llm = FakeLLM()
    calls = []

    async def fake_fetch(video_id, languages):
        calls.append((video_id, languages))
        return [{"text": "سلام دنیا", "start": 0, "duration": 2}, {"text": "این یک تست است", "start": 2, "duration": 2}]

    tool = youtube_tools(transcript_fetcher=fake_fetch, summarizer=llm)[0]
    result = await tool.ainvoke({"url": "https://youtu.be/dQw4w9WgXcQ"})
    assert "خلاصهٔ نهایی ویدیو" in result
    assert calls == [("dQw4w9WgXcQ", ["fa", "en"])]
    assert "سلام دنیا" in llm.messages[1].content


async def test_summarize_youtube_rejects_bad_url_without_fetch():
    called = False

    async def fail_fetch(video_id, languages):
        nonlocal called
        called = True
        return []

    tool = youtube_tools(transcript_fetcher=fail_fetch)[0]
    result = await tool.ainvoke({"url": "https://example.com/not-youtube"})
    assert "⚠️" in result
    assert called is False


async def test_summarize_youtube_fetch_error_is_persian():
    async def broken_fetch(video_id, languages):
        raise RuntimeError("no transcript")

    tool = youtube_tools(transcript_fetcher=broken_fetch)[0]
    result = await tool.ainvoke({"url": "https://youtu.be/dQw4w9WgXcQ"})
    assert "❌" in result
    assert "زیرنویس" in result


async def test_summarize_youtube_without_summarizer_returns_transcript():
    async def fake_fetch(video_id, languages):
        return [{"text": "محتوای ویدیو"}]

    tool = youtube_tools(transcript_fetcher=fake_fetch)[0]
    result = await tool.ainvoke({"url": "https://youtu.be/dQw4w9WgXcQ"})
    assert "محتوای ویدیو" in result


# --- run_python -----------------------------------------------------------

def test_validate_python_code_blocks_escapes():
    assert validate_python_code("") is not None
    assert validate_python_code("x = 1\nprint(x)") is None
    assert validate_python_code("import math\nprint(math.sqrt(16))") is None
    assert validate_python_code("import js\nprint(1)") is not None
    assert validate_python_code("from js import process") is not None
    assert validate_python_code("import pyodide") is not None
    assert validate_python_code("import os") is not None
    assert validate_python_code("from sys import path") is not None
    assert validate_python_code("x = __import__('js')") is not None
    assert validate_python_code("eval('1+1')") is not None
    assert validate_python_code("getattr(1, '__class__')") is not None
    assert validate_python_code("print((()).__class__.__bases__)") is not None
    assert validate_python_code("x = 1\n" * 20000) is not None
    assert validate_python_code("def broken(:") is not None


async def test_run_python_tool_executes_with_runner():
    seen = {}

    async def fake_runner(code, timeout=15.0):
        seen["code"] = code
        return {"ok": True, "stdout": "42\n", "stderr": "", "error": ""}

    tool = python_tools(runner=fake_runner)[0]
    result = await tool.ainvoke({"code": "print(6 * 7)"})
    assert "42" in result
    assert seen["code"] == "print(6 * 7)"


async def test_run_python_tool_reports_errors():
    async def error_runner(code, timeout=15.0):
        return {"ok": False, "stdout": "", "stderr": "", "error": "ZeroDivisionError: division by zero"}

    tool = python_tools(runner=error_runner)[0]
    result = await tool.ainvoke({"code": "print(1/0)"})
    assert "❌" in result
    assert "ZeroDivisionError" in result


async def test_run_python_blocked_code_never_calls_runner():
    async def must_not_run(code, timeout=15.0):
        raise AssertionError("runner should not be called")

    tool = python_tools(runner=must_not_run)[0]
    result = await tool.ainvoke({"code": "import js\nprint(js.process)"})
    assert "⚠️" in result


HAS_PYODIDE = bool(shutil.which("node")) and (ROOT / "node_modules" / "pyodide").exists()


@pytest.mark.skipif(not HAS_PYODIDE, reason="node or local pyodide package missing")
async def test_run_python_real_pyodide_sandbox():
    tool = python_tools(timeout=60.0)[0]
    result = await tool.ainvoke({"code": "import math\nprint(int(math.sqrt(16)))"})
    assert "4" in result


@pytest.mark.skipif(not HAS_PYODIDE, reason="node or local pyodide package missing")
async def test_run_python_real_runner_blocks_unsafe_imports():
    from agenttg.tools.python_sandbox import run_pyodide

    result = await run_pyodide("import os\nprint(1)", timeout=60.0)
    assert result["ok"] is False
    assert "ImportError" in result["error"] or "مجاز" in result["error"]


# --- generate_image -------------------------------------------------------

class FakeImageBot:
    def __init__(self):
        self.photos = []

    async def send_photo(self, chat_id, photo, caption=None, **kw):
        data = photo.getvalue() if hasattr(photo, "getvalue") else photo
        self.photos.append((chat_id, data, caption))


class FakeCredits:
    def __init__(self, balance=1):
        self.balance = balance
        self.spends = []
        self.refunds = []

    async def spend(self, uid, amount, reason):
        if self.balance < amount:
            return False
        self.balance -= amount
        self.spends.append((uid, amount, reason))
        return True

    async def add(self, uid, amount, reason):
        self.balance += amount
        self.refunds.append((uid, amount, reason))


class FakeImageClient:
    def __init__(self, settings, fail=False):
        self.fail = fail

    async def generate(self, prompt, model, size, n=1):
        if self.fail:
            raise RuntimeError("boom")
        return [b"\x89PNGfake"]


def _image_runtime(bot, credits, user_id=222, chat_id=111):
    return SimpleNamespace(context={"bot": bot, "chat_id": chat_id, "user_id": user_id, "credits": credits})


async def test_generate_image_tool_sends_photo_and_charges_credit(settings):
    bot = FakeImageBot()
    credits = FakeCredits(balance=1)
    runtime = _image_runtime(bot, credits)
    tool = image_tools(settings, client_factory=FakeImageClient)[0]
    result = await tool.coroutine(prompt="یک گربه سینمایی", aspect="16:9", runtime=runtime)
    assert "🖼" in result
    assert len(bot.photos) == 1 and bot.photos[0][0] == 111
    assert credits.balance == 0
    assert credits.spends[0][2] == "agent_image"


async def test_generate_image_tool_insufficient_credit(settings):
    bot = FakeImageBot()
    credits = FakeCredits(balance=0)
    runtime = _image_runtime(bot, credits)
    tool = image_tools(settings, client_factory=FakeImageClient)[0]
    result = await tool.coroutine(prompt="یک گربه", runtime=runtime)
    assert "⭐" in result
    assert bot.photos == []


async def test_generate_image_tool_refunds_on_failure(settings):
    bot = FakeImageBot()
    credits = FakeCredits(balance=1)

    class FailingClient:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model, size, n=1):
            raise RuntimeError("boom")

    runtime = _image_runtime(bot, credits)
    tool = image_tools(settings, client_factory=FailingClient)[0]
    result = await tool.coroutine(prompt="یک گربه", runtime=runtime)
    assert "⚠️" in result
    assert credits.balance == 1
    assert len(credits.refunds) == 1


async def test_generate_image_tool_admin_exempt_and_disabled(settings):
    bot = FakeImageBot()
    credits = FakeCredits(balance=0)
    runtime = _image_runtime(bot, credits, user_id=111)
    tool = image_tools(settings, client_factory=FakeImageClient)[0]
    ok = await tool.coroutine(prompt="یک درخت", runtime=runtime)
    assert "🖼" in ok
    assert credits.spends == []

    settings.tools.image_enabled = False
    disabled = await tool.coroutine(prompt="یک درخت", runtime=runtime)
    assert "⚠️" in disabled


async def test_generate_image_tool_caps_prompt_length(settings):
    bot = FakeImageBot()
    credits = FakeCredits(balance=0)
    seen = []

    class CapturingClient:
        def __init__(self, settings):
            pass

        async def generate(self, prompt, model, size, n=1):
            seen.append(prompt)
            return [b"\x89PNGfake"]

    runtime = _image_runtime(bot, credits, user_id=111)
    tool = image_tools(settings, client_factory=CapturingClient)[0]
    result = await tool.coroutine(prompt="گربه " * 400, runtime=runtime)
    assert "🖼" in result
    assert seen and len(seen[0]) <= 600


def test_build_core_tools_includes_tier2(settings):
    from agenttg.tools import build_core_tools

    names = {tool.name for tool in build_core_tools(settings)}
    assert {"run_python", "summarize_youtube", "generate_image"} <= names
