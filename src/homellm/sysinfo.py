"""这台机器的内存。"""
import psutil


def memory() -> dict:
    """used 按活动监视器的口径（活跃 + 联动），不把文件缓存算进去。
    之前用 total - available 会把缓存也算成"已用"，显示虚高十几 GB。"""
    vm = psutil.virtual_memory()
    return {"total": vm.total, "used": vm.used, "available": vm.available,
            "percent": round(vm.used / vm.total * 100, 1)}


def fmt_gb(n: int | float | None) -> str:
    if not n:
        return "0"
    return f"{n / 1073741824:.1f}G"  # 1024 进制，和活动监视器一致
