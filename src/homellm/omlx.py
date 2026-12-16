"""oMLX 客户端：状态、模型加载状态、加载/卸载、重启、聊天。"""
import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from typing import AsyncIterator
from urllib.parse import quote

import httpx

OMLX_URL = os.environ.get("HOMELLM_OMLX_URL", "http://127.0.0.1:8000").rstrip("/")
OMLX_HOME = Path(os.environ.get("OMLX_HOME", Path.home() / ".omlx"))


def api_key() -> str:
    p, s = OMLX_HOME / "api_key", OMLX_HOME / "settings.json"
    if p.exists():
        return p.read_text().strip()
    return json.loads(s.read_text()).get("auth", {}).get("api_key") or "" if s.exists() else ""


def _headers() -> dict:
    key = api_key()
    return {"Authorization": f"Bearer {key}"} if key else {}


async def _call(path: str, body: dict | None = None, timeout: float = 600) -> dict:
    """给了 body 就 POST，否则 GET。"""
    async with httpx.AsyncClient(timeout=timeout, headers=_headers()) as c:
        r = await (c.get(OMLX_URL + path) if body is None else c.post(OMLX_URL + path, json=body))
        r.raise_for_status()
        return r.json() if r.content else {}


async def status() -> dict:
    """oMLX 自己的汇总：版本、运行时长、平均 tok/s、模型占用内存。"""
    return await _call("/api/status", timeout=10)


async def models() -> list[dict]:
    data = await _call("/v1/models/status", timeout=10)
    per_gb = data.get("load_seconds_per_gb_estimate") or 0.7   # oMLX 自己量出来的加载速度
    out = []
    for m in data.get("models", []):
        size = m.get("actual_size") or m.get("estimated_size") or 0
        out.append({"id": m["id"], "loaded": bool(m.get("loaded")), "loading": bool(m.get("is_loading")), "size": size,
                    "loading_since": m.get("loading_started_at"), "load_seconds": round(per_gb * size / 1073741824),
                    "last_access": m.get("last_access"), "context": m.get("max_context_window")})
    return out


def idle_timeout() -> int | None:
    """模型闲置多少秒后 oMLX 自动把它卸掉；没设就是 None（不卸）。"""
    try:
        return json.loads((OMLX_HOME / "settings.json").read_text()).get("idle_timeout", {}).get("idle_timeout_seconds") or None
    except Exception:  # noqa: BLE001
        return None


async def tokenize(model: str, messages: list[dict]) -> tuple[int, int]:
    """返回 (token 数, 模型上下文上限)。走 oMLX 的 /v1/tokenize，会套聊天模板。"""
    data = await _call("/v1/tokenize", {"model": model, "messages": messages}, timeout=30)
    return int(data.get("count", 0)), int(data.get("max_model_len", 0))


async def load(model_id: str) -> dict:
    return await _call(f"/v1/models/{quote(model_id, safe='')}/load", {})


async def unload(model_id: str) -> dict:
    return await _call(f"/v1/models/{quote(model_id, safe='')}/unload", {})


async def restart() -> None:
    """重启 oMLX 服务，等新进程应答（看运行时长变小了才算数），最多 90 秒。"""
    try:
        before = (await status()).get("uptime_seconds", 0)
    except Exception:  # noqa: BLE001
        before = None
    for cmd in (["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/sh.brew.omlx"],
                ["brew", "services", "restart", "jundot/omlx/omlx"]):
        r = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True)
        if r.returncode == 0:
            break
    else:
        raise RuntimeError(f"重启 oMLX 失败：{(r.stderr or r.stdout).strip()[:200]}")
    t0 = time.time()
    while time.time() - t0 < 90:
        await asyncio.sleep(1)
        try:
            up = (await status()).get("uptime_seconds", 0)
        except Exception:  # noqa: BLE001
            continue
        if before is None or up < before + (time.time() - t0) - 1:
            return
    raise RuntimeError("oMLX 重启后没起来，看 ~/.omlx/logs/server.log")


async def chat_once(model: str, messages: list[dict], max_tokens: int = 40) -> str:
    """不流式，拿一个短回答（起标题这类小活）。"""
    data = await _call("/v1/chat/completions", {
        "model": model, "messages": messages, "max_tokens": max_tokens, "stream": False,
        "chat_template_kwargs": {"enable_thinking": False}}, timeout=60)
    return ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""


async def chat_stream(payload: dict) -> AsyncIterator[dict]:
    """逐块产出 oMLX 的 SSE 数据块（已解析成 dict）。"""
    payload = {**payload, "stream": True, "stream_options": {"include_usage": True}}
    timeout = httpx.Timeout(connect=10, read=None, write=30, pool=10)
    async with httpx.AsyncClient(timeout=timeout, headers=_headers()) as c:
        async with c.stream("POST", OMLX_URL + "/v1/chat/completions", json=payload) as r:
            if r.status_code != 200:
                raise RuntimeError(f"oMLX {r.status_code}: {(await r.aread()).decode(errors='replace')[:300]}")
            async for line in r.aiter_lines():
                if line.startswith("data:") and line[5:].strip() != "[DONE]":
                    try:
                        yield json.loads(line[5:])
                    except json.JSONDecodeError:
                        continue
