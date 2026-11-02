from homellm.tools import html_to_text, describe


def test_html_to_text_strips_script_and_tags():
    html = "<html><head><style>p{}</style><script>x()</script></head><body><h1>标题</h1><p>第一段 &amp; 内容</p><div>第二段</div></body></html>"
    t = html_to_text(html)
    assert "x()" not in t and "p{}" not in t
    assert "标题" in t and "第一段 & 内容" in t and "第二段" in t


def test_describe():
    assert describe("web_search", {"query": "天气"}) == "搜索「天气」"
    assert describe("fetch_page", {"url": "https://a.b"}) == "读取 https://a.b"
