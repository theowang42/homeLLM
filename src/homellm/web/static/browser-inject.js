// 注进内置浏览器里每个网页的脚本（见 server.py 的 /api/view）。
// 网页在沙盒 iframe 里，直接跳转会撞上网站的"禁止嵌入"。所以拦下点击，
// 把网址告诉外层页面（js/browser.js），由外层经代理重新打开。
document.addEventListener(
  'click',
  function (e) {
    var a = e.target.closest && e.target.closest('a[href]');
    if (!a || !/^https?:/.test(a.href)) return;
    e.preventDefault();
    parent.postMessage({ homellm: 'nav', url: a.href }, '*');
  },
  true
);
