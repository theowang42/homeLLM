"""画 App 图标：白底圆角方块，黑色房子线条，房子里两个字母 AI。"""
import sys
from PIL import Image, ImageDraw, ImageFont

FONTS = ["/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
         "/System/Library/Fonts/SFNS.ttf"]

def font(size):
    for f in FONTS:
        try:
            return ImageFont.truetype(f, size, index=1 if f.endswith("Helvetica.ttc") else 0)
        except Exception:  # noqa: BLE001
            continue
    return ImageFont.load_default()

def icon(size: int) -> Image.Image:
    """和 followcode 同一套规格：深灰 (30,30,30) 圆角方块，四周留 9.8%，浅灰 (233,233,233) 线条。"""
    S = size
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = S * 0.098
    d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=S * 0.18, fill=(30, 30, 30, 255))
    ink = (233, 233, 233, 255)
    w = max(2, int(S * 0.044))
    cx = S / 2
    top, eave, base = S * 0.27, S * 0.47, S * 0.73
    left, right = S * 0.27, S * 0.73
    # 房子：屋顶两条斜线 + 两面墙 + 地板，圆头
    pts = [(left, eave), (cx, top), (right, eave)]
    d.line(pts, fill=ink, width=w, joint="curve")
    d.line([(left + w / 2, eave), (left + w / 2, base - w / 2)], fill=ink, width=w)
    d.line([(right - w / 2, eave), (right - w / 2, base - w / 2)], fill=ink, width=w)
    d.line([(left + w / 2, base - w / 2), (right - w / 2, base - w / 2)], fill=ink, width=w)
    for p in [(left, eave), (right, eave), (cx, top), (left + w / 2, base - w / 2), (right - w / 2, base - w / 2)]:
        d.ellipse([p[0] - w / 2, p[1] - w / 2, p[0] + w / 2, p[1] + w / 2], fill=ink)
    # 房子里的 AI
    f = font(int(S * 0.17))
    bbox = d.textbbox((0, 0), "AI", font=f)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text((cx - tw / 2 - bbox[0], (eave + base) / 2 - th / 2 - bbox[1] + S * 0.005), "AI", font=f, fill=ink)
    return img

out = sys.argv[1]
# iconutil 要求的文件名：icon_16x16.png, icon_16x16@2x.png … icon_512x512@2x.png
for s in (16, 32, 128, 256, 512):
    icon(s).save(f"{out}/icon_{s}x{s}.png")
    icon(s * 2).save(f"{out}/icon_{s}x{s}@2x.png")
