"""homellm 网页后端：面板状态 + 聊天代理 + 聊天记录。"""
import asyncio
import base64
import hashlib
import json
import mimetypes
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from . import auth, calls, models as mdl, omlx, sysinfo, tools
from .store import HOME, Store

WEB = Path(__file__).parent / "web"
app = FastAPI(title="homellm")
store = Store()


LOGIN_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>homeLLM · 登录</title>
<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f6f6f4;font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;color:#1f1f1f}
.card{background:#fff;border:1px solid #e7e7e4;border-radius:14px;padding:28px 28px 24px;width:min(92vw,360px)}h1{font-size:18px;margin:0 0 4px}p{margin:0 0 18px;color:#8a8a85;font-size:13px}
input{width:100%;box-sizing:border-box;font:inherit;padding:10px 12px;border:1px solid #d9d9d5;border-radius:10px;outline:0}input:focus{border-color:#8a8a85}
button{margin-top:12px;width:100%;font:inherit;padding:10px;border:0;border-radius:10px;background:#2b2b2b;color:#fff;cursor:pointer}.err{color:#c73a3a;font-size:13px;margin-top:10px;min-height:1.2em}</style></head>
<body><form class="card" id="f"><h1>homeLLM</h1><p>这台机器的家庭模型服务器。输入密码进入。</p>
<input type="password" id="pw" placeholder="密码" autocomplete="current-password" autofocus><button>进入</button><div class="err" id="err"></div></form>
<script>document.getElementById('f').onsubmit=async e=>{e.preventDefault();const r=await fetch('/api/login',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({password:document.getElementById('pw').value})});
if(r.ok)location.href='/';else document.getElementById('err').textContent='密码不对';};</script></body></html>"""


CONFIG_PATH = HOME / "config.json"


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:  # noqa: BLE001
        return {}


def save_config(d: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(d, ensure_ascii=False, indent=2))


def _is_private_ok(ip: str) -> bool:
    """局域网关掉时，只放行本机和 Tailscale（100.64.0.0/10，WireGuard 加密）。"""
    import ipaddress
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    return a.is_loopback or a in ipaddress.ip_network("100.64.0.0/10") or a in ipaddress.ip_network("fd7a:115c:a1e0::/48")


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if load_config().get("lan", True) is False:
        ip = request.client.host if request.client else ""
        if not _is_private_ok(ip):
            return HTMLResponse("<p style='font:15px -apple-system,sans-serif;padding:24px'>局域网访问已关闭，请走 Tailscale。</p>", status_code=403)
    if path in ("/login", "/api/login") or auth.check(request.cookies.get(auth.COOKIE)):
        return await call_next(request)
    # 本机访问（Mac App、本机浏览器）免密码：能坐在这台机器前的人本来就有一切权限
    ip = request.client.host if request.client else ""
    if ip in ("127.0.0.1", "::1"):
        resp = await call_next(request)
        resp.set_cookie(auth.COOKIE, auth.token(), max_age=365 * 86400, httponly=True, samesite="lax")
        return resp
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


@app.get("/api/password")
async def api_password(request: Request):
    """已登录的设备可以看密码，方便给手机输。"""
    return {"password": auth.password()}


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
    attachments: list[dict] = []


class RegenIn(BaseModel):
    model: str
    thinking: bool = False
    web: bool = True


MAX_TOOL_ROUNDS = 20
KEEP_FULL_TOOL_RESULTS = 4   # 更早的工具结果裁短，省上下文
TRIMMED_TOOL_CHARS = 1500
FILES_DIR = HOME / "files"
_stop_flags: set[str] = set()
TEXT_EXT = {".txt", ".md", ".py", ".js", ".ts", ".json", ".csv", ".html", ".css", ".sh", ".yaml", ".yml", ".toml", ".log", ".xml", ".sql", ".go", ".rs", ".java", ".c", ".cpp", ".h", ".swift", ".rb"}


def _system_prompt(web: bool = False) -> str:
    now = datetime.now().astimezone()
    base = f"现在是 {now:%Y-%m-%d %H:%M}（{now.tzname()}）。用用户的语言回答。"
    if not web:
        return base
    return base + (
        "\n\n你有两个工具：web_search 搜索，fetch_page 读网页。做需要上网的任务时按这个套路走：\n"
        "1. 不知道网址先 web_search；知道网站就直接 fetch_page 它的首页。\n"
        "2. 页面里的链接写成 [文字](网址)。要进哪个页面，就拿那个网址再调一次 fetch_page，可以连续点很多层，不要只看首页就下结论。\n"
        "3. 页面太长：fetch_page 加 query 只看关键词附近；加 offset 往后翻。\n"
        "4. 没找到就换个入口（站内别的链接、换搜索词、搜「site:域名 关键词」），多试几次再放弃。\n"
        "5. 只根据读到的内容回答，别凭印象补。实在找不到就直说，并列出你看过哪些页面。\n"
        "6. 回答时给出来源链接。")


def _message_for_model(m: dict) -> dict:
    """数据库里的消息 → 发给模型的格式。图片变成 image_url，文本文件直接贴进去。"""
    atts = m.get("attachments") or []
    if not atts:
        return {"role": m["role"], "content": m["content"]}
    parts, extra = [], []
    for a in atts:
        path = FILES_DIR / a["file"]
        if not path.exists():
            continue
        if a["type"].startswith("image/"):
            b64 = base64.b64encode(path.read_bytes()).decode()
            parts.append({"type": "image_url", "image_url": {"url": f"data:{a['type']};base64,{b64}"}})
        else:
            try:
                extra.append(f"\n\n[文件 {a['name']}]\n```\n{path.read_text(errors='replace')[:40000]}\n```")
            except Exception:  # noqa: BLE001
                continue
    text = (m["content"] or "") + "".join(extra)
    if parts:
        parts.append({"type": "text", "text": text or "（看图）"})
        return {"role": m["role"], "content": parts}
    return {"role": m["role"], "content": text}


def _trim_old_tool_results(messages: list[dict]) -> None:
    """只保留最近几条工具结果的全文，更早的裁短，免得十几轮下来上下文爆掉。"""
    idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    for i in idx[:-KEEP_FULL_TOOL_RESULTS]:
        c = messages[i]["content"]
        if len(c) > TRIMMED_TOOL_CHARS:
            messages[i]["content"] = c[:TRIMMED_TOOL_CHARS] + "\n[…早先的结果已裁短，需要可再读一次]"


async def _stream_reply(cid: str, model: str, thinking: bool, web: bool):
    """带全部历史问 oMLX，模型要用工具就执行再问，流式转发，结束（或被打断）时存回复。"""
    messages = [{"role": "system", "content": _system_prompt(web)}]
    messages += [_message_for_model(m) for m in store.messages(cid)]

    def sse(obj):
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    t0 = time.time()
    first = None
    content, reasoning, steps = [], [], []
    usage = None
    rounds = 0
    saved = False
    stopped = False
    _stop_flags.discard(cid)

    def save(stopped=False):
        nonlocal saved
        if saved:
            return
        saved = True
        if not content:
            return  # 一个字都没出来就停了，不留空消息
        total = time.time() - t0
        n = (usage or {}).get("completion_tokens")
        stats = {"model": model, "tokens": n, "prompt_tokens": (usage or {}).get("prompt_tokens"),
                 "ttft": round(first, 2) if first is not None else None, "seconds": round(total, 2),
                 "tps": round(n / (total - (first or 0)), 1) if n and total > (first or 0) else None,
                 "steps": steps, "stopped": stopped}
        store.add_message(cid, "assistant", "".join(content), "".join(reasoning) or None, stats)
        return stats

    try:
        while True:
            payload = {"model": model, "messages": messages,
                       "chat_template_kwargs": {"enable_thinking": thinking}}
            if web:
                payload["tools"] = tools.TOOLS
            calls_acc: dict[int, dict] = {}
            round_text = []
            async for chunk in omlx.chat_stream(payload):
                if cid in _stop_flags:
                    # 用户点了停止：退出流（上下文退出会关掉到 oMLX 的连接，它那边也会停）
                    stopped = True
                    _stop_flags.discard(cid)
                    break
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
                        slot = calls_acc.setdefault(tc.get("index", 0), {"id": None, "name": "", "args": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] = fn["name"]
                        if fn.get("arguments"):
                            slot["args"] += fn["arguments"]
            if stopped or not calls_acc or rounds >= MAX_TOOL_ROUNDS:
                break
            rounds += 1
            tool_calls = []
            for i, c in sorted(calls_acc.items()):
                c["id"] = c["id"] or f"call_{rounds}_{i}"
                tool_calls.append({"id": c["id"], "type": "function",
                                   "function": {"name": c["name"], "arguments": c["args"] or "{}"}})
            messages.append({"role": "assistant", "content": "".join(round_text) or None, "tool_calls": tool_calls})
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
                messages.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": result})
            _trim_old_tool_results(messages)
    except (asyncio.CancelledError, GeneratorExit):
        # 用户点了停止（浏览器断开），把已经生成的部分存下来
        save(stopped=True)
        raise
    except Exception as e:  # noqa: BLE001
        yield sse({"t": "error", "d": str(e)})
        if not content:
            return
    stats = save(stopped=stopped)
    yield sse({"t": "done", "stats": stats})
    asyncio.create_task(_auto_title(cid, model))


async def _auto_title(cid: str, model: str, force: bool = False):
    """第一轮聊完，让模型起个短标题（像 Claude 那样），而不是把第一句原样当标题。"""
    conv = store.get_conversation(cid)
    if not conv:
        return
    msgs = conv["messages"]
    first_user = next((m for m in msgs if m["role"] == "user"), None)
    if not first_user:
        return
    if not force:
        if sum(1 for m in msgs if m["role"] == "assistant") != 1:
            return
        if conv["title"] != (first_user["content"].strip().replace("\n", " ")[:30] or "新对话"):
            return  # 用户自己改过名，别动
    excerpt = "\n".join(f"{'用户' if m['role'] == 'user' else '助手'}：{(m['content'] or '')[:400]}" for m in msgs[:2])
    try:
        t = await omlx.chat_once(model, [
            {"role": "system", "content": "给下面这段对话起一个标题。要求：不超过 12 个字，名词短语，不要标点，不要引号，不要解释，只输出标题本身。用对话的语言。"},
            {"role": "user", "content": excerpt}], max_tokens=30)
    except Exception:  # noqa: BLE001
        return
    t = t.strip().strip('"“”《》「」').split("\n")[0].strip()
    if 1 <= len(t) <= 30:
        store.update_conversation(cid, title=t)


def _streaming(gen):
    return StreamingResponse(gen, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/conversations/{cid}/chat")
async def chat(cid: str, body: ChatIn):
    if not store.get_conversation(cid):
        raise HTTPException(404, "没有这个对话")
    store.add_message(cid, "user", body.content, attachments=body.attachments or None)
    store.set_model(cid, body.model)
    return _streaming(_stream_reply(cid, body.model, body.thinking, body.web))


@app.post("/api/conversations/{cid}/stop")
async def stop(cid: str):
    _stop_flags.add(cid)
    return {"ok": True}


@app.post("/api/conversations/{cid}/regenerate")
async def regenerate(cid: str, body: RegenIn):
    """删掉末尾的模型回复，用同一条用户消息再答一次。"""
    if not store.get_conversation(cid):
        raise HTTPException(404, "没有这个对话")
    store.drop_trailing_assistant(cid)
    msgs = store.messages(cid)
    if not msgs or msgs[-1]["role"] != "user":
        raise HTTPException(400, "没有可以重答的消息")
    store.set_model(cid, body.model)
    return _streaming(_stream_reply(cid, body.model, body.thinking, body.web))


@app.delete("/api/conversations/{cid}/messages/{mid}")
async def delete_from(cid: str, mid: int):
    """删掉这条及之后的消息（编辑用：前端随后把改过的内容当新消息发）。"""
    n = store.truncate_from(cid, mid)
    return {"deleted": n}


# ---- 附件 ----
@app.post("/api/upload")
async def upload(file: UploadFile):
    data = await file.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "文件太大（25MB 以内）")
    ctype = file.content_type or mimetypes.guess_type(file.filename or "")[0] or "application/octet-stream"
    ext = os.path.splitext(file.filename or "")[1].lower()
    if not ctype.startswith("image/") and ext not in TEXT_EXT:
        raise HTTPException(415, "只支持图片和文本类文件（PDF 暂不支持）")
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(data).hexdigest()[:20] + (ext or mimetypes.guess_extension(ctype) or "")
    (FILES_DIR / name).write_bytes(data)
    return {"file": name, "name": file.filename, "type": ctype, "size": len(data), "url": f"/api/files/{name}"}


@app.get("/api/files/{name}")
async def get_file(name: str):
    if "/" in name or ".." in name:
        raise HTTPException(400)
    p = FILES_DIR / name
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


# ---- 模型：网页里下载 / 删除 ----
class PullIn(BaseModel):
    repo: str
    name: str | None = None


@app.post("/api/models/pull")
async def api_pull(body: PullIn):
    try:
        job = mdl.start_pull(body.repo, body.name)
    except mdl.ModelError as e:
        raise HTTPException(400, str(e))
    return job


@app.get("/api/models/search")
async def api_search(q: str):
    if not q.strip():
        return []
    try:
        return await asyncio.to_thread(mdl.search_hub, q)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"搜索失败：{e}")


@app.get("/api/models/recommend")
async def api_recommend():
    try:
        return await asyncio.to_thread(mdl.recommend)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"拉推荐失败：{e}")


@app.get("/api/models/pull")
async def api_pull_status():
    return mdl.pull_status()


@app.delete("/api/models/{model_id}")
async def api_rm(model_id: str):
    try:
        r = await mdl.rm(model_id)
        await mdl.rescan()
    except mdl.ModelError as e:
        raise HTTPException(400, str(e))
    return r


# ---- oMLX 重启 / 访问范围 ----
@app.post("/api/omlx/restart")
async def api_omlx_restart():
    uid = os.getuid()
    r = subprocess.run(["launchctl", "kickstart", "-k", f"gui/{uid}/sh.brew.omlx"], capture_output=True, text=True)
    if r.returncode != 0:
        r = subprocess.run(["brew", "services", "restart", "jundot/omlx/omlx"], capture_output=True, text=True)
        if r.returncode != 0:
            raise HTTPException(500, (r.stderr or r.stdout).strip()[:300])
    for _ in range(60):
        await asyncio.sleep(1)
        try:
            await omlx.status()
            return {"ok": True}
        except Exception:  # noqa: BLE001
            continue
    raise HTTPException(504, "重启后 60 秒内没起来，看 ~/.omlx/logs/server.log")


class LanIn(BaseModel):
    lan: bool


@app.get("/api/config")
async def api_config():
    c = load_config()
    return {"lan": c.get("lan", True)}


@app.post("/api/config")
async def api_config_set(body: LanIn):
    c = load_config()
    c["lan"] = body.lan
    save_config(c)
    return {"lan": body.lan}
