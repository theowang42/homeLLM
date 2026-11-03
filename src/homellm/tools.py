"""模型能用的工具：搜网页、读网页。

搜索走 Exa 的免 key MCP 接口（和 pi-web-access 一样）。注意：搜索词会发给 Exa，
聊天内容本身不会。读网页是我们自己去抓，只有那个网址知道你来过。
"""
import json
import re
from collections import OrderedDict
from html import unescape
from urllib.parse import urljoin

import httpx

EXA_MCP_URL = "https://mcp.exa.ai/mcp"
MAX_RESULT_CHARS = 6000
MAX_PAGE_CHARS = 12000
SNIPPET = 500          # 关键词定位时每个命中前后各给多少字
MAX_SNIPPETS = 6
_CACHE_SIZE = 40

TOOLS = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "搜索互联网。需要最新信息、事实核对、不知道网址时用。返回标题、链接和正文摘要。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "搜索词，用用户的语言"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "fetch_page",
        "description": ("读取一个网页。正文里的链接会写成 [文字](网址)，想进哪个页面就再用它的网址调一次。"
                        "页面长的话：给 query 只看关键词附近的内容；给 offset 从那个位置继续往后读。"),
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"},
            "query": {"type": "string", "description": "可选。只返回含这个关键词的片段，用来在长页面里定位"},
            "offset": {"type": "integer", "description": "可选。从第几个字开始读，用来翻页"}},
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


_SCRIPT = re.compile(r"<(script|style|noscript|svg|nav|footer|aside|form)[^>]*>.*?</\1>", re.S | re.I)
_MAIN = re.compile(r"<(main|article)[^>]*>(.*?)</\1>", re.S | re.I)
_A = re.compile(r"<a\s[^>]*?href=[\"']([^\"'#][^\"']*)[\"'][^>]*>(.*?)</a>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
_NL = re.compile(r"\n\s*\n+")


def html_to_text(html: str, base_url: str = "") -> str:
    """HTML → 纯文本，链接保留成 [文字](网址)，同一个网址只留第一次。"""
    html = _SCRIPT.sub(" ", html)
    m = _MAIN.search(html)
    if m and len(_TAG.sub("", m.group(2))) > 800:
        html = m.group(2)
    seen: set[str] = set()

    def link(mm: re.Match) -> str:
        href, inner = mm.group(1).strip(), _TAG.sub(" ", mm.group(2)).strip()
        if href.startswith(("javascript:", "mailto:", "tel:")):
            return inner
        url = urljoin(base_url, href) if base_url else href
        label = _WS.sub(" ", unescape(inner))[:80]
        if not label or url in seen:
            return label
        seen.add(url)
        return f"[{label}]({url})"

    html = _A.sub(link, html)
    html = re.sub(r"</(p|div|br|li|h\d|tr|section|article)[^>]*>", "\n", html, flags=re.I)
    text = unescape(_TAG.sub(" ", html))
    text = _WS.sub(" ", text)
    return _NL.sub("\n\n", text).strip()


_page_cache: "OrderedDict[str, str]" = OrderedDict()


async def _get_text(url: str) -> str:
    if url in _page_cache:
        _page_cache.move_to_end(url)
        return _page_cache[url]
    async with httpx.AsyncClient(timeout=25, follow_redirects=True,
                                 headers={"User-Agent": "Mozilla/5.0 (Macintosh) homellm",
                                          "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}) as c:
        r = await c.get(url)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    ctype = r.headers.get("content-type", "")
    if "pdf" in ctype or "octet-stream" in ctype:
        raise RuntimeError("这是文件不是网页，读不了")
    text = html_to_text(r.text, str(r.url)) if "html" in ctype else r.text
    _page_cache[url] = text
    while len(_page_cache) > _CACHE_SIZE:
        _page_cache.popitem(last=False)
    return text


def _locate(text: str, query: str) -> str:
    """先找整句，找不到再按词找（忽略 1 个字的词），命中片段合并后总量封顶。"""
    low = text.lower()
    q = query.strip().lower()
    hits = [m.start() for m in re.finditer(re.escape(q), low)] if q else []
    used = query.strip()
    if not hits:
        words = [w for w in re.split(r"\s+", q) if len(w) >= 2]
        for w in words:
            hits += [m.start() for m in re.finditer(re.escape(w), low)]
        used = " / ".join(words)
    if not hits:
        return f"页面里没有「{query}」。全页共 {len(text)} 字，可以不带 query 从头读，或换个词。"
    hits.sort()
    spans: list[list[int]] = []
    for h in hits:
        a, b = max(0, h - SNIPPET), min(len(text), h + SNIPPET)
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    out = [f"全页 {len(text)} 字，「{used}」出现 {len(hits)} 次，下面是命中附近的片段（位置可用于 offset）："]
    total = 0
    shown = 0
    for a, b in spans:
        piece = f"\n--- 位置 {a} ---\n…{text[a:b]}…"
        if shown >= MAX_SNIPPETS or total + len(piece) > MAX_PAGE_CHARS:
            break
        out.append(piece)
        total += len(piece)
        shown += 1
    if shown < len(spans):
        out.append(f"\n（还有 {len(spans) - shown} 处没列出，换更具体的词或用 offset 去看）")
    return "\n".join(out)


async def fetch_page(url: str, query: str = "", offset: int = 0) -> str:
    if not url.startswith(("http://", "https://")):
        return "读取失败：只支持 http/https 网址"
    try:
        text = await _get_text(url)
    except (httpx.HTTPError, RuntimeError) as e:
        return f"读取失败：{e}"
    if not text:
        return "页面没有正文（可能是纯 JS 渲染的页面）"
    if query:
        return _locate(text, query)
    offset = max(0, int(offset or 0))
    chunk = text[offset:offset + MAX_PAGE_CHARS]
    if not chunk:
        return f"offset 超出了，全页只有 {len(text)} 字"
    head = f"[全页 {len(text)} 字，这是第 {offset}–{offset + len(chunk)} 字]\n" if len(text) > MAX_PAGE_CHARS else ""
    tail = f"\n\n[后面还有 {len(text) - offset - len(chunk)} 字，用 offset={offset + len(chunk)} 继续读，或用 query 定位]" \
        if offset + len(chunk) < len(text) else ""
    return head + chunk + tail


async def run_tool(name: str, args: dict) -> str:
    if name == "web_search":
        return await web_search(str(args.get("query", "")))
    if name == "fetch_page":
        return await fetch_page(str(args.get("url", "")), str(args.get("query", "") or ""), args.get("offset") or 0)
    return f"没有这个工具：{name}"


def describe(name: str, args: dict) -> str:
    """给界面看的一行字。"""
    if name == "web_search":
        return f"搜索「{args.get('query', '')}」"
    if name == "fetch_page":
        extra = f"，找「{args['query']}」" if args.get("query") else (f"，从第 {args['offset']} 字起" if args.get("offset") else "")
        return f"读取 {args.get('url', '')}{extra}"
    return name
