"""网页后端（FastAPI）：门禁 + 一组很薄的路由，具体的事都交给别的模块。

门禁       gate()：局域网开关、跨站请求、登录
页面       / /login /icon.png /app.css /js/*.js
登录设置   /api/login  /api/password  /api/config
面板       /api/status  /api/context
模型       /api/models/…  /api/omlx/restart        → models.py / hub.py / omlx.py
对话       /api/conversations/…                    → store.py / chat.py
附件       /api/upload  /api/files/{name}          → attachments.py
内置浏览器 /api/view                               → net.py
"""

import asyncio
import html
import ipaddress
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel

from .. import config, sysinfo
from ..engine import calls, hub, models, omlx
from . import attachments, auth, chat, net
from .attachments import Attachment
from .store import Store

STATIC_DIR = Path(__file__).parent / "static"  # 前端文件
STATIC = {
    "/": "index.html",
    "/login": "login.html",
    "/icon.png": "icon.png",
    "/app.css": "app.css",
}
PUBLIC = ("/login", "/api/login", "/icon.png")  # 不登录也能访问
TAILNET = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")]
# 用户上传的文件、代理来的网页都带上这个头：里面的脚本在一个空白身份下跑，碰不到本站的 cookie 和接口
SANDBOX = {
    "Content-Security-Policy": "sandbox allow-scripts allow-forms allow-popups",
    "X-Content-Type-Options": "nosniff",
}
NOTICE = "<p style='font:15px -apple-system,sans-serif;padding:24px;color:#555'>%s</p>"

app = FastAPI(title="homellm")
store = Store()


# ---------- 门禁 ----------
@app.middleware("http")
async def gate(request: Request, call_next):
    try:
        ip = ipaddress.ip_address(request.client.host.split("%")[0])
    except (AttributeError, ValueError):
        ip = None
    local = bool(ip and ip.is_loopback)
    # 1. 局域网关掉时，只放行本机和 Tailscale（WireGuard 加密）
    if config.settings().get("lan", True) is False and not (local or ip and any(ip in n for n in TAILNET)):
        return HTMLResponse(NOTICE % "局域网访问已关闭，请走 Tailscale。", 403)
    # 2. 别的网站不能借你的浏览器往这里发操作请求
    origin = request.headers.get("origin")
    if (
        request.method not in ("GET", "HEAD")
        and origin
        and urlsplit(origin).netloc != request.headers.get("host")
    ):
        return JSONResponse({"detail": "跨站请求"}, 403)
    # 3. 登录过的放行
    if request.url.path in PUBLIC or auth.check(request.cookies.get(auth.COOKIE)):
        return await call_next(request)
    # 4. 本机直连免密码（Mac App、本机浏览器）：坐在这台机器前的人本来就有一切权限。
    #    地址栏写的也必须是本机；经反向代理转进来的、别的域名解析到 127.0.0.1 的都不算。
    if (
        local
        and request.url.hostname in ("localhost", "127.0.0.1", "::1")
        and "x-forwarded-for" not in request.headers
    ):
        return _with_cookie(await call_next(request))
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "需要登录"}, 401)
    return RedirectResponse("/login")


def _with_cookie(response):
    response.set_cookie(auth.COOKIE, auth.token(), max_age=365 * 86400, httponly=True, samesite="lax")
    return response


# 出错时给人看得懂的话：用户操作不对 400，oMLX 报错沿用它的状态码，连不上或其他 502
@app.exception_handler(models.ModelError)
@app.exception_handler(attachments.AttachmentError)
@app.exception_handler(RuntimeError)
@app.exception_handler(httpx.HTTPError)
async def readable_error(_request, e):
    if isinstance(e, httpx.HTTPStatusError):
        return JSONResponse({"detail": e.response.text[:300]}, e.response.status_code)
    if isinstance(e, httpx.HTTPError):
        return JSONResponse({"detail": f"oMLX 连不上：{e}"}, 502)
    return JSONResponse(
        {"detail": str(e)}, 400 if isinstance(e, (models.ModelError, attachments.AttachmentError)) else 502
    )


