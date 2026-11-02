"""模型能用的工具：搜网页、读网页。

搜索走 Exa 的免 key MCP 接口（和 pi-web-access 一样）。注意：搜索词会发给 Exa，
聊天内容本身不会。读网页是我们自己去抓，只有那个网址知道你来过。
"""
import json
import re
from html import unescape

import httpx

EXA_MCP_URL = "https://mcp.exa.ai/mcp"
MAX_RESULT_CHARS = 6000
MAX_PAGE_CHARS = 8000

TOOLS = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "搜索互联网。需要最新信息、事实核对、不确定的事情时用。返回标题、链接和正文摘要。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "搜索词，用用户的语言"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "fetch_page",
        "description": "读取一个网页的正文。搜索结果不够详细、或用户给了网址时用。",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}},
            "required": ["url"]}}},
]


async def web_search(query: str, num_results: int = 5) -> str:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "web_search_exa",
                       "arguments": {"query": query, "numResults": num_results}}}
    headers = {"Content-Type": "application/json",
               "Accept": "application/json, text/event-stream",
               "x-exa-source": "homellm"}
    async with httpx.AsyncClient(timeout=40) as c:
        r = await c.post(EXA_MCP_URL + "?tools=web_search_exa", json=body, headers=headers)
    if r.status_code == 429:
        return "搜索失败：Exa 免费额度被限流（429），稍后再试。"
    if r.status_code != 200:
        return f"搜索失败：HTTP {r.status_code}"
    parsed = None
    for line in r.text.splitlines():
        if line.startswith("data:"):
            try:
                cand = json.loads(line[5:].strip())
                if cand.get("result") or cand.get("error"):
                    parsed = cand
                    break
            except json.JSONDecodeError:
                continue
    if parsed is None:
        try:
            parsed = json.loads(r.text)
        except json.JSONDecodeError:
            return "搜索失败：返回格式不认识"
    if parsed.get("error"):
        return f"搜索失败：{parsed['error'].get('message', '未知错误')}"
    texts = [c.get("text", "") for c in parsed.get("result", {}).get("content", []) if c.get("type") == "text"]
    out = "\n".join(texts).strip() or "没有搜到结果"
    return out[:MAX_RESULT_CHARS]


_SCRIPT = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n\s*\n+")


def html_to_text(html: str) -> str:
    html = _SCRIPT.sub(" ", html)
    html = re.sub(r"</(p|div|br|li|h\d|tr|section|article)[^>]*>", "\n", html, flags=re.I)
    text = unescape(_TAG.sub(" ", html))
    text = _WS.sub(" ", text)
    return _NL.sub("\n\n", text).strip()


async def fetch_page(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        return "读取失败：只支持 http/https 网址"
    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0 homellm"}) as c:
            r = await c.get(url)
    except httpx.HTTPError as e:
        return f"读取失败：{e}"
    if r.status_code != 200:
        return f"读取失败：HTTP {r.status_code}"
    ctype = r.headers.get("content-type", "")
    text = html_to_text(r.text) if "html" in ctype else r.text
    return text[:MAX_PAGE_CHARS] or "页面没有正文"


async def run_tool(name: str, args: dict) -> str:
    if name == "web_search":
        return await web_search(str(args.get("query", "")))
    if name == "fetch_page":
        return await fetch_page(str(args.get("url", "")))
    return f"没有这个工具：{name}"


def describe(name: str, args: dict) -> str:
    """给界面看的一行字。"""
    if name == "web_search":
        return f"搜索「{args.get('query', '')}」"
    if name == "fetch_page":
        return f"读取 {args.get('url', '')}"
    return name
