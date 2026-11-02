"""homellm 网页后端：面板状态 + 聊天代理 + 聊天记录。"""
import asyncio
import json
import time
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from . import auth, calls, omlx, sysinfo, tools
from .store import Store

WEB = Path(__file__).parent / "web"
app = FastAPI(title="homellm")
store = Store()


LOGIN_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>homellm · 登录</title>
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f6f6f4;font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;color:#1f1f1f}
.card{background:#fff;border:1px solid #e7e7e4;border-radius:14px;padding:28px 28px 24px;width:min(92vw,360px)}h1{font-size:18px;margin:0 0 4px}p{margin:0 0 18px;color:#8a8a85;font-size:13px}
input{width:100%;box-sizing:border-box;font:inherit;padding:10px 12px;border:1px solid #d9d9d5;border-radius:10px;outline:0}input:focus{border-color:#8a8a85}
button{margin-top:12px;width:100%;font:inherit;padding:10px;border:0;border-radius:10px;background:#2b2b2b;color:#fff;cursor:pointer}.err{color:#c73a3a;font-size:13px;margin-top:10px;min-height:1.2em}</style></head>
<body><form class="card" id="f"><h1>homellm</h1><p>这台机器的家庭模型服务器。输入密码进入。</p>
<input type="password" id="pw" placeholder="密码" autocomplete="current-password" autofocus><button>进入</button><div class="err" id="err"></div></form>
<script>document.getElementById('f').onsubmit=async e=>{e.preventDefault();const r=await fetch('/api/login',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({password:document.getElementById('pw').value})});
if(r.ok)location.href='/';else document.getElementById('err').textContent='密码不对';};</script></body></html>"""


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if path in ("/login", "/api/login") or auth.check(request.cookies.get(auth.COOKIE)):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "需要登录"}, status_code=401)
    return RedirectResponse("/login")


@app.get("/login")
async def login_page():
    return HTMLResponse(LOGIN_HTML)


class LoginIn(BaseModel):
    password: str


@app.post("/api/login")
async def login(body: LoginIn):
    if not auth.verify(body.password):
        raise HTTPException(401, "密码不对")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE, auth.token(), max_age=365 * 86400, httponly=True, samesite="lax")
    return resp


@app.post("/api/logout")
async def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


@app.get("/")
async def index():
    # 不让浏览器缓存页面，改了前端刷新就能看到
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})


_tok_cache: dict[tuple, int] = {}


async def _count(model: str, key: tuple, messages: list[dict]) -> tuple[int, int]:
    """按 (模型, 消息id, 内容长度) 缓存 token 数，聊天记录不变就不重算。"""
    k = (model, *key)
    n, mx = _tok_cache.get(k), 0
    if n is None:
        n, mx = await omlx.tokenize(model, messages)
        _tok_cache[k] = n
        _tok_cache[(model, "max")] = mx
    return n, _tok_cache.get((model, "max"), 0)


@app.get("/api/context")
async def api_context(model: str, cid: str | None = None):
    """这个对话现在占多少上下文：系统提示 / 你的消息 / 模型回复，以及模型上限。"""
    sysmsg = {"role": "system", "content": _system_prompt()}
    out = {"model": model, "max": 0, "system": 0, "user": 0, "assistant": 0, "messages": 0}
    try:
        out["system"], out["max"] = await _count(model, ("sys", len(sysmsg["content"])), [sysmsg])
        if cid:
            for m in store.messages(cid):
                n, mx = await _count(model, ("msg", m["id"], len(m["content"])),
                                     [{"role": m["role"], "content": m["content"]}])
                out[m["role"]] = out.get(m["role"], 0) + n
                out["messages"] += 1
                out["max"] = out["max"] or mx
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
    out["total"] = out["system"] + out["user"] + out["assistant"]
    return out


_VIEW_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
_VIEW_INJECT = """<base href="%s"><style>html{scroll-behavior:auto}</style>
<script>
// 内置浏览器：点链接告诉外面那层，由它经代理重新打开，否则会撞上网站的禁止嵌入
document.addEventListener('click',function(e){var a=e.target.closest&&e.target.closest('a[href]');if(!a)return;
  var u=a.href;if(!/^https?:/.test(u))return;e.preventDefault();parent.postMessage({homellm:'nav',url:u},'*');},true);
</script>"""


@app.get("/api/view")
async def api_view(url: str):
    """内置浏览器用：代为抓取网页，去掉"禁止嵌入"的头，补上 <base>，让它能在 iframe 里显示。"""
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "只支持 http/https")
    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=True,
                                     headers={"User-Agent": _VIEW_UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}) as c:
            r = await c.get(url)
    except httpx.HTTPError as e:
        return HTMLResponse(f"<p style='font:15px -apple-system,sans-serif;padding:24px;color:#555'>打不开：{e}</p>", status_code=502)
    ctype = r.headers.get("content-type", "")
    if "html" not in ctype:
        return RedirectResponse(str(r.url))
    html = r.text
    final = str(r.url)
    import re as _re
    html = _re.sub(r"<meta[^>]+http-equiv=[\"']?content-security-policy[^>]*>", "", html, flags=_re.I)
    inject = _VIEW_INJECT % final.replace('"', "&quot;")
    m = _re.search(r"<head[^>]*>", html, flags=_re.I)
    html = html[:m.end()] + inject + html[m.end():] if m else inject + html
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "X-Final-Url": final})


@app.get("/api/status")
async def api_status():
    """面板一屏要的全部：服务、内存、模型、最近调用。oMLX 挂了也要能返回。"""
    out = {"omlx": None, "error": None, "memory": sysinfo.memory(),
           "models": [], "calls": calls.recent(30), "now": time.time()}
    try:
        st, ms = await asyncio.gather(omlx.status(), omlx.models())
        out["omlx"] = {
            "version": st.get("version"),
            "uptime": st.get("uptime_seconds"),
            "active_requests": st.get("active_requests", 0),
            "total_requests": st.get("total_requests", 0),
            "avg_tps": st.get("avg_generation_tps"),
            "model_memory": st.get("model_memory_used"),
            "model_memory_max": st.get("model_memory_max"),
        }
        out["models"] = ms
    except Exception as e:  # noqa: BLE001
        out["error"] = f"oMLX 连不上：{e}"
    return out


@app.post("/api/models/{model_id}/load")
async def api_load(model_id: str):
    try:
        return await omlx.load(model_id)
    except httpx.HTTPStatusError as e:
        raise HTTPException(e.response.status_code, e.response.text[:300])


@app.post("/api/models/{model_id}/unload")
async def api_unload(model_id: str):
    try:
        return await omlx.unload(model_id)
    except httpx.HTTPStatusError as e:
        raise HTTPException(e.response.status_code, e.response.text[:300])


# ---- 会话 ----
class NewConv(BaseModel):
    model: str | None = None


@app.get("/api/conversations")
async def list_convs():
    return store.list_conversations()


@app.post("/api/conversations")
async def new_conv(body: NewConv):
    return store.create_conversation(body.model)


@app.get("/api/conversations/{cid}")
async def get_conv(cid: str):
    conv = store.get_conversation(cid)
    if not conv:
        raise HTTPException(404, "没有这个对话")
    return conv


class ConvPatch(BaseModel):
    title: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


@app.patch("/api/conversations/{cid}")
async def patch_conv(cid: str, body: ConvPatch):
    conv = store.update_conversation(cid, title=body.title, pinned=body.pinned, archived=body.archived)
    if not conv:
        raise HTTPException(404, "没有这个对话")
    return conv


@app.delete("/api/conversations/{cid}")
async def del_conv(cid: str):
    if not store.delete_conversation(cid):
        raise HTTPException(404, "没有这个对话")
    return {"ok": True}


class ChatIn(BaseModel):
    content: str
    model: str
    thinking: bool = False
    web: bool = True


MAX_TOOL_ROUNDS = 5


def _system_prompt() -> str:
    now = datetime.now().astimezone()
    return (f"现在是 {now:%Y-%m-%d %H:%M}（{now.tzname()}）。用用户的语言回答。"
            "需要最新信息或不确定的事实时用 web_search；引用网页时给出链接。")


@app.post("/api/conversations/{cid}/chat")
async def chat(cid: str, body: ChatIn):
    """存用户消息 → 带历史问 oMLX → 模型要用工具就执行再问 → 流式转发 → 存回复。"""
    conv = store.get_conversation(cid)
    if not conv:
        raise HTTPException(404, "没有这个对话")
    store.add_message(cid, "user", body.content)
    store.set_model(cid, body.model)
    messages = [{"role": "system", "content": _system_prompt()}]
    messages += [{"role": m["role"], "content": m["content"]} for m in store.messages(cid)]

    async def gen():
        def sse(obj):
            return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

        t0 = time.time()
        first = None
        content, reasoning, steps = [], [], []
        usage = None
        rounds = 0
        try:
            while True:
                payload = {
                    "model": body.model,
                    "messages": messages,
                    "chat_template_kwargs": {"enable_thinking": body.thinking},
                }
                if body.web:
                    payload["tools"] = tools.TOOLS
                calls_acc: dict[int, dict] = {}
                round_text = []
                async for chunk in omlx.chat_stream(payload):
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    for ch in chunk.get("choices") or []:
                        d = ch.get("delta") or {}
                        if d.get("reasoning_content"):
                            if first is None:
                                first = time.time() - t0
                            reasoning.append(d["reasoning_content"])
                            yield sse({"t": "r", "d": d["reasoning_content"]})
                        if d.get("content"):
                            if first is None:
                                first = time.time() - t0
                            content.append(d["content"])
                            round_text.append(d["content"])
                            yield sse({"t": "c", "d": d["content"]})
                        for tc in d.get("tool_calls") or []:
                            slot = calls_acc.setdefault(tc.get("index", 0),
                                                        {"id": None, "name": "", "args": ""})
                            if tc.get("id"):
                                slot["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                slot["name"] = fn["name"]
                            if fn.get("arguments"):
                                slot["args"] += fn["arguments"]
                if not calls_acc or rounds >= MAX_TOOL_ROUNDS:
                    break
                rounds += 1
                tool_calls = []
                for i, c in sorted(calls_acc.items()):
                    c["id"] = c["id"] or f"call_{rounds}_{i}"
                    tool_calls.append({"id": c["id"], "type": "function",
                                       "function": {"name": c["name"], "arguments": c["args"] or "{}"}})
                messages.append({"role": "assistant", "content": "".join(round_text) or None,
                                 "tool_calls": tool_calls})
                for c in [calls_acc[k] for k in sorted(calls_acc)]:
                    try:
                        args = json.loads(c["args"]) if c["args"] else {}
                    except json.JSONDecodeError:
                        args = {}
                    desc = tools.describe(c["name"], args)
                    steps.append(desc)
                    yield sse({"t": "tool", "d": desc})
                    result = await tools.run_tool(c["name"], args)
                    yield sse({"t": "tool_done", "d": desc, "n": len(result)})
                    messages.append({"role": "tool", "tool_call_id": c["id"],
                                     "name": c["name"], "content": result})
        except Exception as e:  # noqa: BLE001
            yield sse({"t": "error", "d": str(e)})
            if not content:
                return
        total = time.time() - t0
        n = (usage or {}).get("completion_tokens")
        stats = {
            "model": body.model,
            "tokens": n,
            "prompt_tokens": (usage or {}).get("prompt_tokens"),
            "ttft": round(first, 2) if first is not None else None,
            "seconds": round(total, 2),
            "tps": round(n / (total - (first or 0)), 1) if n and total > (first or 0) else None,
            "steps": steps,
        }
        store.add_message(cid, "assistant", "".join(content), "".join(reasoning) or None, stats)
        yield sse({"t": "done", "stats": stats})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
