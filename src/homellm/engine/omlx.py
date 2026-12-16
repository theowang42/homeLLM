"""oMLX 客户端：homellm 和推理引擎之间的所有通信都在这里。

oMLX 是一个本机 HTTP 服务（默认 127.0.0.1:8000），提供 OpenAI 兼容接口和自己的管理接口。
所有请求都带 API key（~/.omlx/api_key，安装脚本生成）。
"""

import asyncio
import contextlib
import json
import os
import subprocess
import time
from collections.abc import AsyncIterator
from urllib.parse import quote

import httpx

from .. import config


def api_key() -> str:
    """优先读 ~/.omlx/api_key；没有就读 oMLX 自己的 settings.json。"""
    key_file, settings = config.OMLX_HOME / "api_key", config.OMLX_HOME / "settings.json"
    if key_file.exists():
        return key_file.read_text().strip()
    if settings.exists():
        return json.loads(settings.read_text()).get("auth", {}).get("api_key") or ""
    return ""


def _headers() -> dict:
    key = api_key()
    return {"Authorization": f"Bearer {key}"} if key else {}


async def _call(path: str, body: dict | None = None, timeout: float = 600) -> dict:
    """给了 body 就 POST，否则 GET。出错抛 httpx.HTTPStatusError。"""
    async with httpx.AsyncClient(base_url=config.OMLX_URL, timeout=timeout, headers=_headers()) as c:
        r = await (c.get(path) if body is None else c.post(path, json=body))
        r.raise_for_status()
        return r.json() if r.content else {}


async def status() -> dict:
    """oMLX 自己的汇总：版本、运行时长、平均 tok/s、模型占用内存。"""
    return await _call("/api/status", timeout=10)


async def models() -> list[dict]:
    """oMLX 扫到的所有模型，以及各自在不在内存、多大、加载要多久。"""
    data = await _call("/v1/models/status", timeout=10)
    per_gb = data.get("load_seconds_per_gb_estimate") or 0.7  # oMLX 自己量出来的加载速度（秒/GB）
    out = []
    for m in data.get("models", []):
        size = m.get("actual_size") or m.get("estimated_size") or 0
        out.append(
            {
                "id": m["id"],
                "loaded": bool(m.get("loaded")),
                "loading": bool(m.get("is_loading")),
                "size": size,
                "loading_since": m.get("loading_started_at"),
                "load_seconds": round(per_gb * size / 1073741824),
                "last_access": m.get("last_access"),
                "context": m.get("max_context_window"),
            }
        )
    return out


def idle_timeout() -> int | None:
    """模型闲置多少秒后 oMLX 自动把它卸掉；没设就是 None（不卸）。"""
    try:
        return (
            json.loads((config.OMLX_HOME / "settings.json").read_text())
            .get("idle_timeout", {})
            .get("idle_timeout_seconds")
            or None
        )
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
    """重启 oMLX 服务，等新进程应答（看运行时长变小了才算数），最多 90 秒。
    先用 launchctl 直接重启 brew 注册的服务，不行再走 brew services。"""
    try:
        before = (await status()).get("uptime_seconds", 0)
    except Exception:  # noqa: BLE001
        before = None
    for cmd in (
        ["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/sh.brew.omlx"],
        ["brew", "services", "restart", "jundot/omlx/omlx"],
    ):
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
    data = await _call(
        "/v1/chat/completions",
        {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        timeout=60,
    )
    return ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""


async def chat_stream(payload: dict) -> AsyncIterator[dict]:
    """逐块产出 oMLX 的 SSE 数据块（已解析成 dict）。"""
    payload = {**payload, "stream": True, "stream_options": {"include_usage": True}}
    timeout = httpx.Timeout(
        connect=10, read=None, write=30, pool=10
    )  # 不限读超时：加载大模型时首字可能要等很久
    async with (
        httpx.AsyncClient(base_url=config.OMLX_URL, timeout=timeout, headers=_headers()) as c,
        c.stream("POST", "/v1/chat/completions", json=payload) as r,
    ):
        if r.status_code != 200:
            raise RuntimeError(f"oMLX {r.status_code}: {(await r.aread()).decode(errors='replace')[:300]}")
        async for line in r.aiter_lines():
            if line.startswith("data:") and line[5:].strip() != "[DONE]":
                with contextlib.suppress(json.JSONDecodeError):
                    yield json.loads(line[5:])
