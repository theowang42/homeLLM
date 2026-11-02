"""画 App 图标：白底圆角方块，黑色房子线条，房子里两个字母 AI。"""
import sys
from PIL import Image, ImageDraw, ImageFont

FONTS = ["/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
         "/System/Library/Fonts/SFNS.ttf"]

def font(size, bold=True):
    for f in FONTS:
        try:
            return ImageFont.truetype(f, size, index=(1 if bold else 0) if f.endswith("Helvetica.ttc") else 0)
        except Exception:  # noqa: BLE001
            continue
    return ImageFont.load_default()

def icon(size: int) -> Image.Image:
    """和 followcode 同一套规格：深灰 (30,30,30) 圆角方块，四周留 9.8%，浅灰 (233,233,233) 圆头线条。
    图形：一个屋顶（两条斜线），下面小写 ai。房子只剩屋顶，够抽象。"""
    S = size
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = S * 0.098
    d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=S * 0.18, fill=(30, 30, 30, 255))
    ink = (233, 233, 233, 255)
    w = max(2, int(S * 0.046))
    cx = S / 2
    # 屋顶：顶点在 0.30，两端在 0.46，跨度 0.46
    top, eave = S * 0.30, S * 0.455
    l, r = S * 0.28, S * 0.72
    d.line([(l, eave), (cx, top), (r, eave)], fill=ink, width=w, joint="curve")
    for p in [(l, eave), (r, eave), (cx, top)]:
        d.ellipse([p[0] - w / 2, p[1] - w / 2, p[0] + w / 2, p[1] + w / 2], fill=ink)
    # 小写 ai，正常字重，和线条粗细接近
    f = font(max(8, int(S * 0.30)), bold=False)
    bbox = d.textbbox((0, 0), "ai", font=f)
    tw = bbox[2] - bbox[0]
    d.text((cx - tw / 2 - bbox[0], S * 0.50 - bbox[1]), "ai", font=f, fill=ink)
    return img

out = sys.argv[1]
# iconutil 要求的文件名：icon_16x16.png, icon_16x16@2x.png … icon_512x512@2x.png
for s in (16, 32, 128, 256, 512):
    icon(s).save(f"{out}/icon_{s}x{s}.png")
    icon(s * 2).save(f"{out}/icon_{s}x{s}@2x.png")
