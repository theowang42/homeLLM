/* 右栏的内置浏览器。网页经 /api/view 代理后放进 iframe；iframe 没有 allow-same-origin，
 * 网页的脚本碰不到本站。网页里点链接时，注进去的脚本（browser-inject.js）会 postMessage
 * 告诉这里，由这里再经代理打开。 */
import { $, B, onEnter } from './util.js';
import { pane } from './layout.js';

const visited = { urls: [], i: -1 };

// 打开一个网址；push = false 是前进后退，不记新历史
export function go(url, push = true) {
  if (!/^https?:\/\//i.test(url)) url = 'https://' + url;
  if (push) {
    visited.urls = [...visited.urls.slice(0, visited.i + 1), url];
    visited.i = visited.urls.length - 1;
  }
  $('#bUrl').value = url;
  $('#bFrame').src = '/api/view?url=' + encodeURIComponent(url);
  B.add('bhas');
  $('#bBack').disabled = visited.i <= 0;
  $('#bFwd').disabled = visited.i >= visited.urls.length - 1;
  pane('web');
}

$('#bBack').onclick = () => go(visited.urls[--visited.i], false);
$('#bFwd').onclick = () => go(visited.urls[++visited.i], false);
$('#bExt').onclick = () =>
  visited.urls[visited.i] && window.open(visited.urls[visited.i], '_blank', 'noopener');
onEnter('#bUrl', () => {
  const v = $('#bUrl').value.trim();
  if (v) go(v);
});
window.addEventListener('message', e => {
  const fromFrame = e.source === $('#bFrame').contentWindow;
  if (fromFrame && e.data?.homellm === 'nav' && /^https?:/.test(e.data.url)) go(e.data.url);
});
