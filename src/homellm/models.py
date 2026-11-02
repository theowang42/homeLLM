"""模型管理：列出、下载、加载、删除。

模型放在 ~/.omlx/models/<名字>/，一个目录一个模型，oMLX 按目录名当模型 id。
下载走 huggingface_hub（断点续传、进度条都是现成的）。
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx

from . import omlx

MODELS_DIR = omlx.OMLX_HOME / "models"
TRASH = Path.home() / ".Trash"
WEIGHT_PATTERNS = ["*.json", "*.safetensors", "*.txt", "*.model", "*.tiktoken", "*.jinja", "*.py"]
_SUFFIX = re.compile(r"-(mlx|4bit|8bit|6bit|3bit|bf16|fp16)\b", re.I)


class ModelError(Exception):
    """给用户看的错误，消息直接打印。"""


# ---------- 名字 ----------
def name_for(repo_id: str) -> str:
    """mlx-community/Qwen3.6-35B-A3B-4bit → qwen3.6-35b-a3b。用户可以自己指定别的。"""
    base = repo_id.rstrip("/").split("/")[-1]
    base = _SUFFIX.sub("", base).lower().strip("-")
    return base or "model"


def valid_name(name: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,80}", name)) and ".." not in name


# ---------- 目录 ----------
def model_dir(name: str) -> Path:
    if not valid_name(name):
        raise ModelError(f"名字不合法：{name}（只能小写字母、数字、. _ -）")
    return MODELS_DIR / name


def is_complete(path: Path) -> bool:
    """config.json 在，且至少一个权重文件，且没有下载到一半的 .incomplete。"""
    if not (path / "config.json").is_file():
        return False
    if not any(path.glob("*.safetensors")):
        return False
    return not any(path.rglob("*.incomplete"))


def dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def local_models() -> list[dict]:
    """硬盘上的模型（不问 oMLX），给 oMLX 没起来时用。"""
    out = []
    if not MODELS_DIR.is_dir():
        return out
    for p in sorted(MODELS_DIR.iterdir()):
        if p.name.startswith("."):
            continue
        if not p.is_dir():
            continue
        out.append({"id": p.name, "path": str(p.resolve()), "link": p.is_symlink(),
                    "complete": is_complete(p), "size": dir_size(p)})
    return out


# ---------- 下载 ----------
def repo_size(repo_id: str) -> tuple[int, list[str]]:
    """问 HuggingFace 这个仓库多大、有哪些文件。找不到仓库会抛 ModelError。"""
    from huggingface_hub import HfApi
    from huggingface_hub.utils import HfHubHTTPError, RepositoryNotFoundError

    try:
        info = HfApi().model_info(repo_id, files_metadata=True)
    except RepositoryNotFoundError:
        raise ModelError(f"HuggingFace 上没有 {repo_id}（私有仓库要先 hf auth login）")
    except HfHubHTTPError as e:
        raise ModelError(f"查询 {repo_id} 失败：{e}")
    files = [s.rfilename for s in info.siblings or []]
    total = sum((s.size or 0) for s in info.siblings or []
                if any(Path(s.rfilename).match(p) for p in WEIGHT_PATTERNS))
    return total, files


def check_disk(need: int, path: Path = MODELS_DIR) -> None:
    path.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(path).free
    if need and free < need * 1.05:
        raise ModelError(f"磁盘不够：需要 {need / 1073741824:.1f} GB，剩 {free / 1073741824:.1f} GB")


def pull(repo_id: str, name: str | None = None, quiet: bool = False) -> dict:
    """下载一个 MLX 模型。已存在且完整就不重下；下了一半会接着下。"""
    if not repo_id or "/" not in repo_id:
        raise ModelError("要给 HuggingFace 仓库名，形如 mlx-community/Qwen3.6-35B-A3B-4bit")
    name = name or name_for(repo_id)
    dest = model_dir(name)
    if dest.exists() and is_complete(dest):
        return {"id": name, "path": str(dest), "size": dir_size(dest), "skipped": True}
    if dest.is_symlink():
        raise ModelError(f"{name} 是一个软链接（指向 {dest.resolve()}），换个名字：--name xxx")
    need, files = repo_size(repo_id)
    if not any(f.endswith(".safetensors") for f in files):
        raise ModelError(f"{repo_id} 里没有 safetensors 权重，可能不是 MLX 模型（找 mlx-community/ 下的版本）")
    already = dir_size(dest) if dest.exists() else 0
    check_disk(max(0, need - already))

    from huggingface_hub import snapshot_download
    snapshot_download(repo_id, local_dir=dest, allow_patterns=WEIGHT_PATTERNS,
                      max_workers=4, tqdm_class=None if not quiet else _silent_tqdm())
    if not is_complete(dest):
        raise ModelError(f"下载完了但目录不完整：{dest}，再跑一次试试")
    (dest / ".homellm.json").write_text(json.dumps(
        {"repo": repo_id, "pulled": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False))
    return {"id": name, "path": str(dest), "size": dir_size(dest), "skipped": False}


def _silent_tqdm():
    from tqdm import tqdm

    class Silent(tqdm):
        def __init__(self, *a, **k):
            k["disable"] = True
            super().__init__(*a, **k)
    return Silent


# ---------- 让 oMLX 重新扫描 ----------
async def rescan() -> str:
    """oMLX 只在启动时扫目录。先试管理接口 reload；不行就重启服务。
    两种方式都会把已加载的模型卸掉，所以记下来，完事再加载回去。"""
    try:
        was_loaded = [m["id"] for m in await omlx.models() if m["loaded"]]
    except Exception:  # noqa: BLE001
        was_loaded = []
    how = await _rescan_raw()
    for mid in was_loaded:
        try:
            await omlx.load(mid)
        except Exception:  # noqa: BLE001
            pass
    return how


async def _rescan_raw() -> str:
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(omlx.OMLX_URL + "/admin/api/login", json={"api_key": omlx.api_key()})
            if r.status_code == 200:
                r2 = await c.post(omlx.OMLX_URL + "/admin/api/reload", cookies=r.cookies)
                if r2.status_code == 200:
                    return "reload"
    except httpx.HTTPError:
        pass
    try:
        before = (await omlx.status()).get("uptime_seconds", 0)
    except Exception:  # noqa: BLE001
        before = None
    uid = os.getuid()
    r = subprocess.run(["launchctl", "kickstart", "-k", f"gui/{uid}/sh.brew.omlx"],
                       check=False, capture_output=True, text=True)
    if r.returncode != 0:
        r = subprocess.run(["brew", "services", "restart", "jundot/omlx/omlx"],
                           check=False, capture_output=True, text=True)
        if r.returncode != 0:
            raise ModelError(f"重启 oMLX 失败：{(r.stderr or r.stdout).strip()[:200]}")
    for _ in range(90):
        await asyncio.sleep(1)
        try:
            up = (await omlx.status()).get("uptime_seconds", 0)
        except Exception:  # noqa: BLE001
            continue
        if before is None or up < before:
            return "restart"
    raise ModelError("oMLX 重启后没起来，看 ~/.omlx/logs/server.log")


# ---------- 加载 / 卸载 ----------
async def use(name: str, keep_others: bool = False) -> dict:
    """把一个模型加载进内存；默认把别的卸掉（家用一次只跑一个）。"""
    ms = await omlx.models()
    ids = {m["id"]: m for m in ms}
    if name not in ids:
        local = [m["id"] for m in local_models()]
        if name in local:
            raise ModelError(f"{name} 在硬盘上但 oMLX 还没扫到，先跑：homellm rescan")
        raise ModelError(f"没有 {name}。有的：{', '.join(ids) or '（无）'}")
    unloaded = []
    if not keep_others:
        for m in ms:
            if m["loaded"] and m["id"] != name:
                await omlx.unload(m["id"])
                unloaded.append(m["id"])
    if not ids[name]["loaded"]:
        t0 = time.time()
        await omlx.load(name)
        secs = round(time.time() - t0, 1)
    else:
        secs = 0.0
    return {"id": name, "seconds": secs, "unloaded": unloaded}


async def unload(name: str) -> None:
    ms = {m["id"]: m for m in await omlx.models()}
    if name not in ms:
        raise ModelError(f"没有 {name}")
    if ms[name]["loaded"]:
        await omlx.unload(name)


# ---------- 删除 ----------
async def rm(name: str) -> dict:
    """软链只删链接（原文件不动）；真目录移到废纸篓，可找回。加载着就先卸。"""
    p = model_dir(name)
    if not p.exists() and not p.is_symlink():
        raise ModelError(f"硬盘上没有 {name}")
    try:
        await unload(name)
    except (ModelError, Exception):  # oMLX 没起来也照删
        pass
    if p.is_symlink():
        target = p.resolve()
        p.unlink()
        return {"id": name, "how": "unlinked", "target": str(target)}
    TRASH.mkdir(exist_ok=True)
    dest = TRASH / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.move(str(p), dest)
    return {"id": name, "how": "trashed", "target": str(dest)}


# ---------- 网页里下载：后台线程 + 进度 ----------
import threading

_pull: dict = {"state": "idle"}  # idle | running | done | error
_pull_lock = threading.Lock()


def pull_status() -> dict:
    with _pull_lock:
        return dict(_pull)


def start_pull(repo_id: str, name: str | None = None) -> dict:
    """起一个后台线程下载；同一时间只允许一个。进度靠 tqdm 回调写进 _pull。"""
    with _pull_lock:
        if _pull.get("state") == "running":
            raise ModelError(f"正在下载 {_pull.get('repo')}，等它完成")
    if not repo_id or "/" not in repo_id:
        raise ModelError("要给 HuggingFace 仓库名，形如 mlx-community/Qwen3.6-35B-A3B-4bit")
    name = name or name_for(repo_id)
    model_dir(name)  # 校验名字
    with _pull_lock:
        _pull.clear()
        _pull.update({"state": "running", "repo": repo_id, "id": name, "done": 0, "total": 0, "started": time.time()})

    def progress_tqdm():
        from tqdm import tqdm

        class P(tqdm):
            def update(self, n=1):
                super().update(n)
                # 只看字节级的总进度条（huggingface_hub 的 "Fetching" 是文件数，unit 不是 B）
                if self.unit == "B" and self.total:
                    with _pull_lock:
                        _pull["done"] = int(self.n)
                        _pull["total"] = int(self.total)
        return P

    def run():
        try:
            need, files = repo_size(repo_id)
            if not any(f.endswith(".safetensors") for f in files):
                raise ModelError(f"{repo_id} 里没有 safetensors 权重，可能不是 MLX 模型")
            dest = model_dir(name)
            if dest.exists() and is_complete(dest):
                with _pull_lock:
                    _pull.update({"state": "done", "skipped": True, "size": dir_size(dest)})
                return
            check_disk(max(0, need - (dir_size(dest) if dest.exists() else 0)))
            with _pull_lock:
                _pull["total"] = need
            from huggingface_hub import snapshot_download
            snapshot_download(repo_id, local_dir=dest, allow_patterns=WEIGHT_PATTERNS,
                              max_workers=4, tqdm_class=progress_tqdm())
            if not is_complete(dest):
                raise ModelError("下载完了但目录不完整，再试一次")
            (dest / ".homellm.json").write_text(json.dumps({"repo": repo_id, "pulled": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False))
            try:
                asyncio.run(rescan())
                how = "ok"
            except Exception as e:  # noqa: BLE001
                how = f"rescan 失败：{e}"
            loaded = False
            if how == "ok":
                try:
                    asyncio.run(use(name))   # 下完直接加载进内存，别的卸掉，马上能聊
                    loaded = True
                except Exception:  # noqa: BLE001
                    pass
            with _pull_lock:
                _pull.update({"state": "done", "size": dir_size(dest), "rescan": how, "loaded": loaded})
        except Exception as e:  # noqa: BLE001
            with _pull_lock:
                _pull.update({"state": "error", "error": str(e)})

    threading.Thread(target=run, daemon=True).start()
    return pull_status()


def search_hub(query: str, limit: int = 12) -> list[dict]:
    """在 HuggingFace 上找 MLX 模型。默认只看 mlx-community，带别的作者名就全站搜。"""
    from huggingface_hub import HfApi
    api = HfApi()
    q = query.strip()
    kw = {"sort": "downloads", "limit": limit}
    if "/" in q:
        author, _, rest = q.partition("/")
        kw["author"] = author
        kw["search"] = rest
    else:
        kw["search"] = q
        kw["filter"] = "mlx"
    out = []
    for m in api.list_models(**kw):
        if _NOT_CHAT.search(m.id):
            continue
        out.append(_annotate({"id": m.id, "downloads": getattr(m, "downloads", 0) or 0,
                              "likes": getattr(m, "likes", 0) or 0}))
    return out


# 不是聊天模型的：嵌入、语音、图像生成、重排
_NOT_CHAT = re.compile(r"embed|whisper|tts|chatterbox|rerank|clip|parakeet|flux|stable-diffusion|sdxl|bert|wav2vec|voice|speech|kokoro|qwen-image|dwq", re.I)

_PARAMS = re.compile(r"(\d+(?:\.\d+)?)B(?:-A(\d+(?:\.\d+)?)B)?", re.I)
_BITS = re.compile(r"(\d)bit|bf16|fp16|q(\d)", re.I)


def estimate_gb(repo_id: str) -> float | None:
    """从名字估模型占内存：参数量 × 每参数字节数 × 1.1。35B-A3B-4bit → 约 20 GB。只是估算。"""
    name = repo_id.split("/")[-1]
    pm = _PARAMS.search(name)
    if not pm:
        return None
    params = float(pm.group(1))
    bm = _BITS.search(name)
    bits = 16
    if bm:
        bits = int(bm.group(1) or bm.group(2) or 16) if (bm.group(1) or bm.group(2)) else 16
    return round(params * bits / 8 * 1.1, 1)


def _annotate(item: dict) -> dict:
    import psutil
    total_gb = psutil.virtual_memory().total / 1073741824
    est = estimate_gb(item["id"])
    item["est_gb"] = est
    item["local_id"] = name_for(item["id"])
    if est is None:
        item["note"] = "大小未知"
    elif est > total_gb * 0.7:
        item["note"] = f"太大，{int(total_gb)} GB 机器放不下"
    elif est > total_gb * 0.45:
        item["note"] = "能跑，但别同时开别的大模型"
    else:
        item["note"] = ""
    return item


def recommend(limit: int = 8) -> list[dict]:
    """推荐：mlx-community 里下载最多的 4bit 模型，去掉装不下的。"""
    from huggingface_hub import HfApi
    api = HfApi()
    seen, out = set(), []
    for q in ("4bit", "A3B-4bit", "8B-4bit", "Instruct-4bit"):
        for m in api.list_models(author="mlx-community", search=q, sort="downloads", limit=30):
            if m.id in seen or _NOT_CHAT.search(m.id):
                continue
            seen.add(m.id)
            it = _annotate({"id": m.id, "downloads": getattr(m, "downloads", 0) or 0, "likes": getattr(m, "likes", 0) or 0})
            if it["est_gb"] is None or "放不下" in it["note"]:
                continue
            out.append(it)
    out.sort(key=lambda x: -x["downloads"])
    return out[:limit]
