# homeLLM

一条命令把 Mac（Apple Silicon）变成家庭大模型服务器。手机、平板、家里任何程序都能用。

## 三分钟

```bash
curl -fsSL https://raw.githubusercontent.com/theowang42/homeLLM/main/install.sh | bash
```

跑完屏幕上有一个地址和一个密码。手机连同一个 Wi-Fi，打开地址，输密码，开始聊。

它做了什么：装 [oMLX](https://github.com/jundot/omlx)（Apple Silicon 上最快的推理引擎）、让它在局域网可用（`OMLX_HOST` 可改）并生成 API key、注册开机自启、装 homellm 网页并常驻。重复跑不出错。已有 LM Studio 的模型会直接软链进来，不重复下载。

## Mac App

不想开浏览器？`mac/` 里有一个 Swift + WebKit 的壳，编译出来 1 MB，放进 Dock 点开就是上面的网页。不用 Xcode，装了 Command Line Tools 就能编：

```bash
./mac/build.sh && cp -R mac/dist/homeLLM.app /Applications/
```

为什么不用 Electron：这个 App 只为 Mac，系统自带 WebKit；Electron 是给跨平台用的，要多背一个 Chromium。

## 开发者

```bash
homellm status                # 服务、内存、哪个模型在内存里
homellm models                # 列出模型：在内存 / 在硬盘 / 大小
homellm pull mlx-community/Qwen4-35B-A3B-4bit   # 下载（断点续传，先查磁盘够不够）
homellm use qwen4-35b-a3b     # 加载进内存，默认把别的卸掉
homellm unload <名字>          # 从内存卸掉
homellm rm <名字>              # 删模型：软链只删链接，真目录进废纸篓
homellm link                  # 把 LM Studio 已下载的模型软链进来
homellm password              # 看网页密码；带参数则改密码
homellm serve                 # 手动起网页（装好后已常驻，不用敲）
uv run pytest                 # 测试
uv run ruff check && uv run ruff format   # Python 检查和格式化（规则在 pyproject.toml）
npx prettier@3.8.1 --write 'src/homellm/web/static/**/*.js'  # 前端格式化（规则在 .prettierrc.json）
```

## 网页有什么

- 聊天：流式输出，随时停止，重新生成，编辑已发的消息；思考开关；每条回复显示 tok/s、token 数、首字延迟
- 发图片和文本文件给模型（Qwen4 能看图）；粘贴、拖拽都行
- 联网开关：模型可以搜网页（Exa 免 key 接口）和读网页，步骤显示在回复上方
- 内置浏览器：点回复里的链接在右栏打开，不跳出去
- 会话：置顶、重命名、归档、删除（··· 或右键）
- 面板：上下文占用（精确 token 数）、内存、模型在内存/硬盘、一键加载/卸载/下载/删除、最近调用、重启 oMLX、局域网访问开关
- 聊天记录存在 `~/.homellm/homellm.db`，所有设备共用
- 网页有密码，cookie 一年有效；改密码所有设备重新登录

## 结构

```
install.sh          一键安装：uv → oMLX → homellm → 软链模型 → 配置并常驻 oMLX → 常驻网页
src/homellm/
  config.py         所有路径和网页设置（~/.homellm、~/.omlx、oMLX 地址），别处都从这里取
  cli.py            命令行入口：每个子命令一个 cmd_xxx，末尾 COMMANDS 表注册
  sysinfo.py        内存
  engine/           推理引擎这一侧（命令行和网页都用）
    omlx.py           oMLX 客户端：状态、模型、加载卸载、重启、聊天
    models.py         模型文件：下载、软链 LM Studio、删除、让 oMLX 重扫
    hub.py            在 HuggingFace 上搜索、推荐模型，按名字估算大小
    calls.py          最近调用（解析 oMLX 日志）
  web/              网页（只有 homellm serve 用）
    server.py         入口：门禁中间件 + 很薄的路由，具体的事交给下面这些
    auth.py           网页密码、登录 cookie、输错锁定
    chat.py           一次回复：问模型 → 执行工具 → 流式转发 → 存回复 → 起标题；上下文统计
    attachments.py    聊天附件：保存、按名字取回（只认自己生成的名字）、转成模型格式
    tools.py          模型的工具：web_search 搜网页、fetch_page 读网页
    net.py            只抓公网网页：拒绝内网、连接用检查过的 IP、正文有上限
    store.py          聊天记录（sqlite）
    static/           浏览器拿到的文件
      index.html        页面结构
      app.css           样式
      js/               前端逻辑：原生 ES 模块，无框架、无构建；main.js 是入口，开头列着每个模块管什么
      login.html        登录页
      browser-inject.js 注进内置浏览器网页里的脚本（接管点链接）
tests/              pytest；oMLX 和网络都用假的，不需要 Mac
.github/workflows/ci.yml  每次推送都跑：ruff、prettier、shellcheck、pytest
mac/
  main.swift        WebKit 壳：窗口、菜单、外链交给默认浏览器、选文件
  AppIcon.png       图标（1024×1024）
  icon-src/         图标是怎么画的：Mac mini 的三维模型 + 合成脚本
  make_icon.py      把 AppIcon.png 缩成各个尺寸
  build.sh          编译成 homeLLM.app
```

## 隐私和安全

- 聊天内容只在这台机器和你的设备之间走。Tailscale 全程加密；局域网是明文 http，家里用没事。
- 面板里的"局域网访问"开关只管**网页**：关掉后只有本机和 Tailscale 能打开。oMLX 的 API（8000 端口）不受它控制，靠 API key 保护；想让 API 只本机可用，用 `OMLX_HOST=127.0.0.1` 再跑一次 install.sh。
- 开着"联网"时，**搜索词**会发给 Exa，读网页会直接访问那个网站；聊天内容本身不发出去。不想要就关掉联网。
- 模型读网页、内置浏览器都只能访问公网，碰不到你家路由器和这台机器上的其他服务。
- 数据都在 `~/.homellm/`（聊天记录、附件、密码），oMLX 的 key 在 `~/.omlx/`，都不在代码仓库里。
