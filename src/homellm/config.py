"""所有路径和网页里能改的设置都在这里。

别的模块一律写 config.X、在用到时才取值（不要 from .config import X），
这样测试改了环境变量、reload 本模块，所有地方就都指向新目录。

环境变量可以覆盖默认值（测试和非标准安装用）：
  HOMELLM_HOME      homellm 自己的数据目录，默认 ~/.homellm
  OMLX_HOME         oMLX 的目录（模型、配置、日志），默认 ~/.omlx
  HOMELLM_OMLX_URL  oMLX 的地址，默认 http://127.0.0.1:8000
"""
import json
import os
from pathlib import Path

HOME = Path(os.environ.get("HOMELLM_HOME", Path.home() / ".homellm"))
OMLX_HOME = Path(os.environ.get("OMLX_HOME", Path.home() / ".omlx"))
OMLX_URL = os.environ.get("HOMELLM_OMLX_URL", "http://127.0.0.1:8000").rstrip("/")

DB_PATH = HOME / "homellm.db"          # 聊天记录
FILES_DIR = HOME / "files"             # 聊天里上传的图片和文件
SETTINGS_PATH = HOME / "config.json"   # 网页里能改的设置
PASSWORD_PATH = HOME / "password"      # 网页密码（0600）
SECRET_PATH = HOME / "secret"          # 给登录 cookie 签名的密钥（0600）
MODELS_DIR = OMLX_HOME / "models"      # 一个子目录一个模型，目录名就是模型 id
OMLX_LOG = OMLX_HOME / "logs" / "server.log"


def settings() -> dict:
    """网页里能改的设置。目前只有 lan：局域网能不能打开网页（默认能）。"""
    try:
        return json.loads(SETTINGS_PATH.read_text())
    except (OSError, ValueError):
        return {}


def save_settings(**changes) -> dict:
    new = {**settings(), **changes}
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(new, ensure_ascii=False, indent=2))
    return new
