from agenttg.config import PersonaSettings
from agenttg.prompts import build_system_prompt


def test_prompt_contains_persona_memory_and_time():
    p = PersonaSettings(name="آریا", tone="رسمی و دقیق")
    out = build_system_prompt(p, "🧠 چیزهایی که دربارهٔ کاربر می‌دانی:\n- [هویت] نام من علی است", "امروز پنجشنبه ۵ آذر ۱۴۰۵؛ ساعت ۱۲:۰۰")
    assert "آریا" in out
    assert "رسمی و دقیق" in out
    assert "نام من علی است" in out
    assert "۵ آذر ۱۴۰۵" in out
    assert "remember" in out  # راهنمای ذخیرهٔ حافظه
    assert "منبع" in out      # قاعدهٔ ذکر منبع


def test_prompt_without_memory_omits_memory_block():
    p = PersonaSettings(name="آریا", tone="رسمی")
    out = build_system_prompt(p, "", "امروز …")
    assert "آریا" in out
    assert "🧠" not in out
