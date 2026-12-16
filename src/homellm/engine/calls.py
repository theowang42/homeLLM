"""最近调用记录：解析 oMLX 的 server.log（它自己的用量库只存按小时汇总）。一行形如：
2026-11-02 17:07:22,939 - omlx.server - INFO - [-] - Chat completion: model=qwen..., 133 tokens in 1.74s (95.2 tok/s), prompt: 22, finish_reason=stop, ...
"""

import re
from pathlib import Path

from .. import config

_LINE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}),\d+ .*?Chat completion: model=([^,]+), (\d+) tokens in ([\d.]+)s "
    r"\(([\d.]+) tok/s\), prompt: (\d+), finish_reason=(\w+)"
)


def parse_line(line: str) -> dict | None:
    m = _LINE.match(line)
    if not m:
        return None
    day, clock, model, tokens, secs, tps, prompt, finish = m.groups()
    return {
        "time": f"{day}T{clock}",
        "model": model,
        "tokens": int(tokens),
        "prompt_tokens": int(prompt),
        "seconds": float(secs),
        "tps": float(tps),
        "finish": finish,
    }


def recent(limit: int = 30, path: Path | None = None) -> list[dict]:
    """最近 limit 条，新的在前。只读文件尾部 2 MB，日志大了也不慢。"""
    path = path or config.OMLX_LOG
    if not path.exists():
        return []
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - 2_000_000))
        lines = f.read().decode("utf-8", errors="replace").splitlines()
    return [r for r in map(parse_line, reversed(lines)) if r][:limit]
