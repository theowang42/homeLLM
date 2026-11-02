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
    S = size
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = S * 0.08
    d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=S * 0.22, fill=(255, 255, 255, 255),
                        outline=(220, 220, 216, 255), width=max(1, S // 256))
    ink = (31, 31, 31, 255)
    w = max(2, int(S * 0.05))
    cx = S / 2
    top, eave, base = S * 0.24, S * 0.47, S * 0.76
    left, right = S * 0.24, S * 0.76
    # 屋顶
    d.line([(left - w * 0.1, eave), (cx, top), (right + w * 0.1, eave)], fill=ink, width=w, joint="curve")
    # 墙和地
    d.line([(left + w / 2, eave - w * 0.2), (left + w / 2, base)], fill=ink, width=w)
    d.line([(right - w / 2, eave - w * 0.2), (right - w / 2, base)], fill=ink, width=w)
    d.line([(left, base - w / 2), (right, base - w / 2)], fill=ink, width=w)
    # 房子里的 AI
    f = font(int(S * 0.22))
    bbox = d.textbbox((0, 0), "AI", font=f)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    ty = (eave + base) / 2 - th / 2 - bbox[1] - S * 0.01
    d.text((cx - tw / 2 - bbox[0], ty), "AI", font=f, fill=ink)
    return img

out = sys.argv[1]
# iconutil 要求的文件名：icon_16x16.png, icon_16x16@2x.png … icon_512x512@2x.png
for s in (16, 32, 128, 256, 512):
    icon(s).save(f"{out}/icon_{s}x{s}.png")
    icon(s * 2).save(f"{out}/icon_{s}x{s}@2x.png")
