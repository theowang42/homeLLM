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
