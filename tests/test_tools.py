from homellm.tools import html_to_text, describe


def test_html_to_text_strips_script_and_tags():
    html = "<html><head><style>p{}</style><script>x()</script></head><body><h1>标题</h1><p>第一段 &amp; 内容</p><div>第二段</div></body></html>"
    t = html_to_text(html)
    assert "x()" not in t and "p{}" not in t
    assert "标题" in t and "第一段 & 内容" in t and "第二段" in t


def test_describe():
    assert describe("web_search", {"query": "天气"}) == "搜索「天气」"
    assert describe("fetch_page", {"url": "https://a.b"}) == "读取 https://a.b"


def test_html_to_text_keeps_links_resolved_and_deduped():
    html = '<body><p>看 <a href="/docs/a">文档</a> 和 <a href="/docs/a">文档</a>，<a href="javascript:void(0)">菜单</a></p><nav><a href="/x">导航</a></nav></body>'
    t = html_to_text(html, "https://e.com/p/")
    assert "[文档](https://e.com/docs/a)" in t
    assert t.count("https://e.com/docs/a") == 1
    assert "javascript" not in t and "导航" not in t


def test_locate_and_paging():
    import asyncio
    from homellm import tools
    text = "开头。" + "x" * 3000 + "价格 99 元" + "y" * 3000 + "结尾"
    tools._page_cache["https://t.test/"] = text
    r = asyncio.run(tools.fetch_page("https://t.test/", query="价格"))
    assert "价格 99 元" in r and "出现 1 次" in r
    tools.MAX_PAGE_CHARS, keep = 100, tools.MAX_PAGE_CHARS
    try:
        r = asyncio.run(tools.fetch_page("https://t.test/", offset=3003))
        assert r.startswith("[全页") and "offset=3103" in r
    finally:
        tools.MAX_PAGE_CHARS = keep


def test_describe_fetch_variants():
    assert describe("fetch_page", {"url": "u", "query": "q"}) == "读取 u，找「q」"
    assert describe("fetch_page", {"url": "u", "offset": 50}) == "读取 u，从第 50 字起"


def test_locate_prefers_phrase_and_caps_output():
    from homellm import tools
    text = ("in version 3 " * 2000) + "asyncio.timeout Added in version 3.11" + (" in " * 2000)
    tools._page_cache["https://t2.test/"] = text
    r = tools._locate(text, "asyncio.timeout Added in version 3.11")
    assert "出现 1 次" in r and len(r) < 3000
    r = tools._locate(text, "没有的词 version")
    assert len(r) <= tools.MAX_PAGE_CHARS + 400


def test_get_public_refuses_local_addresses():
    import asyncio
    import pytest
    from homellm import tools
    for url in ("http://127.0.0.1:8000/admin", "http://localhost/", "http://192.168.1.1/", "http://100.87.1.1/", "file:///etc/passwd"):
        with pytest.raises(RuntimeError):
            asyncio.run(tools.get_public(url))
    assert "读取失败" in asyncio.run(tools.fetch_page("http://10.0.0.1/"))
