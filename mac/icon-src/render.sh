#!/bin/sh
# 用 Chrome 无头渲染 mini.html 里指定的角度，存成 mini_<角度>.png：sh render.sh low mid turn mid-mark ...
# 环境变量 SIZE 改输出边长（默认 1024）。
set -e
cd "$(dirname "$0")"
CH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
SIZE="${SIZE:-1024}"
for v in "$@"; do
  "$CH" --headless=new --enable-unsafe-swiftshader --hide-scrollbars --default-background-color=00000000 \
    --window-size="$SIZE,$SIZE" --virtual-time-budget=4000 --screenshot="mini_$v.png" \
    "file://$PWD/mini.html#$v" >/dev/null 2>&1
done
