import json
import os
from pathlib import Path
from unittest import mock

import pytest

from homellm import config
from homellm.engine import models as M


def test_name_for():
    assert M.name_for("mlx-community/Qwen3.6-35B-A3B-4bit") == "qwen3.6-35b-a3b"
    assert (
        M.name_for("froggeric/Qwen3.6-35B-A3B-Uncensored-Heretic-MLX-4bit")
        == "qwen3.6-35b-a3b-uncensored-heretic"
    )
    assert M.name_for("mlx-community/Llama-3.2-3B-Instruct-bf16") == "llama-3.2-3b-instruct"
    assert M.valid_name("qwen3.6-35b") and not M.valid_name("Bad Name") and not M.valid_name("../x")


def _fake_model(p: Path, complete=True):
    p.mkdir(parents=True)
    (p / "config.json").write_text("{}")
    (p / "model.safetensors").write_bytes(b"0" * 100)
    if not complete:
        (p / "model-00002.safetensors.incomplete").write_bytes(b"0")


def test_is_complete_and_local_models(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    _fake_model(tmp_path / "a")
    _fake_model(tmp_path / "b", complete=False)
    (tmp_path / "c").mkdir()  # 空目录
    real = tmp_path / "real"
    _fake_model(real)
    os.symlink(real, tmp_path / "linked")
    got = {m["id"]: m for m in M.local_models()}
    assert got["a"]["complete"] and got["a"]["size"] == 102
    assert not got["b"]["complete"]
    assert not got["c"]["complete"]
    assert got["linked"]["link"] and got["linked"]["complete"]


def test_check_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(M.shutil, "disk_usage", lambda p: mock.Mock(free=10e9))
    M.check_disk(int(9e9), tmp_path)
    with pytest.raises(M.ModelError, match="磁盘不够"):
        M.check_disk(int(20e9), tmp_path)


def test_pull_validates_and_skips_existing(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    with pytest.raises(M.ModelError, match="仓库名"):
        M.pull("qwen")
    _fake_model(tmp_path / "qwen3.6-35b-a3b")
    r = M.pull("mlx-community/Qwen3.6-35B-A3B-4bit")
    assert r["skipped"] and r["id"] == "qwen3.6-35b-a3b"


def test_pull_downloads_with_mocked_hub(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(M, "repo_size", lambda rid: (1000, ["config.json", "model.safetensors"]))
    monkeypatch.setattr(M, "check_disk", lambda need, path=None: None)

    def fake_snapshot(repo_id, local_dir, **kw):
        _fake_model(Path(local_dir))
        return str(local_dir)

    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot)
    r = M.pull("org/My-Model-4bit", quiet=True)
    assert r["id"] == "my-model" and not r["skipped"]
    meta = json.loads((tmp_path / "my-model" / ".homellm.json").read_text())
    assert meta["repo"] == "org/My-Model-4bit"


def test_pull_rejects_non_safetensors(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(M, "repo_size", lambda rid: (1000, ["model.gguf"]))
    with pytest.raises(M.ModelError, match="safetensors"):
        M.pull("org/GGUF-Model")


@pytest.mark.asyncio
async def test_rm_symlink_vs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    monkeypatch.setattr(M, "TRASH", tmp_path / "trash")

    async def no_unload(name):  # oMLX 不在
        raise M.ModelError("offline")

    monkeypatch.setattr(M, "unload", no_unload)
    real = tmp_path / "orig"
    _fake_model(real)
    (tmp_path / "models").mkdir()
    os.symlink(real, tmp_path / "models" / "linked")
    _fake_model(tmp_path / "models" / "mine")
    r = await M.rm("linked")
    assert r["how"] == "unlinked" and real.exists() and not (tmp_path / "models" / "linked").exists()
    r = await M.rm("mine")
    assert (
        r["how"] == "trashed" and Path(r["target"]).exists() and not (tmp_path / "models" / "mine").exists()
    )
    with pytest.raises(M.ModelError, match="没有"):
        await M.rm("nope")


@pytest.mark.asyncio
async def test_use_unloads_others(monkeypatch):
    state = {"a": True, "b": False}
    calls = []

    async def fake_models():
        return [
            {"id": k, "loaded": v, "loading": False, "size": 1, "last_access": None} for k, v in state.items()
        ]

    async def fake_load(n):
        calls.append(("load", n))
        state[n] = True

    async def fake_unload(n):
        calls.append(("unload", n))
        state[n] = False

    monkeypatch.setattr(M.omlx, "models", fake_models)
    monkeypatch.setattr(M.omlx, "load", fake_load)
    monkeypatch.setattr(M.omlx, "unload", fake_unload)
    r = await M.use("b")
    assert calls == [("unload", "a"), ("load", "b")] and r["unloaded"] == ["a"]
    with pytest.raises(M.ModelError, match="没有 zzz"):
        await M.use("zzz")


async def test_start_pull_downloads_then_loads(monkeypatch):
    def fake_pull(repo_id, name, progress):
        progress(5, 10)
        return {"id": name, "size": 10, "skipped": False}

    loaded = []

    async def fake_rescan(reload):
        loaded.append("rescan")

    async def fake_use(name):
        loaded.append(name)

    monkeypatch.setattr(M, "pull", fake_pull)
    monkeypatch.setattr(M, "rescan", fake_rescan)
    monkeypatch.setattr(M, "use", fake_use)
    monkeypatch.setattr(M, "_pull", {"state": "idle"})
    assert (await M.start_pull("org/My-Model-4bit"))["state"] == "running"
    with pytest.raises(M.ModelError, match="正在下载"):
        await M.start_pull("org/Other")
    await M._pull_task
    s = M.pull_status()
    assert s["state"] == "done" and s["loaded"] and s["done"] == 5 and s["total"] == 10
    assert loaded == ["rescan", "my-model"]


def test_link_lmstudio(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    lms = tmp_path / "lmstudio"
    _fake_model(lms / "mlx-community" / "Qwen4-8B-MLX-4bit")
    (lms / "someone" / "not-a-model").mkdir(parents=True)  # 没有 config.json
    assert M.link_lmstudio(lms) == ["qwen4-8b"]
    assert (tmp_path / "models" / "qwen4-8b").resolve() == (
        lms / "mlx-community" / "Qwen4-8B-MLX-4bit"
    ).resolve()
    os.rename(tmp_path / "models" / "qwen4-8b", tmp_path / "models" / "renamed")
    assert M.link_lmstudio(lms) == []  # 链过的不管改成什么名都不再链
