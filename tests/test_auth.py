import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HOMELLM_HOME", str(tmp_path))
    import homellm.store as store
    import homellm.auth as auth
    import homellm.server as server
    importlib.reload(store); importlib.reload(auth); importlib.reload(server)
    return TestClient(server.app), auth


def test_password_generated_and_protected(client, tmp_path):
    c, auth = client
    pw = auth.password()
    assert len(pw) >= 8 and (tmp_path / "password").exists()
    assert oct((tmp_path / "password").stat().st_mode)[-3:] == "600"
    assert c.get("/", follow_redirects=False).status_code == 307
    assert c.get("/api/conversations").status_code == 401
    assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
    r = c.post("/api/login", json={"password": pw})
    assert r.status_code == 200 and "homellm" in r.cookies
    assert c.get("/api/conversations").status_code == 200
    assert c.get("/").status_code == 200


def test_change_password_invalidates_cookie(client):
    c, auth = client
    c.post("/api/login", json={"password": auth.password()})
    assert c.get("/api/conversations").status_code == 200
    auth.set_password("newpass123")
    assert c.get("/api/conversations").status_code == 401
    with pytest.raises(ValueError):
        auth.set_password("123")


def test_context_counts(client, monkeypatch):
    c, auth = client
    import homellm.server as server

    async def fake_tokenize(model, messages):
        return sum(len(m["content"]) for m in messages), 1000

    async def fake_models():
        return [{"id": "m", "loaded": True}]
    monkeypatch.setattr(server.omlx, "tokenize", fake_tokenize)
    monkeypatch.setattr(server.omlx, "models", fake_models)
    c.post("/api/login", json={"password": auth.password()})
    assert c.get("/api/context", params={"model": "not-loaded"}).json()["max"] == 0  # 没加载的模型不去数
    conv = c.post("/api/conversations", json={}).json()
    server.store.add_message(conv["id"], "user", "12345")
    server.store.add_message(conv["id"], "assistant", "1234567890")
    r = c.get("/api/context", params={"model": "m", "cid": conv["id"]}).json()
    assert r["user"] == 5 and r["assistant"] == 10 and r["max"] == 1000
    assert r["total"] == r["system"] + 15 and r["system"] > 0
    web = c.get("/api/context", params={"model": "m", "cid": conv["id"], "web": True}).json()
    assert web["system"] > r["system"]   # 联网多一段工具说明


def test_guards(client):
    c, auth = client
    # 别的网站发来的操作请求一律拒绝
    assert c.post("/api/omlx/restart", headers={"Origin": "http://evil.example"}).status_code == 403
    # 密码连错 5 次，第 6 次连对的也先挡住
    for _ in range(5):
        assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"password": auth.password()}).status_code == 429


def test_attachment_names_cannot_point_outside(client, tmp_path):
    """不能借附件读这台机器上的别的文件。"""
    c, auth = client
    c.post("/api/login", json={"password": auth.password()})
    (tmp_path / "private.txt").write_text("secret")
    conv = c.post("/api/conversations", json={}).json()
    for name in ("/etc/passwd", "../private.txt", "..", "abc.txt"):
        r = c.post(f"/api/conversations/{conv['id']}/chat",
                   json={"model": "m", "content": "读一下", "attachments": [{"file": name, "type": "text/plain"}]})
        assert r.status_code == 422, name
    assert c.get("/api/files/..%2Fprivate.txt").status_code == 404
    assert c.get("/api/files/private.txt").status_code == 404
    import homellm.server as server
    assert server._message_for_model({"role": "user", "content": "x", "attachments": [{"file": "/etc/passwd"}]}) == \
        {"role": "user", "content": "x"}


def test_upload_names_are_ours(client):
    c, auth = client
    c.post("/api/login", json={"password": auth.password()})
    r = c.post("/api/upload", files={"file": ("notes.md", b"# hi", "text/markdown")}).json()
    assert r["file"].endswith(".md") and len(r["file"]) == 23 and c.get(f"/api/files/{r['file']}").content == b"# hi"
    img = c.post("/api/upload", files={"file": ("x.weird", b"\x89PNG", "image/png")}).json()
    assert img["file"].endswith(".png")   # 图片扩展名按类型定，不信文件名
