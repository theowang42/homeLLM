"""homellm 网页后端：面板状态 + 聊天代理 + 聊天记录。"""
import asyncio
import base64
import hashlib
import html
import ipaddress
import json
import mimetypes
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, field_validator

from . import auth, calls, models as mdl, net, omlx, sysinfo, tools
from .store import HOME, Store

WEB = Path(__file__).parent / "web"
CONFIG_PATH = HOME / "config.json"
FILES_DIR = HOME / "files"
MAX_TOOL_ROUNDS = 20
KEEP_FULL_TOOL_RESULTS = 4   # 更早的工具结果裁短，省上下文
TRIMMED_TOOL_CHARS = 1500
# 上传的文件名由服务端生成（内容哈希 + 扩展名）。之后只认这种名字，
# 否则有人把名字写成 /Users/你/.ssh/id_rsa 或 ../password，文件内容就会被贴进对话
FILE_NAME = re.compile(r"[0-9a-f]{20}(\.[a-z0-9]{1,10})?")
TEXT_EXT = set(".txt .md .py .js .ts .json .csv .html .css .sh .yaml .yml .toml .log .xml .sql .go .rs .java .c .cpp .h .swift .rb".split())
TAILNET = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")]
SANDBOX = {"Content-Security-Policy": "sandbox allow-scripts allow-forms allow-popups", "X-Content-Type-Options": "nosniff"}
PAGE = "<p style='font:15px -apple-system,sans-serif;padding:24px;color:#555'>%s</p>"

app = FastAPI(title="homellm")
store = Store()
_stop_flags: set[str] = set()
_tok_cache: dict[tuple, int] = {}
_background: set[asyncio.Task] = set()


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:  # noqa: BLE001
        return {}


def _with_cookie(resp):
    resp.set_cookie(auth.COOKIE, auth.token(), max_age=365 * 86400, httponly=True, samesite="lax")
    return resp


@app.exception_handler(mdl.ModelError)
@app.exception_handler(RuntimeError)
@app.exception_handler(httpx.HTTPError)
async def readable_error(_request, e):
    """给人看的错误原样返回：模型操作出错 400，oMLX 报错沿用它的状态码，连不上或其他 502。"""
    if isinstance(e, httpx.HTTPStatusError):
        return JSONResponse({"detail": e.response.text[:300]}, e.response.status_code)
    if isinstance(e, httpx.HTTPError):
        return JSONResponse({"detail": f"oMLX 连不上：{e}"}, 502)
    return JSONResponse({"detail": str(e)}, 400 if isinstance(e, mdl.ModelError) else 502)


@app.middleware("http")
async def gate(request: Request, call_next):
    try:
        ip = ipaddress.ip_address(request.client.host.split("%")[0])
    except (AttributeError, ValueError):
        ip = None
    local = bool(ip and ip.is_loopback)
    # 局域网关掉时，只放行本机和 Tailscale（WireGuard 加密）
    if load_config().get("lan", True) is False and not (local or ip and any(ip in n for n in TAILNET)):
        return HTMLResponse(PAGE % "局域网访问已关闭，请走 Tailscale。", 403)
    # 别的网站不能借你的浏览器往这里发操作请求
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"detail": "跨站请求"}, 403)
    if request.url.path in ("/login", "/api/login", "/icon.png") or auth.check(request.cookies.get(auth.COOKIE)):
        return await call_next(request)
    # 本机访问（Mac App、本机浏览器）免密码：能坐在这台机器前的人本来就有一切权限。
    # 必须是直连、地址栏写的也是本机——经反向代理转进来的、别的域名解析到 127.0.0.1 的都不算。
    if local and request.url.hostname in ("localhost", "127.0.0.1", "::1") and "x-forwarded-for" not in request.headers:
        return _with_cookie(await call_next(request))
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "需要登录"}, 401)
    return RedirectResponse("/login")


@app.get("/")
@app.get("/login")
@app.get("/icon.png")
async def page(request: Request):
    name = {"/login": "login.html", "/icon.png": "icon.png"}.get(request.url.path, "index.html")
    return FileResponse(WEB / name, headers={"Cache-Control": "no-cache"})  # 改了前端刷新就能看到


