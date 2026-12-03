from types import SimpleNamespace

from agenttg.images.prompt_engineering import engineer_image_prompt


class FakeLLM:
    async def ainvoke(self, messages):
        return SimpleNamespace(content="subject: a cat; composition: centered; light: soft golden; lens: 50mm; palette: warm; quality: ultra detailed")


class BrokenLLM:
    async def ainvoke(self, messages):
        raise RuntimeError("down")


async def test_weak_prompt_is_engineered():
    out = await engineer_image_prompt("گربه", genre="cinematic", light="golden", aspect="1:1", llm=FakeLLM())
    lower = out.lower()
    assert "subject" in lower and "composition" in lower and "lens" in lower
    assert "گربه" in out


async def test_broken_llm_returns_fallback_with_original():
    out = await engineer_image_prompt("گربه روی مبل", genre="anime", light="neon", aspect="9:16", llm=BrokenLLM())
    assert "گربه روی مبل" in out
    assert "انیمه" in out and "نئون" in out
    assert len(out) <= 600
