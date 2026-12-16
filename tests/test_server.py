"""网页后端：门禁、登录、对话流程、附件、内置浏览器。oMLX 和网络都换成假的。"""

import json
import time

import pytest
from fastapi.testclient import TestClient

from homellm import config
from homellm.engine import omlx
from homellm.web import auth, net, tools


def events(response) -> list[dict]:
    return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]


# ---------- 门禁和登录 ----------
def test_login_required(server, home):
    c = TestClient(server.app)
    pw = auth.password()
    assert len(pw) >= 8 and oct(config.PASSWORD_PATH.stat().st_mode)[-3:] == "600"
    assert c.get("/", follow_redirects=False).status_code == 307
    assert c.get("/js/main.js", follow_redirects=False).status_code == 307
    assert c.get("/api/conversations").status_code == 401
    assert c.get("/login").status_code == 200 and c.get("/icon.png").status_code == 200
    assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"password": pw}).status_code == 200
    assert c.get("/api/conversations").status_code == 200
    assert (
        c.get("/").status_code == 200
        and c.get("/app.css").status_code == 200
        and "javascript" in c.get("/js/main.js").headers["content-type"]
    )
    assert c.get("/js/nope.js").status_code == 404 and c.get("/js/..%2Fserver.py").status_code == 404


def test_change_password_invalidates_cookie(client):
    auth.set_password("newpass123")
    assert client.get("/api/conversations").status_code == 401
    with pytest.raises(ValueError):
        auth.set_password("123")


def test_cross_site_and_brute_force_are_blocked(server):
    c = TestClient(server.app)
    assert c.post("/api/omlx/restart", headers={"Origin": "http://evil.example"}).status_code == 403
    for _ in range(auth.MAX_FAILS):
        assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"password": auth.password()}).status_code == 429  # 连对的也先挡住


def test_lan_switch_blocks_non_local(client):
    assert client.post("/api/config", json={"lan": False}).json() == {"lan": False}
    assert client.get("/api/conversations").status_code == 403  # 测试客户端不是本机也不是 Tailscale


# ---------- 附件 ----------
def test_upload_and_serve(client):
    r = client.post("/api/upload", files={"file": ("notes.md", b"# hi", "text/markdown")}).json()
    assert r["name"] == "notes.md" and r["file"].endswith(".md") and len(r["file"]) == 23
    got = client.get(f"/api/files/{r['file']}")
    assert got.content == b"# hi" and "sandbox" in got.headers["content-security-policy"]
    img = client.post("/api/upload", files={"file": ("x.weird", b"\x89PNG", "image/png")}).json()
    assert img["file"].endswith(".png")  # 图片扩展名按类型定
    bad = client.post("/api/upload", files={"file": ("a.pdf", b"%PDF", "application/pdf")})
    assert bad.status_code == 400 and "PDF" in bad.json()["detail"]


def test_attachment_names_cannot_point_outside(client, home):
    """不能借附件读这台机器上的别的文件。"""
    (config.HOME / "private.txt").write_text("secret\n")
    conv = client.post("/api/conversations", json={}).json()
    for name in ("/etc/passwd", "../private.txt", "..", "abc.txt"):
        r = client.post(
            f"/api/conversations/{conv['id']}/chat",
            json={"model": "m", "content": "读一下", "attachments": [{"file": name, "type": "text/plain"}]},
        )
        assert r.status_code == 422, name
    assert client.get("/api/files/..%2Fprivate.txt").status_code == 404
    assert client.get("/api/files/private.txt").status_code == 404


# ---------- 对话 ----------
@pytest.fixture
def fake_omlx(monkeypatch):
    """第一轮模型要读一个网页，第二轮给出回答。记下每次发给 oMLX 的 payload。"""
    sent = []

    async def chat_stream(payload):
        sent.append(json.loads(json.dumps(payload)))
        if len(sent) == 1:
            yield {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "c1",
                                    "function": {"name": "fetch_page", "arguments": '{"url": "https://a.b"}'},
                                }
                            ]
                        }
                    }
                ]
            }
        else:
            yield {"choices": [{"delta": {"reasoning_content": "想想"}}]}
            yield {"choices": [{"delta": {"content": "答案"}}]}
            yield {"choices": [], "usage": {"completion_tokens": 2, "prompt_tokens": 10}}

    async def run_tool(name, args):
        return f"读到了 {args['url']}"

    async def chat_once(model, messages, max_tokens=40):
        return "「测试标题」"

    monkeypatch.setattr(omlx, "chat_stream", chat_stream)
    monkeypatch.setattr(omlx, "chat_once", chat_once)
    monkeypatch.setattr(tools, "run_tool", run_tool)
    return sent