class LoginIn(BaseModel):
    password: str


@app.post("/api/login")
async def login(body: LoginIn, request: Request):
    ip = request.client.host if request.client else ""
    if auth.locked(ip):
        raise HTTPException(429, "试错太多次，等一分钟")
    if not auth.verify(body.password, ip):
        raise HTTPException(401, "密码不对")
    return _with_cookie(JSONResponse({"ok": True}))


@app.get("/api/password")
async def api_password():
    """已登录的设备可以看密码，方便给手机输。"""
    return {"password": auth.password()}


class ConfigIn(BaseModel):
    lan: bool


@app.get("/api/config")
async def api_config():
    return {"lan": load_config().get("lan", True)}


@app.post("/api/config")
async def api_config_set(body: ConfigIn):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps({**load_config(), "lan": body.lan}, ensure_ascii=False, indent=2))
    return {"lan": body.lan}


# ---- 面板 ----
@app.get("/api/status")
async def api_status():
    """面板一屏要的全部：服务、内存、模型、最近调用。oMLX 挂了也要能返回。"""
    out = {"omlx": None, "error": None, "memory": sysinfo.memory(), "models": [], "calls": calls.recent(12),
           "now": time.time(), "idle_timeout": omlx.idle_timeout()}
    try:
        st, out["models"] = await asyncio.gather(omlx.status(), omlx.models())
        out["omlx"] = {"version": st.get("version"), "uptime": st.get("uptime_seconds"),
                       "active_requests": st.get("active_requests", 0), "total_requests": st.get("total_requests", 0),
                       "avg_tps": st.get("avg_generation_tps"), "model_memory": st.get("model_memory_used")}
    except Exception as e:  # noqa: BLE001
        out["error"] = f"oMLX 连不上：{e}"
    return out


async def _count(model: str, key: tuple, message: dict) -> int:
    """一条消息占多少 token。按 (模型, 消息 id, 内容长度) 缓存，聊天记录不变就不重算。
    有的聊天模板要求必须有用户消息，所以系统提示和模型回复都搭一条占位的用户消息去数，再减掉占位那条。"""
    async def tokens(key: tuple, messages: list[dict]) -> int:
        if (model, *key) not in _tok_cache:
            _tok_cache[(model, *key)], _tok_cache[(model, "max")] = await omlx.tokenize(model, messages)
        return _tok_cache[(model, *key)]

    if len(_tok_cache) > 20000:
        _tok_cache.clear()
    filler = {"role": "user", "content": "x"}
    if message["role"] == "user":
        return await tokens(key, [message])
    pair = [message, filler] if message["role"] == "system" else [filler, message]
    return max(0, await tokens(key, pair) - await tokens(("filler",), [filler]))


@app.get("/api/context")
async def api_context(model: str, cid: str | None = None, web: bool = False):
    """这个对话现在占多少上下文：系统提示 / 你的消息 / 模型回复，以及模型上限。web：联网时系统提示更长。"""
    out = {"model": model, "max": 0, "system": 0, "user": 0, "assistant": 0}
    try:
        # 没加载就不数：数 token 会让 oMLX 把整个模型拉进内存，打开网页不该有这个副作用
        if any(m["id"] == model and m["loaded"] for m in await omlx.models()):
            prompt = _system_prompt(web)
            out["system"] = await _count(model, ("sys", len(prompt)), {"role": "system", "content": prompt})
            for m in store.messages(cid) if cid else []:
                out[m["role"]] += await _count(model, ("msg", m["id"], len(m["content"])), {"role": m["role"], "content": m["content"]})
            out["max"] = _tok_cache.get((model, "max"), 0)
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
    out["total"] = out["system"] + out["user"] + out["assistant"]
    return out


# ---- 模型 ----
@app.post("/api/models/pull")
async def api_pull(body: dict):
    return mdl.start_pull(str(body.get("repo", "")), body.get("name"))


@app.get("/api/models/pull")
async def api_pull_status():
    return mdl.pull_status()


@app.get("/api/models/{what}")
async def api_hub(what: str, q: str = ""):
    """what = search（要带 q）或 recommend。"""
    if what not in ("search", "recommend") or what == "search" and not q.strip():
        return []
    try:
        return await asyncio.to_thread(*((mdl.search_hub, q) if what == "search" else (mdl.recommend,)))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"HuggingFace 没连上：{e}")


