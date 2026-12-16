"""在 HuggingFace 上找模型：搜索、推荐，并按名字估算大小、判断这台机器装不装得下。

网页的"模型管理"用它。这里只查不下，下载在 models.pull()。
"""

import re

from .. import sysinfo
from .models import name_for

# 不是聊天模型的：嵌入、语音、图像生成、重排
_NOT_CHAT = re.compile(
    r"embed|whisper|tts|chatterbox|rerank|clip|parakeet|flux|stable-diffusion|sdxl|bert|wav2vec"
    r"|voice|speech|kokoro|qwen-image|dwq",
    re.I,
)
_PARAMS = re.compile(r"(\d+(?:\.\d+)?)B(?![a-z])", re.I)  # 35B；后面不能跟字母，免得把 4bit 认成 4B
_BITS = re.compile(r"(\d)bit|q(\d)", re.I)
FITS = 0.7  # 模型最多占内存的这个比例才算"装得下"
TIGHT = 0.45  # 超过这个比例就提醒别同时开别的大模型


def search(query: str, limit: int = 12) -> list[dict]:
    """默认只找 MLX 格式；写成 作者/关键词 就在那个作者名下搜。"""
    author, slash, rest = query.strip().partition("/")
    if slash:
        return _list(author=author, search=rest, limit=limit)
    return _list(search=author, filter="mlx", limit=limit)


def recommend(limit: int = 8) -> list[dict]:
    """推荐：mlx-community 里下载最多的 4bit 模型，去掉装不下的。"""
    found = {
        m["id"]: m
        for q in ("4bit", "A3B-4bit", "8B-4bit", "Instruct-4bit")
        for m in _list(author="mlx-community", search=q, limit=30)
        if m["fits"]
    }
    return sorted(found.values(), key=lambda m: -m["downloads"])[:limit]


def estimate_gb(repo_id: str) -> float | None:
    """从名字估模型占内存：参数量 × 每参数字节数 × 1.1。35B-A3B-4bit → 约 20 GB。只是估算。"""
    name = repo_id.split("/")[-1]
    params, bits = _PARAMS.search(name), _BITS.search(name)
    if not params:
        return None
    bits_per_param = int(bits.group(1) or bits.group(2)) if bits else 16
    return round(float(params.group(1)) * bits_per_param / 8 * 1.1, 1)


def _list(**query) -> list[dict]:
    """查 HuggingFace（按下载量排序），去掉不是聊天模型的，标上估算大小和装不装得下。"""
    from huggingface_hub import HfApi  # 导入要一秒多，用到才导

    ram = sysinfo.memory()["total"] / 1073741824
    out = []
    for m in HfApi().list_models(sort="downloads", **query):
        if _NOT_CHAT.search(m.id):
            continue
        est = estimate_gb(m.id)
        out.append(
            {
                "id": m.id,
                "downloads": m.downloads or 0,
                "est_gb": est,
                "fits": est is not None and est <= ram * FITS,
                "note": _fit_note(est, ram),
                "local_id": name_for(m.id),  # 下载后在本地叫什么，界面据此标"已安装"
            }
        )
    return out


def _fit_note(est: float | None, ram: float) -> str:
    if est is None:
        return "大小未知"
    if est > ram * FITS:
        return f"太大，{int(ram)} GB 机器放不下"
    if est > ram * TIGHT:
        return "能跑，但别同时开别的大模型"
    return ""