# ---------- 页面 ----------
@app.get("/")
@app.get("/login")
@app.get("/icon.png")
@app.get("/app.css")
async def static(request: Request):
    return _static(STATIC_DIR / STATIC[request.url.path])


@app.get("/js/{name}")
async def script(name: str):
    """前端的 ES 模块。名字只认小写字母加 .js，拼不出 static/js 以外的路径。"""
    if not re.fullmatch(r"[a-z]+\.js", name) or not (STATIC_DIR / "js" / name).is_file():
        raise HTTPException(404)
    return _static(STATIC_DIR / "js" / name)


def _static(path: Path) -> FileResponse:
    return FileResponse(path, headers={"Cache-Control": "no-cache"})  # 改了前端刷新就能看到


# ---------- 登录和设置 ----------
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
async def show_password():
    """已登录的设备可以看密码，方便给手机输。"""
    return {"password": auth.password()}


class SettingsIn(BaseModel):
    lan: bool


@app.get("/api/config")
async def get_settings():
    return {"lan": config.settings().get("lan", True)}


@app.post("/api/config")
async def set_settings(body: SettingsIn):
    return {"lan": config.save_settings(lan=body.lan)["lan"]}


# ---------- 面板 ----------
@app.get("/api/status")
async def status():
    """面板一屏要的全部：服务、内存、模型、最近调用。oMLX 挂了也要能返回。"""
    out = {
        "omlx": None,
        "error": None,
        "memory": sysinfo.memory(),
        "models": [],
        "calls": calls.recent(12),
        "now": time.time(),
        "idle_timeout": omlx.idle_timeout(),
    }
    try:
        st, out["models"] = await asyncio.gather(omlx.status(), omlx.models())
        out["omlx"] = {
            "version": st.get("version"),
            "uptime": st.get("uptime_seconds"),
            "active_requests": st.get("active_requests", 0),
            "total_requests": st.get("total_requests", 0),
            "avg_tps": st.get("avg_generation_tps"),
            "model_memory": st.get("model_memory_used"),
        }
    except Exception as e:  # noqa: BLE001
        out["error"] = f"oMLX 连不上：{e}"
    return out


@app.get("/api/context")
async def context(model: str, cid: str | None = None, web: bool = False):
    return await chat.context_usage(store, model, cid, web)


# ---------- 模型 ----------
@app.post("/api/models/pull")
async def start_pull(body: dict):
    return await models.start_pull(str(body.get("repo", "")), body.get("name"))


@app.get("/api/models/pull")
async def pull_status():
    return models.pull_status()


@app.get("/api/models/search")
async def search_hub(q: str = ""):
    return await _ask_hub(hub.search, q) if q.strip() else []


@app.get("/api/models/recommend")
async def recommend():
    return await _ask_hub(hub.recommend)


async def _ask_hub(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"HuggingFace 没连上：{e}") from e


@app.post("/api/models/{model_id}/load")
async def load(model_id: str):
    return await omlx.load(model_id)


@app.post("/api/models/{model_id}/unload")
async def unload(model_id: str):
    return await omlx.unload(model_id)


@app.delete("/api/models/{model_id}")
async def remove_model(model_id: str):
    result = await models.rm(model_id)
    await models.rescan()
    return result


@app.post("/api/omlx/restart")
async def restart_omlx():
    await omlx.restart()
    return {"ok": True}


# ---------- 对话 ----------
class ConvIn(BaseModel):
    title: str | None = None
    model: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


def _found(conv: dict | None) -> dict:
    if not conv:
        raise HTTPException(404, "没有这个对话")
    return conv


@app.get("/api/conversations")
async def list_conversations():
    return store.list_conversations()


@app.post("/api/conversations")
async def create_conversation(body: ConvIn):
    return store.create_conversation(body.model)


