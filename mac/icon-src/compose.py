# 画 homeLLM 的图标：一台写实的 Mac mini，上面一个蓝色气泡，里面三个点（AI 正在这台机器上回答你）。
# 两步：
#   1. SIZE=2048 sh render.sh mid-blue   用无头 Chrome 把 mini.html 里的三维模型渲染成 mini_mid-blue.png
#      （要把 three.js r159 的 build/three.js 放到这个目录，它没有进 git）
#   2. python3 compose.py                 把机器放到底板上，画气泡和光影 → ../AppIcon.png（1024×1024）
# 底板照 macOS 自带的深色图标：近黑、一圈细边光。全部按 2 倍画再缩小，边缘才顺。要 Pillow 和 NumPy。
import itertools
import os

import numpy as np
from PIL import Image, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
UP = os.path.dirname(HERE)
N = 1024
SS = 2
S = N * SS
yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
x = xx / SS
y = yy / SS
ONE = np.ones((S, S, 3), np.float32)
ZERO = np.zeros((S, S, 3), np.float32)


def smooth(d, w=1.0):
    return np.clip(0.5 - d / w, 0, 1)


def squircle(cx, cy, r, n=5.0):
    v = (np.abs((x - cx) / r) ** n + np.abs((y - cy) / r) ** n) ** (1 / n)
    return (v - 1) * r


def segment(ax, ay, bx, by, half=0.0):
    px, py, dx, dy = x - ax, y - ay, bx - ax, by - ay
    t = np.clip((px * dx + py * dy) / (dx * dx + dy * dy), 0, 1)
    return np.hypot(px - t * dx, py - t * dy) - half


def path(points, half):
    d = np.full((S, S), 1e9, np.float32)
    for (ax, ay), (bx, by) in itertools.pairwise(points):
        d = np.minimum(d, segment(ax, ay, bx, by, half))
    return d


def poly(pts):
    """凸多边形的带符号距离（准确的，所以减一个数就是圆角）。"""
    d = np.full((S, S), 1e9, np.float32)
    pos = np.ones((S, S), bool)
    neg = np.ones((S, S), bool)
    for (ax, ay), (bx, by) in itertools.pairwise(pts + pts[:1]):
        d = np.minimum(d, segment(ax, ay, bx, by))
        c = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
        pos &= c >= 0
        neg &= c <= 0
    return np.where(pos | neg, -d, d)


def house(cx, top, w, roof, wall, r, k=1.0, ax=None, ay=None):
    """房子：五边形，圆角 r。k 是绕 (ax, ay) 的缩放。"""
    pts = [
        (cx, top),
        (cx + w / 2, top + roof),
        (cx + w / 2, top + roof + wall),
        (cx - w / 2, top + roof + wall),
        (cx - w / 2, top + roof),
    ]
    if ax is not None:
        pts = [(ax + (px - ax) * k, ay + (py - ay) * k) for px, py in pts]
    return poly(pts) - r * k


def rgb(h):
    return np.array([int(h[i : i + 2], 16) for i in (1, 3, 5)], np.float32) / 255


def over(dst, color, alpha):
    a = alpha[..., None]
    out_a = a + dst[..., 3:4] * (1 - a)
    out_rgb = (color * a + dst[..., :3] * dst[..., 3:4] * (1 - a)) / np.maximum(out_a, 1e-6)
    return np.concatenate([out_rgb, out_a], -1)


def screen(dst, color, alpha):
    out = dst.copy()
    out[..., :3] = 1 - (1 - out[..., :3]) * (1 - color * alpha[..., None])
    return out


def blur(a, radius):
    im = Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8))
    return np.asarray(im.filter(ImageFilter.GaussianBlur(radius * SS)), np.float32) / 255


def up(d):
    gy, gx = np.gradient(d)
    return np.clip(-(gx * 0.3 + gy * 0.95) / np.maximum(np.hypot(gx, gy), 1e-6), 0, 1)


def ramp(m):
    ys = y[m > 0.5]
    return np.clip((y - ys.min()) / max(ys.max() - ys.min(), 1), 0, 1)[..., None]


C, R = 512, 412
body = squircle(C, C, R)
inside = smooth(body)


def plate():
    img = np.zeros((S, S, 4), np.float32)
    img = over(img, ZERO, blur(smooth(squircle(C, C + 10, R - 4)), 12) * 0.35)
    t = np.clip((y - (C - R)) / (2 * R), 0, 1)[..., None]
    img = over(img, rgb("#1f1e1e") * (1 - t) + rgb("#0f0f0f") * t, inside)
    gy, gx = np.gradient(body)
    ny = gy / np.maximum(np.hypot(gx, gy), 1e-6)
    edge = np.exp(-np.maximum(-body, 0) / 6.4) * (
        0.55 * np.clip(-ny, 0, 1) ** 1.2 + 0.30 * np.clip(ny, 0, 1) ** 1.5 + 0.10
    )
    return over(img, ONE, edge * inside)