@app.post("/api/models/{model_id}/{action}")
async def api_load(model_id: str, action: str):
    if action not in ("load", "unload"):
        raise HTTPException(404)
    return await getattr(omlx, action)(model_id)


@app.delete("/api/models/{model_id}")
async def api_rm(model_id: str):
    r = await mdl.rm(model_id)
    await mdl.rescan()
    return r


@app.post("/api/omlx/restart")
async def api_omlx_restart():
    await omlx.restart()
    return {"ok": True}


# ---- 会话 ----
class ConvIn(BaseModel):
    title: str | None = None
    model: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


def _conv(conv: dict | None) -> dict:
    if not conv:
        raise HTTPException(404, "没有这个对话")
    return conv


@app.get("/api/conversations")
async def list_convs():
    return store.list_conversations()


@app.post("/api/conversations")
async def new_conv(body: ConvIn):
    return store.create_conversation(body.model)


@app.get("/api/conversations/{cid}")
async def get_conv(cid: str):
    return _conv(store.get_conversation(cid))


@app.patch("/api/conversations/{cid}")
async def patch_conv(cid: str, body: ConvIn):
    return _conv(store.update_conversation(cid, **body.model_dump()))


@app.delete("/api/conversations/{cid}")
async def del_conv(cid: str):
    return _conv(store.delete_conversation(cid) and {"ok": True})


@app.delete("/api/conversations/{cid}/messages/{mid}")
async def delete_from(cid: str, mid: int):
    """删掉这条及之后的消息（编辑用：前端随后把改过的内容当新消息发）。"""
    return {"deleted": store.truncate_from(cid, mid)}


@app.post("/api/conversations/{cid}/stop")
async def stop(cid: str):
    _stop_flags.add(cid)
    return {"ok": True}


# ---- 聊天 ----
class Attachment(BaseModel):
    file: str
    name: str = ""
    type: str = "application/octet-stream"

    @field_validator("file")
    @classmethod
    def _generated_by_us(cls, v: str) -> str:
        if not FILE_NAME.fullmatch(v):
            raise ValueError("附件名不对")
        return v


class ChatIn(BaseModel):
    model: str
    content: str = ""
    thinking: bool = False
    web: bool = True
    attachments: list[Attachment] = []


