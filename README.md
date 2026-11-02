# homellm

一条命令把 Mac（Apple Silicon）变成家庭大模型服务器。手机、平板、家里任何程序都能用。

> 开发中。现在能用的：网页（聊天 + 面板）和 `homellm status`。一键安装脚本还没写。

## 现在怎么跑（开发者）

前提：已装 [oMLX](https://github.com/jundot/omlx) 并在 8000 端口运行，key 在 `~/.omlx/api_key`。

```bash
uv run homellm serve          # 网页，http://<这台机器>:8090
uv run homellm password       # 看网页密码（首次自动生成）；带参数则改密码
uv run homellm status         # 终端看服务、内存、哪个模型在内存里
uv run pytest                 # 测试
```

## 网页有什么

- 聊天：流式输出，思考开关，每条回复显示 tok/s、token 数、首字延迟
- 联网开关：模型可以搜网页（Exa 免 key 接口）和读网页，步骤显示在回复上方
- 聊天记录存在 `~/.homellm/homellm.db`，所有设备共用
- 网页有密码，cookie 一年有效；改密码所有设备重新登录
- 面板：内存、每个模型在内存还是在硬盘、闲置多久、一键加载/卸载、最近调用记录

## 结构

```
src/homellm/
  cli.py      命令行入口
  server.py   FastAPI：/api/status、/api/conversations、聊天流式代理
  omlx.py     oMLX 客户端
  tools.py    搜网页、读网页
  auth.py     网页密码
  calls.py    最近调用记录（解析 oMLX 日志）
  store.py    聊天记录 sqlite
  sysinfo.py  内存
  web/index.html  单文件前端
```

## 隐私

- 聊天内容只在这台机器和你的设备之间走，局域网明文、Tailscale 加密。
- 开着"联网"时，**搜索词**会发给 Exa，读网页会直接访问那个网站；聊天内容本身不发出去。不想要就关掉联网。
- 数据都在 `~/.homellm/`，不在代码仓库里。

计划见 [PLAN.md](PLAN.md)。
