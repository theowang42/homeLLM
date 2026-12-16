"""每个测试一套干净的数据目录：homellm 和 oMLX 的目录都指到临时文件夹，跟真机互不影响。"""

import importlib

import pytest
from fastapi.testclient import TestClient

from homellm import config
from homellm.web import auth


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOMELLM_HOME", str(tmp_path / "homellm"))
    monkeypatch.setenv("OMLX_HOME", str(tmp_path / "omlx"))
    importlib.reload(config)  # 所有模块都是用到时才读 config.X，reload 一下就全指向新目录
    auth._fails.clear()
    yield tmp_path
    monkeypatch.undo()
    importlib.reload(config)


@pytest.fixture
def server():
    from homellm.web import server

    return importlib.reload(server)  # 重新建 Store，用临时目录里的库


@pytest.fixture
def client(server):
    """已登录的浏览器。用 with 让事件循环一直活着，后台任务（起标题）才跑得完。"""
    with TestClient(server.app) as c:
        assert c.post("/api/login", json={"password": auth.password()}).status_code == 200
        yield c
