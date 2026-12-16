"""模型能用的两个工具：web_search 搜网页，fetch_page 读网页。

隐私：搜索走 Exa 的免 key 接口，只有搜索词会发给 Exa，聊天内容不会；
读网页是这台机器自己去抓（经 net.fetch），只有那个网站知道有人来过。
"""

import json
import re
from html import unescape
from urllib.parse import urljoin

import httpx

from . import net

EXA_MCP_URL = "https://mcp.exa.ai/mcp"
MAX_SEARCH_CHARS = 6000  # 一次搜索结果最多给模型这么多字
MAX_PAGE_CHARS = 12000  # 一次读网页最多给模型这么多字，更多的用 offset 翻页
SNIPPET = 500  # 按关键词定位时，每个命中前后各给多少字
MAX_SNIPPETS = 6
CACHE_PAGES = 40  # 记住最近读过的页面，翻页和定位不用重抓

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "搜索互联网。需要最新信息、事实核对、不知道网址时用。返回标题、链接和正文摘要。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "搜索词，用用户的语言"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_page",
            "description": (
                "读取一个网页。正文里的链接会写成 [文字](网址)，想进哪个页面就再用它的网址调一次。"
                "页面长的话：给 query 只看关键词附近的内容；给 offset 从那个位置继续往后读。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "query": {
                        "type": "string",
                        "description": "可选。只返回含这个关键词的片段，用来在长页面里定位",
                    },
                    "offset": {"type": "integer", "description": "可选。从第几个字开始读，用来翻页"},
                },
                "required": ["url"],
            },
        },
    },
]


async def run_tool(name: str, args: dict) -> str:
    """执行一次工具调用。任何出错都变成一句话交给模型，不让整条回复断掉。"""
    try:
        if name == "web_search":
            return await web_search(str(args.get("query", "")))
        if name == "fetch_page":
            return await fetch_page(
                str(args.get("url", "")), str(args.get("query") or ""), args.get("offset") or 0
            )
    except Exception as e:  # noqa: BLE001
        return f"工具出错：{e}"
    return f"没有这个工具：{name}"


def describe(name: str, args: dict) -> str:
    """界面上显示的一行步骤说明。"""
    if name == "web_search":
        return f"搜索「{args.get('query', '')}」"
    if name == "fetch_page":
        extra = (
            f"，找「{args['query']}」"
            if args.get("query")
            else (f"，从第 {args['offset']} 字起" if args.get("offset") else "")
        )
        return f"读取 {args.get('url', '')}{extra}"
    return name


# ---------- 搜索 ----------
async def web_search(query: str, num_results: int = 5) -> str:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "web_search_exa", "arguments": {"query": query, "numResults": num_results}},
    }
    headers = {"Accept": "application/json, text/event-stream", "x-exa-source": "homellm"}
    async with httpx.AsyncClient(timeout=40) as c:
        r = await c.post(EXA_MCP_URL + "?tools=web_search_exa", json=body, headers=headers)
    if r.status_code != 200:
        return (
            "搜索失败：Exa 免费额度被限流（429），稍后再试。"
            if r.status_code == 429
            else f"搜索失败：HTTP {r.status_code}"
        )
    # 回来的可能是 SSE（多行 data:）也可能是一整段 JSON，找到第一条带 result 或 error 的
    parsed = {}
    for raw in [line[5:] for line in r.text.splitlines() if line.startswith("data:")] or [r.text]:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if parsed.get("result") or parsed.get("error"):
            break
    if parsed.get("error"):
        return f"搜索失败：{parsed['error'].get('message', '未知错误')}"
    if "result" not in parsed:
        return "搜索失败：返回格式不认识"
    texts = [c.get("text", "") for c in parsed["result"].get("content", []) if c.get("type") == "text"]
    return ("\n".join(texts).strip() or "没有搜到结果")[:MAX_SEARCH_CHARS]


# ---------- 读网页 ----------
_page_cache: dict[str, str] = {}


