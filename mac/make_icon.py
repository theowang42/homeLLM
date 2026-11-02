"""画 App 图标：白底圆角方块，黑色房子线条，门里一个绿点（和面板里"在内存"同色）。"""
import sys
from PIL import Image, ImageDraw

def icon(size: int) -> Image.Image:
    S = size
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = S * 0.08                      # macOS 图标四周留白
    r = S * 0.22
    d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=r, fill=(255, 255, 255, 255), outline=(220, 220, 216, 255), width=max(1, S // 256))
    w = max(2, int(S * 0.055))          # 线宽
    cx = S / 2
    # 房子：屋顶三角 + 墙
    top = S * 0.27; eave = S * 0.50; base = S * 0.73
    left = S * 0.27; right = S * 0.73
    d.line([(left - w*0.2, eave), (cx, top), (right + w*0.2, eave)], fill=(31, 31, 31, 255), width=w, joint="curve")
    d.line([(left + w*0.5, eave - w*0.3), (left + w*0.5, base)], fill=(31, 31, 31, 255), width=w)
    d.line([(right - w*0.5, eave - w*0.3), (right - w*0.5, base)], fill=(31, 31, 31, 255), width=w)
    d.line([(left, base), (right, base)], fill=(31, 31, 31, 255), width=w)
    # 门里的绿点
    rr = S * 0.055
    d.ellipse([cx - rr, S * 0.60 - rr, cx + rr, S * 0.60 + rr], fill=(29, 143, 78, 255))
    return img

out = sys.argv[1]
# iconutil 要求的文件名：icon_16x16.png, icon_16x16@2x.png … icon_512x512@2x.png
for s in (16, 32, 128, 256, 512):
    icon(s).save(f"{out}/icon_{s}x{s}.png")
    icon(s * 2).save(f"{out}/icon_{s}x{s}@2x.png")
