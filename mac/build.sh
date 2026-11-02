#!/bin/bash
# 编译 homeLLM.app（不需要 Xcode，只要 Command Line Tools）
set -euo pipefail
cd "$(dirname "$0")"
OUT="${1:-dist}"
APP="$OUT/homeLLM.app"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
# 图标
ICONSET="$OUT/AppIcon.iconset"; rm -rf "$ICONSET"; mkdir -p "$ICONSET"
python3 make_icon.py "$ICONSET"
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$ICONSET"
# 二进制
swiftc -O -framework Cocoa -framework WebKit main.swift -o "$APP/Contents/MacOS/homeLLM"
cp Info.plist "$APP/Contents/Info.plist"
codesign --force --sign - "$APP" >/dev/null 2>&1 || true
echo "built $APP ($(du -sh "$APP" | cut -f1))"
