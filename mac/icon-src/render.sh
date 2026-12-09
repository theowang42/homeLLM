#!/bin/sh
# 渲染指定的角度：sh render.sh low mid turn mid-mark ...
cd "$(dirname "$0")"
CH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
for v in "$@"; do
  "$CH" --headless=new --enable-unsafe-swiftshader --hide-scrollbars --default-background-color=00000000 --window-size=${SIZE:-1024},${SIZE:-1024} --virtual-time-budget=4000 --screenshot=mini_$v.png "file://$PWD/mini.html#$v" >/dev/null 2>&1
done
