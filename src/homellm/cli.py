"""homellm 命令行。"""
import argparse
import asyncio
import sys

from . import __version__


def cmd_serve(args):
    import uvicorn
    uvicorn.run("homellm.server:app", host=args.host, port=args.port, log_level="warning")


def cmd_status(_args):
    from . import omlx, sysinfo

    async def run():
        mem = sysinfo.memory()
        print(f"内存  {sysinfo.fmt_gb(mem['used'])} / {sysinfo.fmt_gb(mem['total'])}")
        try:
            st, ms = await asyncio.gather(omlx.status(), omlx.models())
        except Exception as e:  # noqa: BLE001
            print(f"oMLX  连不上：{e}")
            return 1
        print(f"oMLX  {st.get('version')}  运行 {int(st.get('uptime_seconds', 0) // 60)} 分钟  "
              f"请求 {st.get('total_requests', 0)}  平均 {st.get('avg_generation_tps', 0):.0f} tok/s")
        for m in ms:
            where = "在内存" if m["loaded"] else ("加载中" if m["loading"] else "在硬盘")
            print(f"  {m['id']:<40} {where}  {sysinfo.fmt_gb(m['size'])}")
        return 0

    sys.exit(asyncio.run(run()))


def _gb(n):
    from .sysinfo import fmt_gb
    return fmt_gb(n)


def _fail(e):
    print(f"✗ {e}")
    sys.exit(1)


def cmd_models(_args):
    from . import models, omlx

    async def run():
        local = {m["id"]: m for m in models.local_models()}
        try:
            live = {m["id"]: m for m in await omlx.models()}
        except Exception:  # noqa: BLE001
            live = None
            print("（oMLX 没起来，只看硬盘）")
        ids = sorted(set(local) | set(live or {}))
        if not ids:
            print("还没有模型。下载一个：homellm pull mlx-community/Qwen3.6-35B-A3B-4bit")
            return
        for i in ids:
            m = live.get(i) if live else None
            lm = local.get(i)
            if m:
                where = "在内存" if m["loaded"] else ("加载中" if m["loading"] else "在硬盘")
            else:
                where = "未扫描（homellm rescan）"
            size = (m or lm or {}).get("size", 0)
            note = ""
            if lm and lm["link"]:
                note = "  软链"
            if lm and not lm["complete"]:
                note += "  不完整"
            print(f"  {i:<42} {where:<6} {_gb(size):>7}{note}")

    asyncio.run(run())


def cmd_pull(args):
    from . import models

    try:
        r = models.pull(args.repo, args.name)
    except models.ModelError as e:
        _fail(e)
    except KeyboardInterrupt:
        print("\n中断了，再跑一次会接着下")
        sys.exit(130)
    if r["skipped"]:
        print(f"✓ {r['id']} 已经有了（{_gb(r['size'])}）")
    else:
        print(f"✓ 下好了 {r['id']}（{_gb(r['size'])}）→ {r['path']}")
    print("让 oMLX 重新扫描…", end="", flush=True)
    how = asyncio.run(models.rescan())
    print(" 完成" + ("（重启了服务）" if how == "restart" else ""))
    print(f"用它：homellm use {r['id']}")


def cmd_use(args):
    from . import models

    try:
        r = asyncio.run(models.use(args.name, keep_others=args.keep))
    except models.ModelError as e:
        _fail(e)
    for u in r["unloaded"]:
        print(f"  卸掉 {u}")
    print(f"✓ {r['id']} 在内存" + (f"（加载 {r['seconds']} 秒）" if r["seconds"] else "（本来就在）"))


def cmd_unload(args):
    from . import models

    try:
        asyncio.run(models.unload(args.name))
    except models.ModelError as e:
        _fail(e)
    print(f"✓ {args.name} 已卸载")


def cmd_rm(args):
    from . import models

    if not args.yes:
        ans = input(f"删除 {args.name}？软链只删链接，真目录进废纸篓 [y/N] ")
        if ans.strip().lower() != "y":
            print("没删")
            return
    try:
        r = asyncio.run(models.rm(args.name))
    except models.ModelError as e:
        _fail(e)
    if r["how"] == "unlinked":
        print(f"✓ 删了软链 {r['id']}，原文件还在 {r['target']}")
    else:
        print(f"✓ {r['id']} 移到废纸篓：{r['target']}")
    print("让 oMLX 重新扫描…", end="", flush=True)
    asyncio.run(models.rescan())
    print(" 完成")


def cmd_rescan(_args):
    from . import models

    how = asyncio.run(models.rescan())
    print("✓ 已重新扫描" + ("（重启了服务）" if how == "restart" else ""))


def cmd_password(args):
    from . import auth
    if args.new:
        try:
            auth.set_password(args.new)
        except ValueError as e:
            print(e)
            sys.exit(1)
        print("已改，所有设备要重新登录")
    else:
        print(auth.password())


def main(argv=None):
    p = argparse.ArgumentParser(prog="homellm", description="家庭大模型服务器")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="启动网页（聊天 + 面板）")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8090)
    s.set_defaults(fn=cmd_serve)
    st = sub.add_parser("status", help="服务、内存、模型加载状态")
    st.set_defaults(fn=cmd_status)
    m = sub.add_parser("models", help="列出模型：在内存 / 在硬盘 / 大小")
    m.set_defaults(fn=cmd_models)
    pl = sub.add_parser("pull", help="从 HuggingFace 下载 MLX 模型")
    pl.add_argument("repo", help="如 mlx-community/Qwen3.6-35B-A3B-4bit")
    pl.add_argument("--name", help="本地名字，默认从仓库名推")
    pl.set_defaults(fn=cmd_pull)
    u = sub.add_parser("use", help="加载进内存（默认卸掉别的）")
    u.add_argument("name")
    u.add_argument("--keep", action="store_true", help="别的不卸")
    u.set_defaults(fn=cmd_use)
    ul = sub.add_parser("unload", help="从内存卸掉")
    ul.add_argument("name")
    ul.set_defaults(fn=cmd_unload)
    r = sub.add_parser("rm", help="删掉硬盘上的模型（进废纸篓）")
    r.add_argument("name")
    r.add_argument("-y", "--yes", action="store_true")
    r.set_defaults(fn=cmd_rm)
    rs = sub.add_parser("rescan", help="让 oMLX 重新扫描模型目录")
    rs.set_defaults(fn=cmd_rescan)
    pw = sub.add_parser("password", help="看网页密码；带参数则改密码")
    pw.add_argument("new", nargs="?")
    pw.set_defaults(fn=cmd_password)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
