"""网页密码。密码存 ~/.homellm/password（0600），首次自动生成；cookie 是密码的 HMAC，改密码旧 cookie 全失效。"""
import hashlib
import hmac
import os
import secrets
from pathlib import Path

from .store import HOME

PASSWORD_PATH = HOME / "password"
SECRET_PATH = HOME / "secret"
COOKIE = "homellm"


def _read_or_create(path: Path, make) -> str:
    if path.exists():
        v = path.read_text().strip()
        if v:
            return v
    path.parent.mkdir(parents=True, exist_ok=True)
    v = make()
    path.write_text(v + "\n")
    os.chmod(path, 0o600)
    return v


def password() -> str:
    return _read_or_create(PASSWORD_PATH, lambda: secrets.token_urlsafe(9))


def set_password(new: str) -> None:
    new = new.strip()
    if len(new) < 6:
        raise ValueError("密码至少 6 位")
    PASSWORD_PATH.parent.mkdir(parents=True, exist_ok=True)
    PASSWORD_PATH.write_text(new + "\n")
    os.chmod(PASSWORD_PATH, 0o600)


def _secret() -> str:
    return _read_or_create(SECRET_PATH, lambda: secrets.token_hex(32))


def token() -> str:
    return hmac.new(_secret().encode(), password().encode(), hashlib.sha256).hexdigest()


def check(cookie: str | None) -> bool:
    return bool(cookie) and hmac.compare_digest(cookie, token())


def verify(pw: str) -> bool:
    return hmac.compare_digest(pw.strip(), password())