@app.post("/api/conversations/{cid}/{kind}")
async def chat(cid: str, kind: str, body: ChatIn):
    """kind = chat：存下用户消息再答；regenerate：删掉末尾的模型回复，用同一条用户消息再答一次。"""
    _conv(kind in ("chat", "regenerate") and store.get_conversation(cid))
    if kind == "chat":
        store.add_message(cid, "user", body.content, attachments=[a.model_dump() for a in body.attachments] or None)
    else:
        store.drop_trailing_assistant(cid)
        if not store.messages(cid):
            raise HTTPException(400, "没有可以重答的消息")
    store.update_conversation(cid, model=body.model)
    return StreamingResponse(_stream_reply(cid, body.model, body.thinking, body.web), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _system_prompt(web: bool = False) -> str:
    now = datetime.now().astimezone()
    base = f"现在是 {now:%Y-%m-%d %H:%M}（{now.tzname()}）。用用户的语言回答。"
    return base if not web else base + (
        "\n\n你有两个工具：web_search 搜索，fetch_page 读网页。做需要上网的任务时按这个套路走：\n"
        "1. 不知道网址先 web_search；知道网站就直接 fetch_page 它的首页。\n"
        "2. 页面里的链接写成 [文字](网址)。要进哪个页面，就拿那个网址再调一次 fetch_page，可以连续点很多层，不要只看首页就下结论。\n"
        "3. 页面太长：fetch_page 加 query 只看关键词附近；加 offset 往后翻。\n"
        "4. 没找到就换个入口（站内别的链接、换搜索词、搜「site:域名 关键词」），多试几次再放弃。\n"
        "5. 只根据读到的内容回答，别凭印象补。实在找不到就直说，并列出你看过哪些页面。\n"
        "6. 回答时给出来源链接。")


def _message_for_model(m: dict) -> dict:
    """数据库里的消息 → 发给模型的格式。图片变成 image_url，文本文件直接贴进去。"""
    images, text = [], m["content"] or ""
    for a in m.get("attachments") or []:
        path = _stored_file(a.get("file", ""))
        if path is None:
            continue
        if path.suffix in TEXT_EXT:
            text += f"\n\n[文件 {a.get('name') or path.name}]\n```\n{path.read_text(errors='replace')[:40000]}\n```"
        else:
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            url = f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"
            images.append({"type": "image_url", "image_url": {"url": url}})
    return {"role": m["role"], "content": [*images, {"type": "text", "text": text or "（看图）"}] if images else text}


async def _stream_reply(cid: str, model: str, thinking: bool, web: bool):
    """带全部历史问 oMLX，模型要用工具就执行再问，流式转发，结束（或被打断）时存回复。"""
    messages = [{"role": "system", "content": _system_prompt(web)}, *map(_message_for_model, store.messages(cid))]
    t0, first, usage, stopped, saved = time.time(), None, {}, False, False
    content, reasoning, steps = [], [], []
    _stop_flags.discard(cid)

    def sse(**event):
        return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    def stop_asked():  # 用户点了停止：退出流（到 oMLX 的连接随之关掉，它那边也会停）
        nonlocal stopped
        stopped = stopped or cid in _stop_flags
        _stop_flags.discard(cid)
        return stopped

    def save(stopped):
        nonlocal saved
        if saved or not content:  # 一个字都没出来就停了，不留空消息
            return None
        saved = True
        total, n = time.time() - t0, usage.get("completion_tokens")
        stats = {"model": model, "tokens": n, "prompt_tokens": usage.get("prompt_tokens"),
                 "ttft": round(first, 2) if first is not None else None, "seconds": round(total, 2),
                 "tps": round(n / (total - (first or 0)), 1) if n and total > (first or 0) else None,
                 "steps": steps, "stopped": stopped}
        store.add_message(cid, "assistant", "".join(content), "".join(reasoning) or None, stats)
        return stats

    try:
        for rounds in range(MAX_TOOL_ROUNDS + 1):
            payload = {"model": model, "messages": messages, "chat_template_kwargs": {"enable_thinking": thinking}}
            if web and rounds < MAX_TOOL_ROUNDS:  # 最后一轮不给工具，逼它用已经读到的内容作答
                payload["tools"] = tools.TOOLS
            wanted: dict[int, dict] = {}
            start = len(content)
            async for chunk in omlx.chat_stream(payload):
                if stop_asked():
                    break
                usage = chunk.get("usage") or usage
                for delta in [c.get("delta") or {} for c in chunk.get("choices") or []]:
                    for key, kind, parts in (("reasoning_content", "r", reasoning), ("content", "c", content)):
                        if delta.get(key):
                            first = first if first is not None else time.time() - t0
                            parts.append(delta[key])
                            yield sse(t=kind, d=delta[key])
                    for tc in delta.get("tool_calls") or []:
                        call = wanted.setdefault(tc.get("index", 0), {"id": None, "name": "", "args": ""})
                        fn = tc.get("function") or {}
                        call.update(id=tc.get("id") or call["id"], name=fn.get("name") or call["name"],
                                    args=call["args"] + (fn.get("arguments") or ""))
            if stopped or not wanted:
                break
            todo = [wanted[k] for k in sorted(wanted)]
            for i, c in enumerate(todo):
                c["id"] = c["id"] or f"call_{rounds}_{i}"
            messages.append({"role": "assistant", "content": "".join(content[start:]) or None, "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["args"] or "{}"}} for c in todo]})
            for c in todo:
                try:
                    args = json.loads(c["args"] or "{}")
                except json.JSONDecodeError:
                    args = {}
                args = args if isinstance(args, dict) else {}
                desc = tools.describe(c["name"], args)
                steps.append(desc)
                yield sse(t="tool", d=desc)
                result = "已停止" if stop_asked() else await tools.run_tool(c["name"], args)
                yield sse(t="tool_done", d=desc)
                messages.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": result})
            if stopped:
                break
            # 只保留最近几条工具结果的全文，更早的裁短，免得十几轮下来上下文爆掉
            for m in [m for m in messages if m["role"] == "tool"][:-KEEP_FULL_TOOL_RESULTS]:
                if len(m["content"]) > TRIMMED_TOOL_CHARS:
                    m["content"] = m["content"][:TRIMMED_TOOL_CHARS] + "\n[…早先的结果已裁短，需要可再读一次]"
    except (asyncio.CancelledError, GeneratorExit):
        save(True)  # 浏览器断开了，把已经生成的部分存下来
        raise
    except Exception as e:  # noqa: BLE001
        yield sse(t="error", d=str(e))
    if content:
        yield sse(t="done", stats=save(stopped))
        task = asyncio.create_task(_auto_title(cid, model))
        _background.add(task)
        task.add_done_callback(_background.discard)


async def _auto_title(cid: str, model: str):
    """第一轮聊完，让模型起个短标题（像 Claude 那样），而不是把第一句原样当标题。"""
    conv = store.get_conversation(cid)
    msgs = conv["messages"] if conv else []
    first_user = next((m for m in msgs if m["role"] == "user"), None)
    if not first_user or sum(m["role"] == "assistant" for m in msgs) != 1:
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


# ---- 附件 ----
@app.post("/api/upload")
async def upload(file: UploadFile):
    data = await file.read()
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(413, "文件太大（25MB 以内）")
    ctype = file.content_type or mimetypes.guess_type(file.filename or "")[0] or "application/octet-stream"
    ext = Path(file.filename or "").suffix.lower()
    if ext not in TEXT_EXT:
        if not ctype.startswith("image/"):
            raise HTTPException(415, "只支持图片和文本类文件（PDF 暂不支持）")
        ext = mimetypes.guess_extension(ctype) or ""   # 图片的扩展名按类型定，不信文件名
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(data).hexdigest()[:20] + ext
    (FILES_DIR / name).write_bytes(data)
    return {"file": name, "name": file.filename, "type": ctype}


def _stored_file(name: str) -> Path | None:
    """名字是上传时生成的、且文件还在，才返回路径。"""
    path = FILES_DIR / name
    return path if FILE_NAME.fullmatch(name) and path.is_file() else None


@app.get("/api/files/{name}")
async def get_file(name: str):
    path = _stored_file(name)
    if path is None:
        raise HTTPException(404)
    return FileResponse(path, headers=SANDBOX)  # 上传的 html / svg 里的脚本不许在本站的身份下跑


# ---- 内置浏览器 ----
_VIEW_INJECT = """<base href="%s"><style>html{scroll-behavior:auto}</style>
<script>
// 内置浏览器：点链接告诉外面那层，由它经代理重新打开，否则会撞上网站的禁止嵌入
document.addEventListener('click',function(e){var a=e.target.closest&&e.target.closest('a[href]');if(!a)return;
  var u=a.href;if(!/^https?:/.test(u))return;e.preventDefault();parent.postMessage({homellm:'nav',url:u},'*');},true);
</script>"""


@app.get("/api/view")
async def api_view(url: str):
    """代为抓取网页，去掉"禁止嵌入"的头，补上 <base>，让它能在 iframe 里显示。
    返回的页面带 sandbox：它的脚本拿不到本站的 cookie，也调不了本站的接口。"""
    try:
        r = await net.fetch(url)
    except (httpx.HTTPError, net.FetchError, OSError) as e:
        return HTMLResponse(PAGE % f"打不开：{html.escape(str(e))}", 502, headers=SANDBOX)
    if r.text is None or "html" not in r.content_type:
        return RedirectResponse(r.url)   # 图片、PDF 这类交给浏览器自己打开，不经过这台机器下载
    page = re.sub(r"<meta[^>]+http-equiv=[\"']?content-security-policy[^>]*>", "", r.text, flags=re.I)
    inject = _VIEW_INJECT % html.escape(r.url)
    head = re.search(r"<head[^>]*>", page, flags=re.I)
    cut = head.end() if head else 0
    return HTMLResponse(page[:cut] + inject + page[cut:], headers={**SANDBOX, "Cache-Control": "no-store"})
