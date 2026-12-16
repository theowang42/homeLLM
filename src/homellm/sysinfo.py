"""这台机器的内存。"""

import psutil


def memory() -> dict:
    """used 按活动监视器的口径（活跃 + 联动），不把文件缓存算进去。"""
    vm = psutil.virtual_memory()
    return {"total": vm.total, "used": vm.used}


def fmt_gb(n: float | None) -> str:
    return f"{n / 1073741824:.1f}G" if n else "0"  # 1024 进制，和活动监视器一致