async def fetch_page(url: str, query: str = "", offset: int = 0) -> str:
    try:
        text = await _page_text(url)
    except (httpx.HTTPError, net.FetchError, OSError) as e:
        return f"读取失败：{e}"
    if not text:
        return "页面没有正文（可能是纯 JS 渲染的页面）"
    if query:
        return _locate(text, query)
    offset = max(0, int(offset or 0))
    chunk = text[offset : offset + MAX_PAGE_CHARS]
    if not chunk:
        return f"offset 超出了，全页只有 {len(text)} 字"
    end = offset + len(chunk)
    head = f"[全页 {len(text)} 字，这是第 {offset}–{end} 字]\n" if len(text) > MAX_PAGE_CHARS else ""
    tail = (
        f"\n\n[后面还有 {len(text) - end} 字，用 offset={end} 继续读，或用 query 定位]"
        if end < len(text)
        else ""
    )
    return head + chunk + tail


async def _page_text(url: str) -> str:
    if url not in _page_cache:
        page = await net.fetch(url)
        if page.status != 200:
            raise net.FetchError(f"HTTP {page.status}")
        if page.text is None:
            raise net.FetchError(f"这是文件（{page.content_type}）不是网页，读不了")
        text = html_to_text(page.text, page.url) if "html" in page.content_type else page.text
        if page.truncated:
            text += f"\n\n[页面超过 {net.MAX_BYTES // 1048576} MB，后面的没读]"
        if len(_page_cache) >= CACHE_PAGES:
            del _page_cache[next(iter(_page_cache))]  # 扔掉最早的
        _page_cache[url] = text
    return _page_cache[url]


_DROP = re.compile(r"<(script|style|noscript|svg|nav|footer|aside|form)[^>]*>.*?</\1>", re.S | re.I)
_MAIN = re.compile(r"<(main|article)[^>]*>(.*?)</\1>", re.S | re.I)
_LINK = re.compile(r"<a\s[^>]*?href=[\"']([^\"'#][^\"']*)[\"'][^>]*>(.*?)</a>", re.S | re.I)
_BLOCK_END = re.compile(r"</(p|div|br|li|h\d|tr|section|article)[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")


def html_to_text(html: str, base_url: str = "") -> str:
    """HTML → 纯文本。去掉脚本、导航这类噪音；有像样的 <main>/<article> 就只取它；
    链接保留成 [文字](绝对网址)，同一个网址只留第一次。"""
    html = _DROP.sub(" ", html)
    main = _MAIN.search(html)
    if main and len(_TAG.sub("", main.group(2))) > 800:
        html = main.group(2)
    seen: set[str] = set()

    def link(m: re.Match) -> str:
        href, label = m.group(1).strip(), _SPACES.sub(" ", unescape(_TAG.sub(" ", m.group(2)))).strip()[:80]
        if href.startswith(("javascript:", "mailto:", "tel:")):
            return label
        url = urljoin(base_url, href)
        if not label or url in seen:
            return label
        seen.add(url)
        return f"[{label}]({url})"

    html = _BLOCK_END.sub("\n", _LINK.sub(link, html))
    text = _SPACES.sub(" ", unescape(_TAG.sub(" ", html)))
    return _BLANK_LINES.sub("\n\n", text).strip()


def _locate(text: str, query: str) -> str:
    """在长页面里找关键词：先找整句，找不到再逐个词找（忽略单字）。
    命中位置前后各取 SNIPPET 字，重叠的合并，总量不超过 MAX_PAGE_CHARS。"""
    low, phrase = text.lower(), query.strip().lower()
    hits = [m.start() for m in re.finditer(re.escape(phrase), low)] if phrase else []
    used = query.strip()
    if not hits:
        words = [w for w in phrase.split() if len(w) >= 2]
        hits = [m.start() for w in words for m in re.finditer(re.escape(w), low)]
        used = " / ".join(words)
    if not hits:
        return f"页面里没有「{query}」。全页共 {len(text)} 字，可以不带 query 从头读，或换个词。"
    spans: list[list[int]] = []
    for h in sorted(hits):
        a, b = max(0, h - SNIPPET), min(len(text), h + SNIPPET)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    out = [f"全页 {len(text)} 字，「{used}」出现 {len(hits)} 次，下面是命中附近的片段（位置可用于 offset）："]
    size = 0
    for a, b in spans[:MAX_SNIPPETS]:
        piece = f"\n--- 位置 {a} ---\n…{text[a:b]}…"
        if size + len(piece) > MAX_PAGE_CHARS:
            break
        out.append(piece)
        size += len(piece)
    if len(out) - 1 < len(spans):
        out.append(f"\n（还有 {len(spans) - len(out) + 1} 处没列出，换更具体的词或用 offset 去看）")
    return "\n".join(out)