def test_chat_runs_tools_streams_and_saves(client, fake_omlx):
    conv = client.post("/api/conversations", json={}).json()
    up = client.post("/api/upload", files={"file": ("a.txt", "文件里的字".encode(), "text/plain")}).json()
    r = client.post(
        f"/api/conversations/{conv['id']}/chat",
        json={"model": "m", "content": "查一下", "web": True, "attachments": [up]},
    )
    kinds = [e["t"] for e in events(r)]
    assert kinds == ["tool", "tool_done", "r", "c", "done"]
    assert events(r)[-1]["stats"]["tokens"] == 2

    first, second = fake_omlx
    assert "tools" in first and "web_search" in first["messages"][0]["content"]
    assert "文件里的字" in first["messages"][1]["content"]  # 文本附件贴进了消息
    assert second["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "c1",
        "name": "fetch_page",
        "content": "读到了 https://a.b",
    }

    msgs = client.get(f"/api/conversations/{conv['id']}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["content"] == "答案" and msgs[1]["reasoning"] == "想想"
    assert msgs[1]["stats"]["steps"] == ["读取 https://a.b"]
    assert msgs[0]["attachments"] == [{"file": up["file"], "name": "a.txt", "type": "text/plain"}]
    for _ in range(50):  # 标题在后台起
        if client.get(f"/api/conversations/{conv['id']}").json()["title"] == "测试标题":
            break
        time.sleep(0.02)
    else:
        pytest.fail("没起标题")


def test_regenerate_replaces_last_reply(client, fake_omlx):
    conv = client.post("/api/conversations", json={}).json()
    client.post(f"/api/conversations/{conv['id']}/chat", json={"model": "m", "content": "你好", "web": False})
    client.post(f"/api/conversations/{conv['id']}/regenerate", json={"model": "m", "web": False})
    assert [m["role"] for m in client.get(f"/api/conversations/{conv['id']}").json()["messages"]] == [
        "user",
        "assistant",
    ]
    empty = client.post("/api/conversations", json={}).json()
    assert client.post(f"/api/conversations/{empty['id']}/regenerate", json={"model": "m"}).status_code == 400
    assert client.post("/api/conversations/nope/chat", json={"model": "m"}).status_code == 404


def test_context_counts(client, server, monkeypatch):
    async def tokenize(model, messages):
        return sum(len(m["content"]) for m in messages), 1000

    async def models():
        return [{"id": "m", "loaded": True}]

    monkeypatch.setattr(omlx, "tokenize", tokenize)
    monkeypatch.setattr(omlx, "models", models)
    assert client.get("/api/context", params={"model": "not-loaded"}).json()["max"] == 0  # 没加载的不去数
    conv = client.post("/api/conversations", json={}).json()
    server.store.add_message(conv["id"], "user", "12345")
    server.store.add_message(conv["id"], "assistant", "1234567890")
    plain = client.get("/api/context", params={"model": "m", "cid": conv["id"]}).json()
    assert plain["user"] == 5 and plain["assistant"] == 10 and plain["max"] == 1000
    assert plain["total"] == plain["system"] + 15
    web = client.get("/api/context", params={"model": "m", "cid": conv["id"], "web": True}).json()
    assert web["system"] > plain["system"]  # 联网多一段工具说明


# ---------- 内置浏览器 ----------
def test_view_sandboxes_and_rewrites(client, monkeypatch):
    async def fetch(url):
        if url.endswith(".pdf"):
            return net.Page(url, 200, "application/pdf", None, False)
        page = (
            '<html><head><meta http-equiv="Content-Security-Policy" content="x"></head><body>hi</body></html>'
        )
        return net.Page(url, 200, "text/html", page, False)

    monkeypatch.setattr(net, "fetch", fetch)
    r = client.get("/api/view", params={"url": "https://a.b/"})
    assert "sandbox" in r.headers["content-security-policy"]
    assert '<base href="https://a.b/">' in r.text and "Content-Security-Policy" not in r.text
    r = client.get("/api/view", params={"url": "https://a.b/x.pdf"}, follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "https://a.b/x.pdf"
