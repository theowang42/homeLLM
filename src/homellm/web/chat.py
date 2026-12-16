"""一次回复的全过程，以及对话占了多少上下文。

stream_reply 的流程：
  带上全部历史问 oMLX → 边收边转发给浏览器 → 模型要用工具就执行、把结果补进对话再问
  → 直到模型不再要工具（最多 MAX_TOOL_ROUNDS 轮）→ 存下回复 → 后台起个标题。
用户点停止、或者浏览器断开，都会把已经生成的部分存下来。

发给浏览器的是 SSE，每条 data 是一个 JSON：
  {"t": "r", "d": 思考片段}  {"t": "c", "d": 正文片段}
  {"t": "tool", "d": 步骤说明}  {"t": "tool_done", "d": 步骤说明}
  {"t": "error", "d": 出错原因}  {"t": "done", "stats": 统计}
"""

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import datetime

from ..engine import omlx
from . import attachments, tools
from .store import Store

MAX_TOOL_ROUNDS = 20
KEEP_FULL_TOOL_RESULTS = 4  # 只有最近这几条工具结果保留全文，更早的裁短，免得十几轮下来上下文爆掉
TRIMMED_TOOL_CHARS = 1500

_stop_requested: set[str] = set()  # 用户点了停止的对话 id
_background: set[asyncio.Task] = set()  # 后台起标题的任务；留个引用，免得被垃圾回收


def request_stop(cid: str) -> None:
    _stop_requested.add(cid)


def system_prompt(web: bool) -> str:
    now = datetime.now().astimezone()
    prompt = f"现在是 {now:%Y-%m-%d %H:%M}（{now.tzname()}）。用用户的语言回答。"
    if web:
        prompt += (
            "\n\n你有两个工具：web_search 搜索，fetch_page 读网页。做需要上网的任务时按这个套路走：\n"
            "1. 不知道网址先 web_search；知道网站就直接 fetch_page 它的首页。\n"
            "2. 页面里的链接写成 [文字](网址)。要进哪个页面，就拿那个网址再调一次 fetch_page，可以连续点很多层，不要只看首页就下结论。\n"
            "3. 页面太长：fetch_page 加 query 只看关键词附近；加 offset 往后翻。\n"
            "4. 没找到就换个入口（站内别的链接、换搜索词、搜「site:域名 关键词」），多试几次再放弃。\n"
            "5. 只根据读到的内容回答，别凭印象补。实在找不到就直说，并列出你看过哪些页面。\n"
            "6. 回答时给出来源链接。"
        )
    return prompt


# ---------- 一次回复 ----------
@dataclass
class _Reply:
    """一次回复过程中攒下的东西。"""

    model: str
    started: float = field(default_factory=time.time)
    first_token: float | None = None  # 出第一个字用了几秒
    content: list[str] = field(default_factory=list)
    reasoning: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)  # 用过的工具，界面上显示
    usage: dict = field(default_factory=dict)  # oMLX 最后报的 token 用量
    stopped: bool = False
    saved: bool = False

    def add(self, kind: str, text: str) -> None:
        """记下模型吐出的一段文字：kind 是 "r" 思考或 "c" 正文。第一段到的时候记下首字用时。"""
        if self.first_token is None:
            self.first_token = time.time() - self.started
        (self.reasoning if kind == "r" else self.content).append(text)

    def stats(self) -> dict:
        total, tokens = time.time() - self.started, self.usage.get("completion_tokens")
        generating = total - (self.first_token or 0)
        return {
            "model": self.model,
            "tokens": tokens,
            "prompt_tokens": self.usage.get("prompt_tokens"),
            "ttft": round(self.first_token, 2) if self.first_token is not None else None,
            "seconds": round(total, 2),
            "tps": round(tokens / generating, 1) if tokens and generating > 0 else None,
            "steps": self.steps,
            "stopped": self.stopped,
        }


def _sse(**event) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _save(store: Store, cid: str, reply: _Reply) -> dict | None:
    """存回复，只存一次。一个字都没出来就不存，免得留下空消息。"""
    if reply.saved or not reply.content:
        return None
    reply.saved = True
    stats = reply.stats()
    store.add_message(cid, "assistant", "".join(reply.content), "".join(reply.reasoning) or None, stats)
    return stats


