"""只抓公网网页。模型的"读网页"和内置浏览器都经过这里。

三道防线：
1. 每一跳（包括每次跳转）都先解析域名，只要有一个地址落在本机、内网或 Tailscale，就拒绝。
   不然模型（或网页里埋的一句话）能借这台机器去读路由器后台、oMLX 管理页。
2. 连接时直接连第 1 步检查过的那个 IP，不让 httpx 自己再解析一次。
   否则恶意域名可以第一次答公网地址、第二次答 127.0.0.1（DNS rebinding），绕过检查。
3. 只读文本类的正文，且最多 MAX_BYTES。一个几 GB 的文件链接不会把内存吃光。
"""
import asyncio
import ipaddress
import socket
from dataclasses import dataclass

import httpx

MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT = 25
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
                  "(KHTML, like Gecko) Version/17.0 Safari/605.1.15",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
# 开着代理软件（fake-ip 模式）时，域名会解析到这个保留段，真正的解析在代理那头，所以放行
FAKE_IP = ipaddress.ip_network("198.18.0.0/15")
TEXT_TYPES = ("text/", "html", "xml", "json")


class FetchError(Exception):
    """抓不了的原因，原样给模型或用户看。"""


@dataclass
class Page:
    url: str              # 跳转后的最终网址
    status: int
    content_type: str
    text: str | None      # 正文；不是文本类型（图片、PDF、压缩包…）时为 None，也不会去下载
    truncated: bool       # 正文超过 MAX_BYTES，后面的没读


def is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return ip.is_global or ip in FAKE_IP


async def _public_ip(host: str) -> str:
    """解析域名，所有地址都是公网才返回其中一个（优先 IPv4）。"""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise FetchError(f"域名解析失败：{host}") from e
    ips = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos]
    if not all(map(is_public, ips)):
        raise FetchError("不读本机和内网地址")
    return str(min(ips, key=lambda ip: ip.version))


async def fetch(url: str) -> Page:
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS) as client:
        for _ in range(MAX_REDIRECTS + 1):
            target = httpx.URL(url)
            if target.scheme not in ("http", "https") or not target.host:
                raise FetchError("只支持 http/https 网址")
            host = target.raw_host.decode("ascii")   # 中文域名已转成 punycode
            request = client.build_request(
                "GET", target.copy_with(host=await _public_ip(host)),
                headers={"Host": target.netloc.decode("ascii")},   # 网站按域名认人
                extensions={"sni_hostname": host})                   # HTTPS 证书按域名校验
            response = await client.send(request, stream=True)
            try:
                if response.is_redirect:
                    url = str(target.join(response.headers["location"]))
                    continue
                return await _read(response, str(target))
            finally:
                await response.aclose()
    raise FetchError("跳转太多")


async def _read(response: httpx.Response, url: str) -> Page:
    ctype = response.headers.get("content-type", "")
    if ctype and not any(t in ctype for t in TEXT_TYPES):
        return Page(url, response.status_code, ctype, None, False)
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > MAX_BYTES:
            break
    text = bytes(body[:MAX_BYTES]).decode(response.encoding or "utf-8", errors="replace")
    return Page(url, response.status_code, ctype, text, len(body) > MAX_BYTES)
