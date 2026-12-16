"""homellm 命令行。每个子命令是一个 cmd_xxx 函数，在文件末尾的 COMMANDS 表里注册。"""

import argparse
import asyncio
import sys

import httpx

from . import __version__
from .engine import models, omlx
from .sysinfo import fmt_gb, memory
from .web import auth


def _where(m: dict | None) -> str:
    """oMLX 报告的一个模型现在在哪。None 表示硬盘上有、但 oMLX 还没扫到。"""
    if not m:
        return "未扫描（homellm rescan）"
    return "在内存" if m["loaded"] else "加载中" if m["loading"] else "在硬盘"


def _rescan() -> None:
    print("让 oMLX 重新扫描…", end="", flush=True)
    print(" 完成（重启了服务）" if asyncio.run(models.rescan()) == "restart" else " 完成")


def cmd_serve(args):
    import uvicorn

    uvicorn.run("homellm.web.server:app", host=args.host, port=args.port, log_level="warning")


def cmd_status(_args):
    mem = memory()
    print(f"内存  {fmt_gb(mem['used'])} / {fmt_gb(mem['total'])}")
    st = asyncio.run(omlx.status())
    # oMLX 刚启动、还没处理过请求时，这几项可能是 null
    print(
        f"oMLX  {st.get('version')}  运行 {int((st.get('uptime_seconds') or 0) // 60)} 分钟  "
        f"请求 {st.get('total_requests') or 0}  平均 {st.get('avg_generation_tps') or 0:.0f} tok/s"
    )
    cmd_models(_args)


def cmd_models(_args):
    local = {m["id"]: m for m in models.local_models()}
    try:
        live = {m["id"]: m for m in asyncio.run(omlx.models())}
    except httpx.HTTPError:
        live = None
        print("（oMLX 没起来，只看硬盘）")
    if not local and not live:
        print("还没有模型。下载一个：homellm pull mlx-community/Qwen4-35B-A3B-4bit")
    for i in sorted(set(local) | set(live or {})):
        m, lm = (live or {}).get(i), local.get(i, {})
        note = "  软链" * bool(lm.get("link")) + "  不完整" * (not lm.get("complete", True))
        print(
            f"  {i:<42} {_where(m) if live is not None else '在硬盘':<6} {fmt_gb((m or lm)['size']):>7}{note}"
        )


def cmd_pull(args):
    try:
        r = models.pull(args.repo, args.name)
    except KeyboardInterrupt:
        sys.exit("\n中断了，再跑一次会接着下")
    print(
        f"✓ {r['id']} 已经有了（{fmt_gb(r['size'])}）"
        if r["skipped"]
        else f"✓ 下好了 {r['id']}（{fmt_gb(r['size'])}）→ {r['path']}"
    )
    _rescan()
    print(f"用它：homellm use {r['id']}")


def cmd_link(_args):
    added = models.link_lmstudio()
    if not added:
        return print("没有新的 LM Studio 模型")
    print(f"✓ 从 LM Studio 软链了 {len(added)} 个：{', '.join(added)}")
    try:
        asyncio.run(omlx.status())
    except httpx.HTTPError:
        return print("oMLX 没在跑，它启动时会自己扫到")
    _rescan()


def cmd_use(args):
    r = asyncio.run(models.use(args.name, keep_others=args.keep))
    for u in r["unloaded"]:
        print(f"  卸掉 {u}")
    print(f"✓ {r['id']} 在内存" + (f"（加载 {r['seconds']} 秒）" if r["seconds"] else "（本来就在）"))


def cmd_unload(args):
    asyncio.run(models.unload(args.name))
    print(f"✓ {args.name} 已卸载")


def cmd_rm(args):
    if (
        not args.yes
        and input(f"删除 {args.name}？软链只删链接，真目录进废纸篓 [y/N] ").strip().lower() != "y"
    ):
        return print("没删")
    r = asyncio.run(models.rm(args.name))
    print(
        f"✓ 删了软链 {r['id']}，原文件还在 {r['target']}"
        if r["how"] == "unlinked"
        else f"✓ {r['id']} 移到废纸篓：{r['target']}"
    )
    _rescan()


def cmd_password(args):
    if not args.new:
        return print(auth.password())
    auth.set_password(args.new)
    print("已改，所有设备要重新登录")


# 子命令：名字 → (说明, 函数, [(参数, 选项)…])
COMMANDS = {
    "serve": (
        "启动网页（聊天 + 面板）",
        cmd_serve,
        [("--host", {"default": "0.0.0.0"}), ("--port", {"type": int, "default": 8090})],
    ),
    "status": ("服务、内存、模型加载状态", cmd_status, []),
    "models": ("列出模型：在内存 / 在硬盘 / 大小", cmd_models, []),
    "pull": (
        "从 HuggingFace 下载 MLX 模型",
        cmd_pull,
        [
            ("repo", {"help": "如 mlx-community/Qwen4-35B-A3B-4bit"}),
            ("--name", {"help": "本地名字，默认从仓库名推"}),
        ],
    ),
    "link": ("把 LM Studio 已下载的模型软链进来", cmd_link, []),
    "use": (
        "加载进内存（默认卸掉别的）",
        cmd_use,
        [("name", {}), ("--keep", {"action": "store_true", "help": "别的不卸"})],
    ),
    "unload": ("从内存卸掉", cmd_unload, [("name", {})]),
    "rm": ("删掉硬盘上的模型（进废纸篓）", cmd_rm, [("name", {}), ("--yes", {"action": "store_true"})]),
    "rescan": ("让 oMLX 重新扫描模型目录", lambda _args: _rescan(), []),
    "password": ("看网页密码；带参数则改密码", cmd_password, [("new", {"nargs": "?"})]),
}


def main(argv=None):
    p = argparse.ArgumentParser(prog="homellm", description="家庭大模型服务器")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, (help_, fn, arguments) in COMMANDS.items():
        s = sub.add_parser(name, help=help_)
        s.set_defaults(fn=fn)
        for flag, options in arguments:
            s.add_argument(*(["-y", flag] if flag == "--yes" else [flag]), **options)
    args = p.parse_args(argv)
    try:
        args.fn(args)
    except (models.ModelError, ValueError, RuntimeError) as e:
        sys.exit(f"✗ {e}")
    except httpx.HTTPError as e:
        sys.exit(f"✗ oMLX 连不上：{e}")


if __name__ == "__main__":
    main()