def _stop_asked(cid: str, reply: _Reply) -> bool:
    if cid in _stop_requested:
        _stop_requested.discard(cid)
        reply.stopped = True
    return reply.stopped


async def stream_reply(store: Store, cid: str, model: str, thinking: bool, web: bool):
    """一次回复，产出 SSE 文本。一轮一轮问模型，它要工具就执行再问，直到不再要工具。"""
    messages = [
        {"role": "system", "content": system_prompt(web)},
        *map(attachments.for_model, store.messages(cid)),
    ]
    payload = {"model": model, "messages": messages, "chat_template_kwargs": {"enable_thinking": thinking}}
    if web:
        payload["tools"] = tools.TOOLS
    reply = _Reply(model)
    _stop_requested.discard(cid)
    try:
        for round_ in range(MAX_TOOL_ROUNDS + 1):
            if round_ == MAX_TOOL_ROUNDS:
                payload.pop("tools", None)  # 最后一轮不给工具，逼它用已经读到的内容作答
            round_start = len(reply.content)
            calls: dict[int, dict] = {}
            async for event in _ask_model(cid, reply, payload, calls):
                yield event
            if reply.stopped or not calls:
                break
            async for event in _run_tools(cid, reply, messages, round_, round_start, calls):
                yield event
            if reply.stopped:
                break
    except (asyncio.CancelledError, GeneratorExit):  # 浏览器断开了：存下已经生成的部分
        reply.stopped = True
        _save(store, cid, reply)
        raise
    except Exception as e:  # noqa: BLE001  oMLX 报错等：告诉浏览器，已生成的照样存
        yield _sse(t="error", d=str(e))
    if reply.content:
        yield _sse(t="done", stats=_save(store, cid, reply))
        task = asyncio.create_task(_auto_title(store, cid, model))
        _background.add(task)
        task.add_done_callback(_background.discard)


async def _ask_model(cid: str, reply: _Reply, payload: dict, calls: dict[int, dict]):
    """问一轮模型：文字边收边转发给浏览器；它要调用的工具攒进 calls。"""
    async for chunk in omlx.chat_stream(payload):
        if _stop_asked(cid, reply):
            return  # 不再读，到 oMLX 的连接随之关闭，它那边也会停
        reply.usage = chunk.get("usage") or reply.usage
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            for kind, text in (("r", delta.get("reasoning_content")), ("c", delta.get("content"))):
                if text:
                    reply.add(kind, text)
                    yield _sse(t=kind, d=text)
            for piece in delta.get("tool_calls") or []:
                _merge_tool_call(calls, piece)


def _merge_tool_call(calls: dict[int, dict], piece: dict) -> None:
    """工具调用是分片流过来的：第一片带 id 和名字，参数分好几片。按 index 拼成完整的一个。"""
    call = calls.setdefault(piece.get("index", 0), {"id": None, "name": "", "args": ""})
    fn = piece.get("function") or {}
    call["id"] = piece.get("id") or call["id"]
    call["name"] = fn.get("name") or call["name"]
    call["args"] += fn.get("arguments") or ""


async def _run_tools(
    cid: str, reply: _Reply, messages: list[dict], round_: int, round_start: int, calls: dict
):
    """执行模型这一轮要的工具，把调用和结果都补进 messages，过程推给浏览器。"""
    todo = [calls[i] for i in sorted(calls)]
    for i, call in enumerate(todo):
        call["id"] = call["id"] or f"call_{round_}_{i}"
    messages.append(
        {
            "role": "assistant",
            "content": "".join(reply.content[round_start:]) or None,
            "tool_calls": [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": c["name"], "arguments": c["args"] or "{}"},
                }
                for c in todo
            ],
        }
    )
    for call in todo:
        args = _parse_args(call["args"])
        step = tools.describe(call["name"], args)
        reply.steps.append(step)
        yield _sse(t="tool", d=step)
        result = "已停止" if _stop_asked(cid, reply) else await tools.run_tool(call["name"], args)
        yield _sse(t="tool_done", d=step)
        messages.append({"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": result})
    _trim_old_tool_results(messages)


