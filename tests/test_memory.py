import pytest
from langgraph.store.memory import InMemoryStore

from agenttg.memory import MemoryStore


@pytest.fixture
def mem():
    return MemoryStore(InMemoryStore())


async def test_remember_and_list_newest_first(mem):
    await mem.remember(111, "نام من علی است", "هویت")
    await mem.remember(111, "پروژهٔ AgentTg را می‌سازم", "پروژه")
    facts = await mem.list_facts(111)
    assert len(facts) == 2
    assert facts[0].text == "پروژهٔ AgentTg را می‌سازم"
    assert facts[0].category == "پروژه"
    assert facts[1].text == "نام من علی است"


async def test_memories_are_per_user(mem):
    await mem.remember(111, "فکت کاربر ۱۱۱")
    assert await mem.list_facts(222) == []


async def test_forget_existing_and_missing(mem):
    await mem.remember(111, "من قهوه دوست دارم")
    assert await mem.forget(111, "من قهوه") is True
    assert await mem.list_facts(111) == []
    assert await mem.forget(111, "چیزی که نیست") is False


async def test_injection_text_empty(mem):
    assert await mem.injection_text(999) == ""


async def test_injection_text_format_and_cap(mem):
    for i in range(60):
        await mem.remember(111, f"فکت شمارهٔ {i}")
    text = await mem.injection_text(111)
    assert "🧠" in text
    assert text.count("\n- [") == 50


async def test_injection_total_budget(mem):
    for _ in range(50):
        await mem.remember(111, "الف" * 400)
    text = await mem.injection_text(111)
    assert len(text) < 2200
    assert "🧠" in text
