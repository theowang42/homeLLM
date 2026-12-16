"""网页密码和登录 cookie。

密码存在 ~/.homellm/password（0600），第一次用时自动生成。
cookie 的值 = HMAC(密钥, 密码)：服务端不用记任何会话，改了密码，所有旧 cookie 自动失效。
"""
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

from . import config

COOKIE = "homellm"
MAX_FAILS = 5       # 同一个地址在 FAIL_WINDOW 秒内输错这么多次，就先不让试了
FAIL_WINDOW = 60
_fails: dict[str, list[float]] = {}   # 地址 → 最近输错的时间


def _write(path: Path, value: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value + "\n")
    os.chmod(path, 0o600)
    return value


def _read_or_create(path: Path, make) -> str:
    return (path.read_text().strip() if path.exists() else "") or _write(path, make())


def password() -> str:
    return _read_or_create(config.PASSWORD_PATH, lambda: secrets.token_urlsafe(9))


def set_password(new: str) -> None:
    if len(new.strip()) < 6:
        raise ValueError("密码至少 6 位")
    _write(config.PASSWORD_PATH, new.strip())


def token() -> str:
    """登录后发给浏览器的 cookie 值。"""
    secret = _read_or_create(config.SECRET_PATH, lambda: secrets.token_hex(32))
    return hmac.new(secret.encode(), password().encode(), hashlib.sha256).hexdigest()


def check(cookie: str | None) -> bool:
    return bool(cookie) and hmac.compare_digest(cookie.encode(), token().encode())


def locked(ip: str) -> bool:
    now = time.time()
    for addr in [a for a, times in _fails.items() if now - times[-1] >= FAIL_WINDOW]:
        del _fails[addr]   # 过了窗口的地址整条删掉，这张表不会越长越大
    return len([t for t in _fails.get(ip, []) if now - t < FAIL_WINDOW]) >= MAX_FAILS


def verify(pw: str, ip: str) -> bool:
    ok = hmac.compare_digest(pw.strip().encode(), password().encode())
    if not ok:
        _fails.setdefault(ip, []).append(time.time())
    return ok
