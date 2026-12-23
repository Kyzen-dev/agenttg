import jdatetime
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from pydantic import Field

from agenttg.agent import build_graph, thread_id_for
from agenttg.memory import MemoryStore


class ScriptedChatModel(BaseChatModel):
    responses: list[BaseMessage] = Field(default_factory=list)
    received: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.received.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=self.responses.pop(0))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    def bind_tools(self, tools, **kwargs):
        return self


def _cfg(thread="chat-1", user=111):
    return {"configurable": {"thread_id": thread}}, {"user_id": user}


async def test_simple_reply_with_system_prompt(settings):
    model = ScriptedChatModel(responses=[AIMessage(content="سلام! چطور کمکت کنم؟")])
    graph = await build_graph(settings, InMemorySaver(), InMemoryStore(), model=model, utility_model=model)
    config, context = _cfg()
    result = await graph.ainvoke({"messages": [HumanMessage("سلام")]}, config=config, context=context)
    assert result["messages"][-1].content.startswith("سلام!")
    system = model.received[0][0]
    assert isinstance(system, SystemMessage)
    assert "دستیار" in system.content


async def test_tool_roundtrip_datetime(settings):
    model = ScriptedChatModel(
        responses=[
            AIMessage(content="", tool_calls=[{"name": "current_datetime", "args": {}, "id": "c1", "type": "tool_call"}]),
            AIMessage(content="امروز پنجشنبه است"),
        ]
    )
    graph = await build_graph(settings, InMemorySaver(), InMemoryStore(), model=model, utility_model=model)
    config, context = _cfg()
    result = await graph.ainvoke({"messages": [HumanMessage("امروز چندمه؟")]}, config=config, context=context)
    assert result["messages"][-1].content == "امروز پنجشنبه است"
    today_j = jdatetime.date.today()
    month_name = today_j.j_months_fa[today_j.month - 1]
    assert any(isinstance(m, ToolMessage) and month_name in m.content for m in result["messages"])


async def test_thread_continuity(settings):
    model = ScriptedChatModel(responses=[AIMessage(content="پاسخ اول"), AIMessage(content="پاسخ دوم")])
    graph = await build_graph(settings, InMemorySaver(), InMemoryStore(), model=model, utility_model=model)
    config, context = _cfg()
    await graph.ainvoke({"messages": [HumanMessage("سلام")]}, config=config, context=context)
    await graph.ainvoke({"messages": [HumanMessage("ادامه")]}, config=config, context=context)
    assert any(isinstance(m, HumanMessage) and m.content == "سلام" for m in model.received[1])


async def test_memory_injected_into_system_prompt(settings):
    store = InMemoryStore()
    mem = MemoryStore(store)
    await mem.remember(111, "نام من علی است")
    model = ScriptedChatModel(responses=[AIMessage(content="باشه")])
    graph = await build_graph(settings, InMemorySaver(), store, model=model, utility_model=model)
    config, context = _cfg()
    await graph.ainvoke({"messages": [HumanMessage("سلام")]}, config=config, context=context)
    system = model.received[0][0]
    assert "نام من علی است" in system.content


async def test_summarization_on_long_history(settings):
    main = ScriptedChatModel(responses=[AIMessage(content="باشه")])
    summarizer = ScriptedChatModel(responses=[AIMessage(content="خلاصهٔ گفتگو")])
    graph = await build_graph(
        settings, InMemorySaver(), InMemoryStore(), model=main, utility_model=summarizer, summarize_messages=4, keep_messages=2
    )
    history = [HumanMessage(f"پیام {i}") if i % 2 == 0 else AIMessage(f"جواب {i}") for i in range(8)]
    config, context = _cfg()
    result = await graph.ainvoke({"messages": history}, config=config, context=context)
    assert result["messages"][-1].content == "باشه"
    received_texts = [m.content for m in main.received[0]]
    assert any("خلاصهٔ گفتگو" in str(t) for t in received_texts)


async def test_remember_tool_saves_fact(settings):
    store = InMemoryStore()
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[{"name": "remember", "args": {"fact": "من قهوه دوست دارم", "category": "ترجیحات"}, "id": "c1", "type": "tool_call"}],
            ),
            AIMessage(content="یادداشت کردم"),
        ]
    )
    graph = await build_graph(settings, InMemorySaver(), store, model=model, utility_model=model)
    config, context = _cfg()
    result = await graph.ainvoke({"messages": [HumanMessage("یادت باشه قهوه دوست دارم")]}, config=config, context=context)
    assert result["messages"][-1].content == "یادداشت کردم"
    facts = await MemoryStore(store).list_facts(111)
    assert len(facts) == 1
    assert facts[0].text == "من قهوه دوست دارم"


def test_thread_id_for():
    assert thread_id_for(12345) == "chat-12345"


async def test_group_chat_id_injected_into_system_prompt(settings):
    model = ScriptedChatModel(responses=[AIMessage(content="باشه")])
    graph = await build_graph(settings, InMemorySaver(), InMemoryStore(), model=model, utility_model=model)
    await graph.ainvoke(
        {"messages": [HumanMessage("یک نظرسنجی بساز")]} ,
        config={"configurable": {"thread_id": "chat--100123"}},
        context={"user_id": 111, "chat_id": -100123},
    )
    system = model.received[0][0]
    assert "chat_id=-100123" in system.content
    assert "requester_chat_id" in system.content
    assert "requester_id" in system.content
