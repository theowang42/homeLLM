"""模型管理：列出、下载、软链、加载、删除、在 HuggingFace 上找。

模型放在 ~/.omlx/models/<名字>/，一个目录一个模型，oMLX 按目录名当模型 id。
下载走 huggingface_hub（断点续传是现成的）。oMLX 只在启动时扫目录，
所以硬盘上的模型变了之后要 rescan()。
"""

import asyncio
import contextlib
import json
import re
import shutil
import threading
import time
from pathlib import Path

import httpx

from .. import config, sysinfo
from . import omlx

TRASH = Path.home() / ".Trash"
LMSTUDIO_DIR = Path.home() / ".lmstudio" / "models"
WEIGHT_PATTERNS = ["*.json", "*.safetensors", "*.txt", "*.model", "*.tiktoken", "*.jinja", "*.py"]
# 起本地名字时去掉的后缀（量化位数、格式），后面的 \b 免得把 -4bits 之类截一半
_SUFFIX = re.compile(r"-(mlx|4bit|8bit|6bit|3bit|bf16|fp16)\b", re.I)
# 不是聊天模型的：嵌入、语音、图像生成、重排
_NOT_CHAT = re.compile(
    r"embed|whisper|tts|chatterbox|rerank|clip|parakeet|flux|stable-diffusion|sdxl|bert|wav2vec|voice|speech|kokoro|qwen-image|dwq",
    re.I,
)
_PARAMS = re.compile(r"(\d+(?:\.\d+)?)B(?![a-z])", re.I)  # 35B；后面不能跟字母，免得把 4bit 认成 4B
_BITS = re.compile(r"(\d)bit|q(\d)", re.I)


class ModelError(Exception):
    """给用户看的错误，消息直接打印。"""


# ---------- 名字和目录 ----------
def name_for(repo_id: str) -> str:
    """mlx-community/Qwen4-35B-A3B-4bit → qwen4-35b-a3b。用户可以自己指定别的。"""
    return _SUFFIX.sub("", repo_id.rstrip("/").split("/")[-1]).lower().strip("-") or "model"


def valid_name(name: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,80}", name)) and ".." not in name


def model_dir(name: str) -> Path:
    if not valid_name(name):
        raise ModelError(f"名字不合法：{name}（只能小写字母、数字、. _ -）")
    return config.MODELS_DIR / name


def is_complete(path: Path) -> bool:
    """config.json 在，且至少一个权重文件，且没有下载到一半的 .incomplete。"""
    return (
        (path / "config.json").is_file()
        and any(path.glob("*.safetensors"))
        and not any(path.rglob("*.incomplete"))
    )


def dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def local_models() -> list[dict]:
    """硬盘上的模型（不问 oMLX），给 oMLX 没起来时用。"""
    dirs = sorted(config.MODELS_DIR.iterdir()) if config.MODELS_DIR.is_dir() else []
    return [
        {
            "id": p.name,
            "path": str(p.resolve()),
            "link": p.is_symlink(),
            "complete": is_complete(p),
            "size": dir_size(p),
        }
        for p in dirs
        if p.is_dir() and not p.name.startswith(".")
    ]


# ---------- 下载 ----------
def repo_size(repo_id: str) -> tuple[int, list[str]]:
    """问 HuggingFace 这个仓库多大、有哪些文件。找不到仓库会抛 ModelError。"""
    from huggingface_hub import HfApi
    from huggingface_hub.utils import HfHubHTTPError, RepositoryNotFoundError

    try:
        files = HfApi().model_info(repo_id, files_metadata=True).siblings or []
    except RepositoryNotFoundError as e:
        raise ModelError(f"HuggingFace 上没有 {repo_id}（私有仓库要先 hf auth login）") from e
    except HfHubHTTPError as e:
        raise ModelError(f"查询 {repo_id} 失败：{e}") from e
    wanted = [f for f in files if any(Path(f.rfilename).match(p) for p in WEIGHT_PATTERNS)]
    return sum(f.size or 0 for f in wanted), [f.rfilename for f in files]


def check_disk(need: int, path: Path | None = None) -> None:
    """剩余空间至少要比 need 多 5%，不然不下。"""
    path = path or config.MODELS_DIR
    path.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(path).free
    if need and free < need * 1.05:
        raise ModelError(f"磁盘不够：需要 {need / 1073741824:.1f} GB，剩 {free / 1073741824:.1f} GB")


def _target(repo_id: str, name: str | None) -> tuple[str, Path]:
    if not repo_id or "/" not in repo_id:
        raise ModelError("要给 HuggingFace 仓库名，形如 mlx-community/Qwen4-35B-A3B-4bit")
    name = name or name_for(repo_id)
    return name, model_dir(name)


