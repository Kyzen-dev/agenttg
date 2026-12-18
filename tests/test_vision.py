"""Vision: incoming photos are passed to the multimodal model via on_text content."""
from types import SimpleNamespace

from langchain_core.messages import HumanMessage

from agenttg.agent import Deps
from agenttg.memory import MemoryStore
from agenttg.telegram import app as app_module
from agenttg.telegram import handlers as h


class FakeBot:
    def __init__(self):
        self.sent = []
        self.edits = []

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.sent.append((chat_id, text, reply_markup))
        return SimpleNamespace(message_id=len(self.sent))

    async def edit_message_text(self, text, chat_id=None, message_id=None, reply_markup=None, **kw):
        self.edits.append((text, reply_markup))
        return SimpleNamespace(message_id=message_id or 1)

    async def send_chat_action(self, chat_id, action, **kw):
        return None


class CaptureGraph:
    def __init__(self):
        self.calls = []

    async def astream(self, input, config=None, context=None, stream_mode=None):
        self.calls.append((input, context))
        yield SimpleNamespace(content="این یک عکس از گربه است."), {"langgraph_node": "model"}


def make_deps(settings, graph):
    from langgraph.store.memory import InMemoryStore

    return Deps(
        settings=settings,
        graph=graph,
        memory=MemoryStore(InMemoryStore()),
        checkpointer=None,
        store=None,
    )


async def test_on_text_accepts_multimodal_content(settings):
    graph = CaptureGraph()
    deps = make_deps(settings, graph)
    content = [
        {"type": "text", "text": "این عکس چیست؟"},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}},
    ]
    await h.on_text(deps, 5, 222, "این عکس چیست؟", FakeBot(), content=content)
    message = graph.calls[0][0]["messages"][0]
    assert isinstance(message, HumanMessage)
    assert message.content == content
    context = graph.calls[0][1]
    assert context["bot"] is not None
    assert "credits" in context


async def test_on_text_routes_photos_to_vision_graph(settings):
    main_graph = CaptureGraph()
    vision_graph = CaptureGraph()
    deps = make_deps(settings, main_graph)
    deps.vision_graph = vision_graph
    content = [
        {"type": "text", "text": "عکس را ببین"},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}},
    ]
    await h.on_text(deps, 5, 222, "عکس را ببین", FakeBot(), content=content)
    assert len(vision_graph.calls) == 1
    assert main_graph.calls == []
    await h.on_text(deps, 5, 222, "سلام متنی", FakeBot())
    assert len(main_graph.calls) == 1
    assert len(vision_graph.calls) == 1


async def test_on_photo_without_edit_mode_analyzes_image(settings):
    deps = make_deps(settings, CaptureGraph())

    class FakeFile:
        async def download_as_bytearray(self):
            return bytearray(b"fake-jpeg")

    photo = SimpleNamespace(file_id="photo-file-1", get_file=lambda: _async(FakeFile()))
    message = SimpleNamespace(
        message_id=10,
        photo=[photo],
        caption="توضیح عکس",
        reply_text=lambda *a, **k: _async(None),
    )
    update = SimpleNamespace(
        message=message,
        effective_message=message,
        effective_chat=SimpleNamespace(id=222, type="private"),
        effective_user=SimpleNamespace(id=222, full_name="کاربر", first_name="کاربر"),
    )
    captured = {}

    async def fake_on_text(deps_arg, chat_id, user_id, text, bot, stream_text=True, content=None):
        captured.update(chat_id=chat_id, user_id=user_id, text=text, content=content)

    original = app_module.h.on_text
    app_module.h.on_text = fake_on_text
    try:
        await app_module._on_photo(update, SimpleNamespace(bot=FakeBot(), bot_data={"deps": deps}))
    finally:
        app_module.h.on_text = original
    assert captured["text"] == "توضیح عکس"
    assert captured["content"][0] == {"type": "text", "text": "توضیح عکس"}
    assert captured["content"][1]["type"] == "image_url"
    assert captured["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def _async(value):
    async def runner():
        return value

    return runner()
