"""网页密码。密码存 ~/.homellm/password（0600），首次自动生成；cookie 是密码的 HMAC，改密码旧 cookie 全失效。"""
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

from .store import HOME

PASSWORD_PATH = HOME / "password"
SECRET_PATH = HOME / "secret"
COOKIE = "homellm"
_fails: dict[str, list[float]] = {}


def _write(path: Path, value: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value + "\n")
    os.chmod(path, 0o600)
    return value


def _read_or_create(path: Path, make) -> str:
    return (path.read_text().strip() if path.exists() else "") or _write(path, make())


def password() -> str:
    return _read_or_create(PASSWORD_PATH, lambda: secrets.token_urlsafe(9))


def set_password(new: str) -> None:
    if len(new.strip()) < 6:
        raise ValueError("密码至少 6 位")
    _write(PASSWORD_PATH, new.strip())


def token() -> str:
    secret = _read_or_create(SECRET_PATH, lambda: secrets.token_hex(32))
    return hmac.new(secret.encode(), password().encode(), hashlib.sha256).hexdigest()


def check(cookie: str | None) -> bool:
    return bool(cookie) and hmac.compare_digest(cookie.encode(), token().encode())


def locked(ip: str) -> bool:
    """同一个地址一分钟内输错 5 次，就先不让试了。"""
    now = time.time()
    for addr in [a for a, times in _fails.items() if now - times[-1] >= 60]:
        del _fails[addr]   # 过了窗口的地址整条删掉，这张表不会越长越大
    return len([t for t in _fails.get(ip, []) if now - t < 60]) >= 5


def verify(pw: str, ip: str = "") -> bool:
    ok = hmac.compare_digest(pw.strip().encode(), password().encode())
    if not ok:
        _fails.setdefault(ip, []).append(time.time())
    return ok