def _parse_args(raw: str) -> dict:
    """模型给的参数是 JSON 字符串，可能是坏的；坏了就当没给参数。"""
    try:
        args = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return args if isinstance(args, dict) else {}


def _trim_old_tool_results(messages: list[dict]) -> None:
    for m in [m for m in messages if m["role"] == "tool"][:-KEEP_FULL_TOOL_RESULTS]:
        if len(m["content"]) > TRIMMED_TOOL_CHARS:
            m["content"] = m["content"][:TRIMMED_TOOL_CHARS] + "\n[…早先的结果已裁短，需要可再读一次]"


async def _auto_title(store: Store, cid: str, model: str) -> None:
    """第一轮聊完，让模型起个短标题。用户自己改过名就不动。"""
    conv = store.get_conversation(cid)
    msgs = conv["messages"] if conv else []
    first_user = next((m for m in msgs if m["role"] == "user"), None)
    if not first_user or sum(m["role"] == "assistant" for m in msgs) != 1:
        return
    if conv["title"] != store.default_title(first_user["content"]):
        return
    excerpt = "\n".join(
        f"{'用户' if m['role'] == 'user' else '助手'}：{(m['content'] or '')[:400]}" for m in msgs[:2]
    )
    try:
        title = await omlx.chat_once(
            model,
            [
                {
                    "role": "system",
                    "content": "给下面这段对话起一个标题。要求：不超过 12 个字，名词短语，不要标点，不要引号，不要解释，只输出标题本身。用对话的语言。",
                },
                {"role": "user", "content": excerpt},
            ],
            max_tokens=30,
        )
    except Exception:  # noqa: BLE001  起不了就保留原标题
        return
    title = title.strip().strip('"“”《》「」').split("\n")[0].strip()
    if 1 <= len(title) <= 30:
        store.update_conversation(cid, title=title)


# ---------- 上下文占用 ----------
_token_cache: dict[tuple, int] = {}  # (模型, 消息标识…) → token 数；(模型, "max") → 上下文上限
_FILLER = {"role": "user", "content": "x"}


async def _tokens(model: str, key: tuple, messages: list[dict]) -> int:
    if (model, *key) not in _token_cache:
        if len(_token_cache) > 20000:
            _token_cache.clear()
        _token_cache[(model, *key)], _token_cache[(model, "max")] = await omlx.tokenize(model, messages)
    return _token_cache[(model, *key)]


async def _message_tokens(model: str, key: tuple, message: dict) -> int:
    """一条消息占多少 token。有的聊天模板要求至少有一条用户消息，所以系统提示和模型回复
    都搭一条占位的用户消息一起数，再减去占位那条单独的数。"""
    if message["role"] == "user":
        return await _tokens(model, key, [message])
    pair = [message, _FILLER] if message["role"] == "system" else [_FILLER, message]
    return max(0, await _tokens(model, key, pair) - await _tokens(model, ("filler",), [_FILLER]))


async def context_usage(store: Store, model: str, cid: str | None, web: bool) -> dict:
    """这个对话现在占多少上下文：系统提示 / 用户消息 / 模型回复，以及模型上限。
    模型没加载就不数：数 token 会让 oMLX 把整个模型拉进内存，打开网页不该有这个副作用。"""
    out = {"model": model, "max": 0, "system": 0, "user": 0, "assistant": 0}
    try:
        if any(m["id"] == model and m["loaded"] for m in await omlx.models()):
            prompt = system_prompt(web)
            out["system"] = await _message_tokens(
                model, ("sys", len(prompt)), {"role": "system", "content": prompt}
            )
            for m in store.messages(cid) if cid else []:
                key = ("msg", m["id"], len(m["content"]))  # 消息内容不变就不重算
                out[m["role"]] += await _message_tokens(
                    model, key, {"role": m["role"], "content": m["content"]}
                )
            out["max"] = _token_cache.get((model, "max"), 0)
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
    out["total"] = out["system"] + out["user"] + out["assistant"]
    return out