def glow(img, d, color, a=0.26, r=26, dy=14):
    return screen(img, rgb(color) * ONE, np.roll(blur(smooth(d), r), dy * SS, 0) * inside * a)


def solid(img, d, top, bottom, hl=0.45):
    """不透明的一层：上亮下暗，上沿一道细亮线。"""
    m = smooth(d)
    g = ramp(m)
    img = over(img, rgb(top) * (1 - g) + rgb(bottom) * g, m)
    return screen(img, ONE, smooth(np.abs(d + 3.2) - 1.6, 2) * m * up(d) ** 1.5 * hl)


def glass(img, d, top, bottom, alpha=0.85):
    """半透明玻璃笔画，滤色叠上去。"""
    m = smooth(d)
    g = ramp(m)
    img = screen(img, rgb(top) * (1 - g) + rgb(bottom) * g, m * alpha)
    return screen(img, ONE, smooth(np.abs(d + 3.2) - 1.6, 2) * m * up(d) ** 1.5 * 0.5)


def bar(cx, cy, half_len, half):
    return segment(cx - half_len, cy, cx + half_len, cy, half)


def circ(cx, cy, r):
    return np.hypot(x - cx, y - cy) - r


def down(a, px):
    return np.roll(a, int(px * SS), 0)


# 版面（都按 1024 的画布）
MW, MCY = 548, 664  # 机器的宽度、中心高度
BX, BY, HW, HH, RR = 512, 298, 202, 104, 100  # 气泡的中心、半宽、半高、圆角
BLUE_TOP, BLUE_BOTTOM, BLUE_GLOW = "#5ab8ff", "#0a6cff", "#0a84ff"

img = plate()

# 机器：贴到画布上，得到它的颜色和透明度
m = Image.open(os.path.join(HERE, "mini_mid-blue.png")).convert("RGBA")
m = m.crop(m.getbbox())
mw = MW * SS
mh = round(m.height * mw / m.width)
layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
mx0, my0 = (S - mw) // 2, MCY * SS - mh // 2
layer.alpha_composite(m.resize((mw, mh), Image.LANCZOS), (mx0, my0))
L = np.asarray(layer, np.float32) / 255
malpha = L[..., 3]
top_cy = (my0 + mh * 0.27) / SS  # 机器顶面的中心高度

# 气泡的形状：圆角长条 + 朝下指向机器的小尾巴
qx, qy = np.abs(x - BX) - HW + RR, np.abs(y - BY) - HH + RR
pill = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - RR
tail = poly([(BX - 58, BY + 86), (BX - 2, BY + 86), (BX - 44, BY + 142)]) - 9
bub = np.minimum(pill, tail)
bm = smooth(bub)

# 1. 气泡的蓝光落在底板上
img = screen(img, rgb(BLUE_GLOW) * ONE, blur(bm, 50) * inside * 0.34)
# 2. 机器的影子
img = over(img, ZERO, down(blur(malpha, 22), 26) * inside * 0.75)
# 3. 机器
img = over(img, L[..., :3], malpha)
# 4. 气泡投在机器顶面上的影子
e = np.hypot((x - (BX - 10)) / 170, (y - top_cy) / 30)
img = over(img, ZERO, blur(np.clip(1 - e, 0, 1) ** 1.5, 16) * malpha * 0.13)
# 5. 气泡自己的影子
img = over(img, ZERO, down(blur(bm, 14), 12) * inside * 0.42)
# 6. 气泡：上亮下深，上半一层柔光，朝下的边压暗，上沿一道亮线
t = np.clip((y - (BY - HH)) / (2 * HH + 56), 0, 1)[..., None]
img = over(img, rgb(BLUE_TOP) * (1 - t) + rgb(BLUE_BOTTOM) * t, bm)
img = screen(img, ONE, bm * np.clip(1 - (y - (BY - HH)) / (HH * 1.1), 0, 1) ** 1.5 * 0.2)
gy, gx = np.gradient(pill)
ny = gy / np.maximum(np.hypot(gx, gy), 1e-6)
img[..., :3] *= 1 - (0.26 * np.exp(np.minimum(pill, 0) / 26) * np.clip(ny, 0, 1) * smooth(pill))[..., None]
img = screen(img, ONE, smooth(np.abs(pill + 3.2) - 1.6, 2) * smooth(pill) * up(pill) ** 1.5 * 0.7)
# 7. 三个点：一个比一个淡，像「正在输入」那一下
for dx, al in ((-84, 1.0), (0, 0.72), (84, 0.46)):
    img = over(img, ONE, smooth(circ(BX + dx, BY, 27)) * al)

out = Image.fromarray((np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA").resize(
    (1024, 1024), Image.LANCZOS
)
out.save(os.path.join(UP, "AppIcon.png"))
print(os.path.join(UP, "AppIcon.png"))
