import pytest
from pydantic import ValidationError

from homellm import config
from homellm.web import attachments


def test_only_our_names_resolve(home):
    saved = attachments.save(b"hello", "a.txt", "text/plain")
    assert attachments.path(saved["file"]) == config.FILES_DIR / saved["file"]
    (config.HOME / "private.txt").write_text("secret")
    for name in ("/etc/passwd", "../private.txt", "private.txt", "..", saved["file"] + "/x", ""):
        assert attachments.path(name) is None
        with pytest.raises(ValidationError):
            attachments.Attachment(file=name)


def test_for_model_embeds_text_and_images(home):
    text = attachments.save("正文".encode(), "notes.md", None)
    image = attachments.save(b"\x89PNG", "p.png", "image/png")
    msg = {"role": "user", "content": "看看", "attachments": [text, image, {"file": "/etc/passwd"}]}
    out = attachments.for_model(msg)
    assert out["content"][0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "[文件 notes.md]" in out["content"][1]["text"] and "正文" in out["content"][1]["text"]
    assert "root" not in str(out)  # 不是我们生成的名字直接跳过
    assert attachments.for_model({"role": "user", "content": "纯文字"}) == {
        "role": "user",
        "content": "纯文字",
    }


def test_rejects_big_and_unsupported():
    with pytest.raises(attachments.AttachmentError, match="太大"):
        attachments.save(b"x" * (attachments.MAX_BYTES + 1), "a.txt", "text/plain")
    with pytest.raises(attachments.AttachmentError, match="PDF"):
        attachments.save(b"%PDF", "a.pdf", "application/pdf")
