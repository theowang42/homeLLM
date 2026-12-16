#!/bin/bash
# homeLLM 一键安装：把一台 Apple Silicon Mac 变成家庭大模型服务器。
# 用法：curl -fsSL https://raw.githubusercontent.com/theowang42/homeLLM/main/install.sh | bash
# 可重复运行；每一步已经做过就跳过。
# 可调：OMLX_HOST（默认 0.0.0.0）、OMLX_PORT（默认 8000）、HOMELLM_PORT（网页，默认 8090）
set -euo pipefail

REPO="${HOMELLM_REPO:-https://github.com/theowang42/homeLLM}"
OMLX_HOST="${OMLX_HOST:-0.0.0.0}"   # oMLX 的 API 默认局域网可用；只想本机用就 OMLX_HOST=127.0.0.1
OMLX_PORT="${OMLX_PORT:-8000}"
WEB_PORT="${HOMELLM_PORT:-8090}"
OMLX_HOME="$HOME/.omlx"
HOMELLM_HOME="$HOME/.homellm"

ok()   { printf '\033[32m✓\033[0m %s\n' "$*"; }
step() { printf '\033[2m→ %s\033[0m\n' "$*"; }
die()  { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

# ---------- 0. 环境 ----------
[ "$(uname -s)" = "Darwin" ] || die "只支持 macOS"
[ "$(uname -m)" = "arm64" ] || die "只支持 Apple Silicon（M 系列芯片）"
command -v brew >/dev/null 2>&1 || die "先装 Homebrew：/bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\""
export PATH="/opt/homebrew/bin:$HOME/.local/bin:$PATH"
ok "macOS $(sw_vers -productVersion)，$(sysctl -n machdep.cpu.brand_string)，$(( $(sysctl -n hw.memsize) / 1073741824 )) GB 内存"

# ---------- 1. uv ----------
if ! command -v uv >/dev/null 2>&1; then
  step "装 uv"; brew install -q uv
fi
ok "uv $(uv --version | awk '{print $2}')"

# ---------- 2. oMLX（推理引擎）----------
if ! command -v omlx >/dev/null 2>&1; then
  step "装 oMLX（约 2 GB，几分钟）"
  brew tap -q jundot/omlx https://github.com/jundot/omlx
  brew install -q jundot/omlx/omlx
fi
ok "oMLX $(omlx --version 2>/dev/null | awk '{print $NF}')"

# ---------- 3. 模型目录 ----------
mkdir -p "$OMLX_HOME/models"
# 已经有 LM Studio 的模型就软链进来，不重复下载
if [ -d "$HOME/.lmstudio/models" ]; then
  for d in "$HOME"/.lmstudio/models/*/*/; do
    [ -f "$d/config.json" ] || continue
    # 这个模型已经链过（不管叫什么名）就跳过
    already=0
    for l in "$OMLX_HOME"/models/*; do
      [ -L "$l" ] && [ "$(readlink "$l")" = "${d%/}" ] && already=1 && break
    done
    [ "$already" = 1 ] && continue
    name="$(basename "$d" | tr '[:upper:]' '[:lower:]' | sed -E 's/-(mlx|4bit|8bit|bf16)//g')"
    [ -e "$OMLX_HOME/models/$name" ] || ln -s "${d%/}" "$OMLX_HOME/models/$name"
  done
fi
MODEL_COUNT=$(find "$OMLX_HOME/models" -maxdepth 1 -mindepth 1 \( -type d -o -type l \) | wc -l | tr -d ' ')
ok "模型目录 $OMLX_HOME/models（$MODEL_COUNT 个模型）"

# ---------- 4. oMLX 配置：监听地址 + API key ----------
if [ ! -s "$OMLX_HOME/api_key" ]; then
  umask 077; openssl rand -hex 24 > "$OMLX_HOME/api_key"; umask 022
fi
API_KEY="$(cat "$OMLX_HOME/api_key")"
python3 - "$OMLX_HOME/settings.json" "$API_KEY" "$OMLX_HOST" "$OMLX_PORT" <<'PY'
import json, sys, os
p, key, host, port = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
d = json.load(open(p)) if os.path.exists(p) else {}
d.setdefault("server", {}).update({"host": host, "port": port})
d.setdefault("auth", {})["api_key"] = key
d.setdefault("model", {}).setdefault("model_dir", os.path.expanduser("~/.omlx/models"))
it = d.setdefault("idle_timeout", {})
if not it.get("idle_timeout_seconds"):
    it["idle_timeout_seconds"] = 1800   # 30 分钟没人用就自动卸载模型，别白占 20GB 内存
json.dump(d, open(p, "w"), indent=2, ensure_ascii=False)
os.chmod(p, 0o600)   # 里面有 API key，别的账号不能读
PY
ok "oMLX 监听 $OMLX_HOST:$OMLX_PORT，API key 在 $OMLX_HOME/api_key"

# ---------- 5. oMLX 常驻 ----------
healthy() { curl -sf -m 2 -H "Authorization: Bearer $API_KEY" "http://127.0.0.1:$OMLX_PORT/health" >/dev/null 2>&1; }
if healthy; then
  step "oMLX 已在跑，不重启"
elif brew services list | grep -q '^omlx.*started'; then
  brew services restart -q jundot/omlx/omlx >/dev/null
else
  brew services start -q jundot/omlx/omlx >/dev/null
fi
step "等 oMLX 起来"
for _ in $(seq 1 60); do healthy && break; sleep 1; done
healthy || die "oMLX 没起来，看日志：/opt/homebrew/var/log/omlx.log"
ok "oMLX 已常驻（开机自启，崩了自动拉起）"

# ---------- 6. homellm（网页 + 命令行）----------
if [ -f ./pyproject.toml ] && grep -q '^name = "homellm"' ./pyproject.toml; then
  step "从当前目录安装 homellm（可编辑）"
  uv tool install -q --force --editable . >/dev/null
else
  step "从 GitHub 安装 homellm"
  uv tool install -q --force "git+$REPO" >/dev/null
fi
HOMELLM_BIN="$(command -v homellm)" || die "homellm 没装上"
ok "homellm $($HOMELLM_BIN --version)"

# ---------- 7. 网页常驻 ----------
mkdir -p "$HOMELLM_HOME" "$HOME/Library/LaunchAgents"
PLIST="$HOME/Library/LaunchAgents/com.homellm.web.plist"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.homellm.web</string>
  <key>ProgramArguments</key><array>
    <string>$HOMELLM_BIN</string><string>serve</string><string>--port</string><string>$WEB_PORT</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin</string>
    <key>HOME</key><string>$HOME</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$HOMELLM_HOME/web.log</string>
  <key>StandardErrorPath</key><string>$HOMELLM_HOME/web.log</string>
</dict></plist>
PLIST
UID_="$(id -u)"
launchctl bootout "gui/$UID_/com.homellm.web" >/dev/null 2>&1 || true
# bootout 之后 launchd 要一会儿才真正卸掉，立刻 bootstrap 会报 5: Input/output error
for _ in $(seq 1 15); do
  launchctl bootstrap "gui/$UID_" "$PLIST" >/dev/null 2>&1 && break
  sleep 1
done
launchctl print "gui/$UID_/com.homellm.web" >/dev/null 2>&1 || die "网页服务没注册上（launchctl bootstrap 失败）"
for _ in $(seq 1 20); do curl -sf -m 2 -o /dev/null "http://127.0.0.1:$WEB_PORT/login" && break; sleep 1; done
curl -sf -m 2 -o /dev/null "http://127.0.0.1:$WEB_PORT/login" || die "网页没起来，看日志：$HOMELLM_HOME/web.log"
ok "网页已常驻"

# ---------- 8. 汇报 ----------
PASSWORD="$($HOMELLM_BIN password)"
LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo 127.0.0.1)"
TS_IP="$(command -v tailscale >/dev/null 2>&1 && tailscale ip -4 2>/dev/null || true)"
echo
echo "────────────────────────────────────────"
echo "  手机 / 电脑打开（同一 Wi-Fi）"
echo "    http://$LAN_IP:$WEB_PORT      密码 $PASSWORD"
[ -n "$TS_IP" ] && echo "  Tailscale：http://$TS_IP:$WEB_PORT"
echo
echo "  给程序用的 OpenAI 兼容接口"
API_IP="$LAN_IP"; [ "$OMLX_HOST" = "0.0.0.0" ] || API_IP="$OMLX_HOST"
echo "    http://$API_IP:$OMLX_PORT/v1    key 见 $OMLX_HOME/api_key"
echo
if [ "$MODEL_COUNT" = "0" ]; then
  echo "  还没有模型：打开上面的网页，点右上角的方块图标，里面有按这台机器内存挑好的推荐"
else
  echo "  终端看状态：homellm status"
fi
[ -z "$TS_IP" ] && echo "  想在外面也能用：brew install --cask tailscale，登录后再跑一次本脚本"
echo "────────────────────────────────────────"
