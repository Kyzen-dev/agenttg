from types import SimpleNamespace

from agenttg.images import prompt_engineering as pe
from agenttg.images.prompt_engineering import engineer_image_prompt


class FakeLLM:
    def __init__(self):
        self.calls = []

    async def ainvoke(self, messages):
        self.calls.append(messages)
        return SimpleNamespace(content="subject: a cat; composition: centered; light: soft golden; lens: 50mm; palette: warm; quality: ultra detailed")


class BrokenLLM:
    async def ainvoke(self, messages):
        raise RuntimeError("down")


class BindSpyLLM(FakeLLM):
    def __init__(self):
        super().__init__()
        self.bind_kwargs = None

    def bind(self, **kwargs):
        self.bind_kwargs = kwargs
        return self


async def test_weak_prompt_is_engineered_without_duplicate_raw_text():
    llm = BindSpyLLM()
    out = await engineer_image_prompt("گربه", genre="cinematic", light="golden", aspect="1:1", llm=llm)
    lower = out.lower()
    assert "subject" in lower and "composition" in lower and "lens" in lower
    assert "گربه" not in out  # raw Persian prompt must not be duplicated into the image prompt
    assert len(llm.calls) == 1
    messages = llm.calls[0]
    assert len(messages) == 2
    assert len(messages[0].content) < 240
    assert messages[1].content.count("گربه") == 1
    assert "Original idea:" not in messages[1].content
    assert llm.bind_kwargs == {"max_tokens": pe.PROMPT_MAX_TOKENS}


async def test_broken_llm_returns_compact_fallback_with_original():
    out = await engineer_image_prompt("گربه روی مبل", genre="anime", light="neon", aspect="9:16", llm=BrokenLLM())
    assert "گربه روی مبل" in out
    assert "انیمه" in out and "نئون" in out
    assert len(out) <= pe.PROMPT_MAX_CHARS < 600


async def test_enhancement_is_cached_for_repeated_prompt_and_params(settings, monkeypatch):
    pe.clear_prompt_cache()
    llm = FakeLLM()
    calls = []

    def factory(_settings):
        calls.append(1)
        return llm

    monkeypatch.setattr(pe, "build_utility_model", factory)
    first = await engineer_image_prompt(
        "گربه روی مبل", genre="anime", light="neon", aspect="1:1", settings=settings
    )
    second = await engineer_image_prompt(
        "  گربه   روی مبل ", genre="anime", light="neon", aspect="1:1", settings=settings
    )
    third = await engineer_image_prompt(
        "گربه روی مبل", genre="cinematic", light="neon", aspect="1:1", settings=settings
    )
    assert first == second
    assert len(calls) == 2  # same params reused; changed genre calls the model again
    assert len(llm.calls) == 2
    assert first != third or "subject" in third.lower()
    pe.clear_prompt_cache()


async def test_list_content_and_long_output_are_normalized():
    class ListLLM:
        async def ainvoke(self, messages):
            return SimpleNamespace(content=[{"text": "  subject:  cat "}, {"text": "**   " + "x" * 500}])

    out = await engineer_image_prompt("cat", llm=ListLLM())
    assert out.startswith("subject: cat")
    assert "  " not in out
    assert len(out) == pe.PROMPT_MAX_CHARS
