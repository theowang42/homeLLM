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
    pw = sub.add_parser("password", help="看网页密码；带参数则改密码")
    pw.add_argument("new", nargs="?")
    pw.set_defaults(fn=cmd_password)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
