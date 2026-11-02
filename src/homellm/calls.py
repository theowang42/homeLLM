"""最近调用记录：解析 oMLX 的 server.log。

oMLX 自己的用量库只存按小时汇总，逐条记录只在日志里，形如：
2026-11-02 17:07:22,939 - omlx.server - INFO - [-] - Chat completion: model=qwen..., 133 tokens in 1.74s (95.2 tok/s), prompt: 22, finish_reason=stop, ...
"""
import re
from collections import deque
from datetime import datetime
from pathlib import Path

from .omlx import OMLX_HOME

LOG_PATH = OMLX_HOME / "logs" / "server.log"

_LINE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ .*?Chat completion: "
    r"model=(?P<model>[^,]+), (?P<tokens>\d+) tokens in (?P<secs>[\d.]+)s "
    r"\((?P<tps>[\d.]+) tok/s\), prompt: (?P<prompt>\d+), finish_reason=(?P<finish>\w+)"
)


def parse_line(line: str) -> dict | None:
    m = _LINE.match(line)
    if not m:
        return None
    d = m.groupdict()
    return {
        "time": datetime.strptime(d["ts"], "%Y-%m-%d %H:%M:%S").isoformat(timespec="seconds"),
        "model": d["model"],
        "tokens": int(d["tokens"]),
        "prompt_tokens": int(d["prompt"]),
        "seconds": float(d["secs"]),
        "tps": float(d["tps"]),
        "finish": d["finish"],
    }


def recent(limit: int = 30, path: Path = LOG_PATH) -> list[dict]:
    """最近 limit 条，新的在前。只读文件尾部，日志大了也不慢。"""
    if not path.exists():
        return []
    tail: deque[str] = deque(maxlen=5000)
    with path.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 2_000_000))
        for raw in f:
            tail.append(raw.decode("utf-8", errors="replace"))
    out = []
    for line in reversed(tail):
        rec = parse_line(line)
        if rec:
            out.append(rec)
            if len(out) >= limit:
                break
    return out
