"""这台机器的内存。"""
import psutil


def memory() -> dict:
    vm = psutil.virtual_memory()
    return {"total": vm.total, "used": vm.total - vm.available, "percent": vm.percent}


def fmt_gb(n: int | float | None) -> str:
    if not n:
        return "0"
    return f"{n / 1e9:.1f}G"
