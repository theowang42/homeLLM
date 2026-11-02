"""oMLX 客户端：状态、模型加载状态、加载/卸载、流式聊天。"""
import json
import os
from pathlib import Path
from typing import AsyncIterator

import httpx

OMLX_URL = os.environ.get("HOMELLM_OMLX_URL", "http://127.0.0.1:8000").rstrip("/")
OMLX_HOME = Path(os.environ.get("OMLX_HOME", Path.home() / ".omlx"))


def api_key() -> str:
    p = OMLX_HOME / "api_key"
    if p.exists():
        return p.read_text().strip()
    s = OMLX_HOME / "settings.json"
    if s.exists():
        return json.loads(s.read_text()).get("auth", {}).get("api_key") or ""
    return ""


def _headers() -> dict:
    return {"Authorization": f"Bearer {api_key()}"}


async def _get(path: str, timeout: float = 10) -> dict:
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.get(OMLX_URL + path, headers=_headers())
        r.raise_for_status()
        return r.json()


async def _post(path: str, body: dict | None = None, timeout: float = 600) -> dict:
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post(OMLX_URL + path, json=body or {}, headers=_headers())
        r.raise_for_status()
        return r.json() if r.content else {}


async def status() -> dict:
    """oMLX 自己的汇总：版本、运行时长、已加载模型、平均 tok/s、模型占用内存。"""
    return await _get("/api/status")


async def models() -> list[dict]:
    """每个模型：id、loaded、actual_size/estimated_size、last_access。"""
    data = await _get("/v1/models/status")
    out = []
    for m in data.get("models", []):
        out.append({
            "id": m["id"],
            "loaded": bool(m.get("loaded")),
            "loading": bool(m.get("is_loading")),
            "size": m.get("actual_size") or m.get("estimated_size") or 0,
            "last_access": m.get("last_access"),
            "context": m.get("max_context_window"),
        })
    return out


async def tokenize(model: str, messages: list[dict]) -> tuple[int, int]:
    """返回 (token 数, 模型上下文上限)。走 oMLX 的 /v1/tokenize，会套聊天模板。"""
    data = await _post("/v1/tokenize", {"model": model, "messages": messages}, timeout=30)
    return int(data.get("count", 0)), int(data.get("max_model_len", 0))


async def load(model_id: str) -> dict:
    return await _post(f"/v1/models/{model_id}/load")


async def unload(model_id: str) -> dict:
    return await _post(f"/v1/models/{model_id}/unload")


async def chat_once(model: str, messages: list[dict], max_tokens: int = 40) -> str:
    """不流式，拿一个短回答（起标题这类小活）。"""
    data = await _post("/v1/chat/completions", {
        "model": model, "messages": messages, "max_tokens": max_tokens, "stream": False,
        "chat_template_kwargs": {"enable_thinking": False}}, timeout=60)
    return ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""


async def chat_stream(payload: dict) -> AsyncIterator[dict]:
    """逐块产出 oMLX 的 SSE 数据块（已解析成 dict）。"""
    payload = {**payload, "stream": True, "stream_options": {"include_usage": True}}
    timeout = httpx.Timeout(connect=10, read=None, write=30, pool=10)
    async with httpx.AsyncClient(timeout=timeout) as c:
        async with c.stream("POST", OMLX_URL + "/v1/chat/completions",
                            json=payload, headers=_headers()) as r:
            if r.status_code != 200:
                body = (await r.aread()).decode(errors="replace")
                raise RuntimeError(f"oMLX {r.status_code}: {body[:300]}")
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    yield json.loads(data)
                except json.JSONDecodeError:
                    continue
