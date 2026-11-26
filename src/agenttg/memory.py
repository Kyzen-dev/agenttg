"""Long-term user memory on top of a LangGraph BaseStore."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from langgraph.store.base import BaseStore


@dataclass
class MemoryFact:
    text: str
    category: str
    created_at: datetime


def _namespace(user_id: int) -> tuple[str, str]:
    return ("memories", str(user_id))


class MemoryStore:
    def __init__(self, store: BaseStore) -> None:
        self._store = store
        self._last_ts: datetime | None = None

    def _next_ts(self) -> datetime:
        # رزولوشن تایمر ویندوز (~۱۵ms) ممکن است timestampهای برابر بسازد و ترتیب را بشکند
        now = datetime.now(UTC)
        if self._last_ts is not None and now <= self._last_ts:
            now = self._last_ts + timedelta(microseconds=1)
        self._last_ts = now
        return now

    async def remember(self, user_id: int, fact: str, category: str = "عمومی") -> None:
        await self._store.aput(
            _namespace(user_id),
            key=uuid4().hex,
            value={
                "text": fact,
                "category": category,
                "created_at": self._next_ts().isoformat(),
            },
        )

    async def list_facts(self, user_id: int, limit: int = 50) -> list[MemoryFact]:
        items = await self._store.asearch(_namespace(user_id), limit=limit)
        facts = [
            MemoryFact(
                text=item.value["text"],
                category=item.value.get("category", "عمومی"),
                created_at=datetime.fromisoformat(item.value["created_at"]),
            )
            for item in items
        ]
        facts.sort(key=lambda f: f.created_at, reverse=True)
        return facts

    async def forget(self, user_id: int, text_prefix: str) -> bool:
        items = await self._store.asearch(_namespace(user_id), limit=1000)
        for item in items:
            if item.value["text"].startswith(text_prefix):
                await self._store.adelete(_namespace(user_id), key=item.key)
                return True
        return False

    async def injection_text(self, user_id: int) -> str:
        facts = await self.list_facts(user_id, limit=50)
        if not facts:
            return ""
        lines = "\n".join(f"- [{f.category}] {f.text}" for f in facts)
        return f"🧠 چیزهایی که دربارهٔ کاربر می‌دانی:\n{lines}"
