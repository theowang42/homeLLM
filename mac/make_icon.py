"""把 AppIcon.png（1024×1024）缩成 iconutil 要的各个尺寸。
图标本身是怎么画的见 icon-src/compose.py：一台写实的 Mac mini，上面一个蓝色气泡。"""

import os
import sys

from PIL import Image

src = Image.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "AppIcon.png")).convert("RGBA")
out = sys.argv[1]
# iconutil 要求的文件名：icon_16x16.png, icon_16x16@2x.png … icon_512x512@2x.png
for s in (16, 32, 128, 256, 512):
    src.resize((s, s), Image.LANCZOS).save(f"{out}/icon_{s}x{s}.png")
    src.resize((s * 2, s * 2), Image.LANCZOS).save(f"{out}/icon_{s}x{s}@2x.png")
