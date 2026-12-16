import json

from homellm.engine import omlx
from homellm.web import chat, tools
from homellm.web.store import Store


def _events(chunks: list[str]) -> list[dict]:
    return [json.loads(c.removeprefix("data: ")) for c in chunks]


async def _collect(gen) -> list[dict]:
    return _events([c async for c in gen])


async def test_last_round_gets_no_tools(tmp_path, monkeypatch):
    """模型一直要工具：前几轮给工具，最后一轮不给，逼它作答。"""
    sent = []

    async def chat_stream(payload):
        sent.append("tools" in payload)
        if "tools" in payload:
            call = {"index": 0, "function": {"name": "web_search", "arguments": '{"query": "x"}'}}
            yield {"choices": [{"delta": {"tool_calls": [call]}}]}
        else:
            yield {"choices": [{"delta": {"content": "只好直接答"}}]}

    async def run_tool(name, args):
        return "结果"

    async def chat_once(model, messages, max_tokens=40):
        raise RuntimeError("不起标题")

    monkeypatch.setattr(omlx, "chat_stream", chat_stream)
    monkeypatch.setattr(omlx, "chat_once", chat_once)
    monkeypatch.setattr(tools, "run_tool", run_tool)
    monkeypatch.setattr(chat, "MAX_TOOL_ROUNDS", 2)
    store = Store(tmp_path / "db")
    cid = store.create_conversation()["id"]
    store.add_message(cid, "user", "问")
    events = await _collect(chat.stream_reply(store, cid, "m", False, True))
    assert sent == [True, True, False]
    assert [e["t"] for e in events] == ["tool", "tool_done", "tool", "tool_done", "c", "done"]
    assert store.messages(cid)[-1]["content"] == "只好直接答"


async def test_stop_keeps_what_was_generated(tmp_path, monkeypatch):
    async def chat_stream(payload):
        yield {"choices": [{"delta": {"content": "前半"}}]}
        chat.request_stop(cid)
        yield {"choices": [{"delta": {"content": "后半"}}]}

    monkeypatch.setattr(omlx, "chat_stream", chat_stream)
    monkeypatch.setattr(chat, "_auto_title", lambda *a: _noop())
    store = Store(tmp_path / "db")
    cid = store.create_conversation()["id"]
    store.add_message(cid, "user", "问")
    events = await _collect(chat.stream_reply(store, cid, "m", False, False))
    assert [e["t"] for e in events] == ["c", "done"] and events[-1]["stats"]["stopped"]
    assert store.messages(cid)[-1]["content"] == "前半"


async def _noop():
    pass
