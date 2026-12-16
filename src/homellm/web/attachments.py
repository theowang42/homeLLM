"""聊天附件：上传时保存，发消息时按名字引用，问模型前转成模型要的格式。

文件存在 ~/.homellm/files/，名字是"内容哈希前 20 位 + 扩展名"，由服务端生成。
浏览器之后只用这个名字引用文件，而名字必须完全符合这个格式，否则一律当作不存在。
这一条很要紧：不然有人把名字写成 /Users/你/.ssh/id_rsa 或 ../password，
文件内容就会被贴进对话，再让模型复述一遍就拿走了。
"""

import base64
import hashlib
import mimetypes
import re
from pathlib import Path

from pydantic import BaseModel, field_validator

from .. import config

MAX_BYTES = 25 * 1024 * 1024
MAX_TEXT_CHARS = 40000  # 文本文件贴进对话最多这么多字
TEXT_EXT = frozenset(
    [
        ".txt",
        ".md",
        ".py",
        ".js",
        ".ts",
        ".json",
        ".csv",
        ".html",
        ".css",
        ".sh",
        ".yaml",
        ".yml",
        ".toml",
        ".log",
        ".xml",
        ".sql",
        ".go",
        ".rs",
        ".java",
        ".c",
        ".cpp",
        ".h",
        ".swift",
        ".rb",
    ]
)
_NAME = re.compile(r"[0-9a-f]{20}(\.[a-z0-9]{1,10})?")


class AttachmentError(ValueError):
    """不收这个文件的原因，给用户看。"""


class Attachment(BaseModel):
    """消息里引用的一个附件。file 是 save() 给的名字；name、type 只用来在界面上显示。"""

    file: str
    name: str = ""
    type: str = "application/octet-stream"

    @field_validator("file")
    @classmethod
    def _generated_by_us(cls, v: str) -> str:
        if not _NAME.fullmatch(v):
            raise ValueError("附件名不对")
        return v


def save(data: bytes, filename: str, ctype: str | None) -> dict:
    """存一个上传的文件，返回引用它要用的信息。只收图片和文本类文件。"""
    if len(data) > MAX_BYTES:
        raise AttachmentError(f"文件太大（{MAX_BYTES // 1048576}MB 以内）")
    ctype = ctype or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    ext = Path(filename).suffix.lower()
    if ext not in TEXT_EXT:
        if not ctype.startswith("image/"):
            raise AttachmentError("只支持图片和文本类文件（PDF 暂不支持）")
        ext = mimetypes.guess_extension(ctype) or ""  # 图片的扩展名按类型定，不信文件名
    name = hashlib.sha256(data).hexdigest()[:20] + ext
    config.FILES_DIR.mkdir(parents=True, exist_ok=True)
    (config.FILES_DIR / name).write_bytes(data)
    return {"file": name, "name": filename, "type": ctype}


def path(name: str) -> Path | None:
    """名字是我们生成的、且文件还在，才返回它的路径。"""
    p = config.FILES_DIR / name
    return p if _NAME.fullmatch(name) and p.is_file() else None


def for_model(message: dict) -> dict:
    """一条存着的消息 → 发给模型的格式：图片变成 image_url，文本文件直接贴进正文。"""
    images, text = [], message["content"] or ""
    for a in message.get("attachments") or []:
        p = path(a.get("file", ""))
        if p is None:
            continue
        if p.suffix in TEXT_EXT:
            text += f"\n\n[文件 {a.get('name') or p.name}]\n```\n{p.read_text(errors='replace')[:MAX_TEXT_CHARS]}\n```"
        else:
            mime = mimetypes.guess_type(p.name)[0] or "image/png"
            url = f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"
            images.append({"type": "image_url", "image_url": {"url": url}})
    content = [*images, {"type": "text", "text": text or "（看图）"}] if images else text
    return {"role": message["role"], "content": content}
