"""网页：后端（FastAPI）和前端（static/）。只有 homellm serve 会用到这一层。

server.py       入口：门禁中间件 + 路由，具体的事交给下面这些
auth.py         网页密码、登录 cookie、输错锁定
chat.py         一次回复：问模型 → 执行工具 → 流式转发 → 存回复 → 起标题；上下文统计
attachments.py  聊天附件：保存、按名字取回（只认自己生成的名字）、转成模型格式
tools.py        模型的工具：web_search 搜网页、fetch_page 读网页
net.py          只抓公网网页：拒绝内网、连接用检查过的 IP、正文有上限
store.py        聊天记录（sqlite）
static/         浏览器拿到的文件：index.html、app.css、js/（前端模块）、login.html …
"""