def _tqdm(progress):
    """给 huggingface_hub 的进度条：有 progress 就把字节进度报给它，没有就不出声。"""
    from tqdm import tqdm

    class Bar(tqdm):
        def __init__(self, *a, **k):
            super().__init__(*a, **(k if progress else {**k, "disable": True}))

        def update(self, n=1):
            super().update(n)
            if progress and self.unit == "B" and self.total:  # "Fetching" 那条数的是文件，不看
                progress(int(self.n), int(self.total))

    return Bar


def pull(repo_id: str, name: str | None = None, quiet: bool = False, progress=None) -> dict:
    """下载一个 MLX 模型。已存在且完整就不重下；下了一半会接着下。progress(已下字节, 总字节)。"""
    name, dest = _target(repo_id, name)
    if dest.exists() and is_complete(dest):
        return {"id": name, "path": str(dest), "size": dir_size(dest), "skipped": True}
    if dest.is_symlink():
        raise ModelError(f"{name} 是一个软链接（指向 {dest.resolve()}），换个名字：--name xxx")
    need, files = repo_size(repo_id)
    if not any(f.endswith(".safetensors") for f in files):
        raise ModelError(
            f"{repo_id} 里没有 safetensors 权重，可能不是 MLX 模型（找 mlx-community/ 下的版本）"
        )
    check_disk(max(0, need - (dir_size(dest) if dest.exists() else 0)))
    if progress:
        progress(0, need)

    from huggingface_hub import snapshot_download

    snapshot_download(
        repo_id,
        local_dir=dest,
        allow_patterns=WEIGHT_PATTERNS,
        max_workers=4,
        tqdm_class=_tqdm(progress) if quiet or progress else None,
    )
    if not is_complete(dest):
        raise ModelError(f"下载完了但目录不完整：{dest}，再跑一次试试")
    (dest / ".homellm.json").write_text(
        json.dumps({"repo": repo_id, "pulled": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False)
    )
    return {"id": name, "path": str(dest), "size": dir_size(dest), "skipped": False}


def link_lmstudio(source: Path | None = None) -> list[str]:
    """把 LM Studio 已下载的 MLX 模型软链进来，不重复占硬盘。已经链过的（不管叫什么名）跳过。
    LM Studio 的目录结构是 <作者>/<模型>/，名字和 pull 一样按 name_for 起。返回新链上的名字。"""
    source = source or LMSTUDIO_DIR
    config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    linked_to = {p.resolve() for p in config.MODELS_DIR.iterdir() if p.is_symlink()}
    added = []
    for d in sorted(source.glob("*/*/")):
        dest = config.MODELS_DIR / name_for(d.name)
        fresh = valid_name(dest.name) and not dest.exists() and not dest.is_symlink()
        if not (d / "config.json").is_file() or d.resolve() in linked_to or not fresh:
            continue
        dest.symlink_to(d.resolve())
        added.append(dest.name)
    return added


# ---------- 网页里下载：后台线程 + 进度 ----------
_pull: dict = {"state": "idle"}  # idle | running | done | error
_pull_lock = threading.Lock()


def pull_status(**change) -> dict:
    with _pull_lock:
        _pull.update(change)
        return dict(_pull)


def start_pull(repo_id: str, name: str | None = None) -> dict:
    """起一个后台线程下载，同一时间只允许一个。下完让 oMLX 扫到它并加载进内存，马上能聊。"""
    name, _ = _target(repo_id, name)
    with _pull_lock:
        if _pull["state"] == "running":
            raise ModelError(f"正在下载 {_pull['repo']}，等它完成")
        _pull.clear()
        _pull.update(state="running", repo=repo_id, id=name, done=0, total=0, started=time.time())

    async def scan_and_load():
        await rescan(reload=False)
        await use(name)

    def run():
        try:
            r = pull(repo_id, name, progress=lambda done, total: pull_status(done=done, total=total))
            note = ""
            try:
                asyncio.run(scan_and_load())
            except Exception as e:  # noqa: BLE001
                note = f"没能自动加载：{e}"
            pull_status(state="done", skipped=r["skipped"], size=r["size"], loaded=not note, note=note)
        except Exception as e:  # noqa: BLE001
            pull_status(state="error", error=str(e))

    threading.Thread(target=run, daemon=True).start()
    return pull_status()


# ---------- 让 oMLX 重新扫描 ----------
async def rescan(reload: bool = True) -> str:
    """oMLX 只在启动时扫目录。先试管理接口 reload；不行就重启服务。返回用了哪种。
    两种方式都会把已加载的模型卸掉，所以默认记下来，完事再加载回去。"""
    try:
        was_loaded = [m["id"] for m in await omlx.models() if m["loaded"]] if reload else []
    except Exception:  # noqa: BLE001
        was_loaded = []
    how = "restart"
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(config.OMLX_URL + "/admin/api/login", json={"api_key": omlx.api_key()})
            if (
                r.status_code == 200
                and (await c.post(config.OMLX_URL + "/admin/api/reload")).status_code == 200
            ):
                how = "reload"
    except httpx.HTTPError:
        pass
    if how == "restart":
        try:
            await omlx.restart()
        except RuntimeError as e:
            raise ModelError(str(e)) from e
    for mid in was_loaded:
        with contextlib.suppress(Exception):  # 某个加载不回来不影响别的
            await omlx.load(mid)
    return how


# ---------- 加载 / 卸载 / 删除 ----------
async def use(name: str, keep_others: bool = False) -> dict:
    """把一个模型加载进内存；默认把别的卸掉（家用一次只跑一个）。"""
    ms = {m["id"]: m for m in await omlx.models()}
    if name not in ms:
        if any(m["id"] == name for m in local_models()):
            raise ModelError(f"{name} 在硬盘上但 oMLX 还没扫到，先跑：homellm rescan")
        raise ModelError(f"没有 {name}。有的：{', '.join(ms) or '（无）'}")
    others = [i for i, m in ms.items() if m["loaded"] and i != name and not keep_others]
    for i in others:
        await omlx.unload(i)
    t0 = time.time()
    if not ms[name]["loaded"]:
        await omlx.load(name)
    return {
        "id": name,
        "seconds": round(time.time() - t0, 1) if not ms[name]["loaded"] else 0.0,
        "unloaded": others,
    }


async def unload(name: str) -> None:
    ms = {m["id"]: m for m in await omlx.models()}
    if name not in ms:
        raise ModelError(f"没有 {name}")
    if ms[name]["loaded"]:
        await omlx.unload(name)


async def rm(name: str) -> dict:
    """软链只删链接（原文件不动）；真目录移到废纸篓，可找回。加载着就先卸。"""
    p = model_dir(name)
    if not p.exists() and not p.is_symlink():
        raise ModelError(f"硬盘上没有 {name}")
    with contextlib.suppress(Exception):  # oMLX 没起来也照删
        await unload(name)
    if p.is_symlink():
        target = p.resolve()
        p.unlink()
        return {"id": name, "how": "unlinked", "target": str(target)}
    TRASH.mkdir(exist_ok=True)
    dest = TRASH / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.move(str(p), dest)
    return {"id": name, "how": "trashed", "target": str(dest)}


# ---------- 在 HuggingFace 上找模型 ----------
def estimate_gb(repo_id: str) -> float | None:
    """从名字估模型占内存：参数量 × 每参数字节数 × 1.1。35B-A3B-4bit → 约 20 GB。只是估算。"""
    name = repo_id.split("/")[-1]
    params, bits = _PARAMS.search(name), _BITS.search(name)
    if not params:
        return None
    return round(float(params.group(1)) * int(bits.group(1) or bits.group(2) if bits else 16) / 8 * 1.1, 1)


def _hub(**query) -> list[dict]:
    """查 HuggingFace，去掉不是聊天模型的，标上估算大小和这台机器装不装得下。"""
    from huggingface_hub import HfApi

    ram = sysinfo.memory()["total"] / 1073741824
    out = []
    for m in HfApi().list_models(sort="downloads", **query):
        if _NOT_CHAT.search(m.id):
            continue
        est = estimate_gb(m.id)
        note = (
            "大小未知"
            if est is None
            else f"太大，{int(ram)} GB 机器放不下"
            if est > ram * 0.7
            else "能跑，但别同时开别的大模型"
            if est > ram * 0.45
            else ""
        )
        out.append(
            {
                "id": m.id,
                "downloads": m.downloads or 0,
                "est_gb": est,
                "fits": est is not None and est <= ram * 0.7,
                "note": note,
                "local_id": name_for(m.id),
            }
        )
    return out


def search_hub(query: str, limit: int = 12) -> list[dict]:
    """默认只找 MLX 格式；写成 作者/关键词 就在那个作者名下搜。"""
    author, slash, rest = query.strip().partition("/")
    return (
        _hub(author=author, search=rest, limit=limit)
        if slash
        else _hub(search=author, filter="mlx", limit=limit)
    )


def recommend(limit: int = 8) -> list[dict]:
    """推荐：mlx-community 里下载最多的 4bit 模型，去掉装不下的。"""
    found = {
        m["id"]: m
        for q in ("4bit", "A3B-4bit", "8B-4bit", "Instruct-4bit")
        for m in _hub(author="mlx-community", search=q, limit=30)
        if m["fits"]
    }
    return sorted(found.values(), key=lambda m: -m["downloads"])[:limit]
