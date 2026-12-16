"""只抓公网：拒绝内网、连接用检查过的 IP、正文有上限。用本机起一个小网站来测。"""

import asyncio
import http.server
import socket
import threading

import pytest

from homellm.web import net


def run(coro):
    return asyncio.run(coro)


def test_refuses_local_and_non_http():
    for url in (
        "http://127.0.0.1:8000/admin",
        "http://localhost/",
        "http://192.168.1.1/",
        "http://100.87.1.1/",
        "http://[::1]/",
        "file:///etc/passwd",
        "not a url",
    ):
        with pytest.raises(net.FetchError):
            run(net.fetch(url))


@pytest.fixture
def site(monkeypatch):
    """本机的小网站，假装是公网上的 example.test：解析 example.test 只答 127.0.0.1，并且把 127.0.0.1 当公网。"""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append({"host": self.headers["Host"], "path": self.path})
            if self.path == "/go":
                self.send_response(302)
                self.send_header("Location", "/page")
                self.end_headers()
                return
            body = b"x" * 5000 if self.path == "/big" else "<p>你好</p>".encode()
            self.send_response(200)
            self.send_header(
                "Content-Type", "application/zip" if self.path == "/file" else "text/html; charset=utf-8"
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    lookups = []

    async def getaddrinfo(self, host, port, **kw):
        lookups.append(host)
        if host != "example.test":
            raise socket.gaierror("不认识")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(net, "is_public", lambda ip: True)
    yield f"http://example.test:{httpd.server_port}", seen, lookups
    httpd.shutdown()


def test_connects_to_checked_ip_and_follows_redirects(site):
    base, seen, lookups = site
    page = run(net.fetch(base + "/go"))
    assert page.url == base + "/page" and page.status == 200 and page.text == "<p>你好</p>"
    # example.test 在真 DNS 里不存在，能连上说明 httpx 没有自己再解析，用的就是检查过的 IP
    assert lookups == ["example.test", "example.test"]  # 跳转的每一跳都检查
    assert [s["host"] for s in seen] == [base[7:]] * 2  # 网站看到的还是域名


def test_body_is_capped_and_files_are_not_downloaded(site, monkeypatch):
    base, seen, _ = site
    monkeypatch.setattr(net, "MAX_BYTES", 1000)
    big = run(net.fetch(base + "/big"))
    assert len(big.text) == 1000 and big.truncated
    file = run(net.fetch(base + "/file"))
    assert file.text is None and file.content_type == "application/zip"