@app.get("/api/conversations/{cid}")
async def get_conversation(cid: str):
    return _found(store.get_conversation(cid))


@app.patch("/api/conversations/{cid}")
async def update_conversation(cid: str, body: ConvIn):
    return _found(store.update_conversation(cid, **body.model_dump()))


@app.delete("/api/conversations/{cid}")
async def delete_conversation(cid: str):
    if not store.delete_conversation(cid):
        raise HTTPException(404, "没有这个对话")
    return {"ok": True}


@app.delete("/api/conversations/{cid}/messages/{mid}")
async def delete_from(cid: str, mid: int):
    """删掉这条及之后的消息。编辑消息就是这样实现的：前端随后把改过的内容当新消息发。"""
    return {"deleted": store.truncate_from(cid, mid)}


class ChatIn(BaseModel):
    model: str
    content: str = ""
    thinking: bool = False
    web: bool = True
    attachments: list[Attachment] = []


@app.post("/api/conversations/{cid}/chat")
async def send(cid: str, body: ChatIn):
    """存下用户消息，流式返回模型的回答。"""
    _found(store.get_conversation(cid))
    store.add_message(
        cid, "user", body.content, attachments=[a.model_dump() for a in body.attachments] or None
    )
    return _stream(cid, body)


@app.post("/api/conversations/{cid}/regenerate")
async def regenerate(cid: str, body: ChatIn):
    """删掉末尾的模型回复，用同一条用户消息再答一次。"""
    _found(store.get_conversation(cid))
    store.drop_trailing_assistant(cid)
    if not store.messages(cid):
        raise HTTPException(400, "没有可以重答的消息")
    return _stream(cid, body)


def _stream(cid: str, body: ChatIn) -> StreamingResponse:
    store.update_conversation(cid, model=body.model)
    return StreamingResponse(
        chat.stream_reply(store, cid, body.model, body.thinking, body.web),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/conversations/{cid}/stop")
async def stop(cid: str):
    chat.request_stop(cid)
    return {"ok": True}


# ---------- 附件 ----------
@app.post("/api/upload")
async def upload(file: UploadFile):
    data = await file.read(attachments.MAX_BYTES + 1)  # 多读 1 字节，就知道是不是超了
    return attachments.save(data, file.filename or "", file.content_type)


@app.get("/api/files/{name}")
async def get_file(name: str):
    path = attachments.path(name)
    if path is None:
        raise HTTPException(404)
    return FileResponse(path, headers=SANDBOX)


# ---------- 内置浏览器 ----------
# 注进代理页面开头的东西：<base> 让相对链接指回原站，browser-inject.js 接管点链接
_VIEW_INJECT = '<base href="%s"><style>html{scroll-behavior:auto}</style><script>%s</script>'
_INJECT_JS = (STATIC_DIR / "browser-inject.js").read_text()
_PAGE_CSP = re.compile(r"<meta[^>]+http-equiv=[\"']?content-security-policy[^>]*>", re.I)
_HEAD = re.compile(r"<head[^>]*>", re.I)


@app.get("/api/view")
async def view(url: str):
    """代为抓取网页，去掉页面里的 CSP、补上 <base>，好在 iframe 里显示。
    返回时带 SANDBOX 头：网页的脚本拿不到本站 cookie，也调不了本站接口。"""
    try:
        page = await net.fetch(url)
    except (httpx.HTTPError, net.FetchError, OSError) as e:
        return HTMLResponse(NOTICE % f"打不开：{html.escape(str(e))}", 502, headers=SANDBOX)
    if page.text is None or "html" not in page.content_type:
        return RedirectResponse(page.url)  # 图片、PDF 这类交给浏览器自己打开
    text = _PAGE_CSP.sub("", page.text)
    head = _HEAD.search(text)
    cut = head.end() if head else 0
    inject = _VIEW_INJECT % (html.escape(page.url), _INJECT_JS)
    return HTMLResponse(text[:cut] + inject + text[cut:], headers={**SANDBOX, "Cache-Control": "no-store"})
