/* 模型选择器：输入框下方选模型的那个下拉，以及首页那行"模型现在在哪"的提示。 */
import { $, esc, gb, secs } from './util.js';
import { state } from './state.js';
import { dot, scheduleContext, where } from './panel.js';
import { pane } from './layout.js';

export function setModel(id) {
  state.model = id;
  renderPicker();
  scheduleContext();
}

export function renderPicker() {
  const m = state.models.find(x => x.id === state.model);
  const hello = $('#helloSub');
  hello.className = 'tag ' + (!state.omlxUp ? 'bad' : m && m.loaded ? 'ok' : '');
  if (!state.omlxUp) hello.textContent = 'oMLX 没在运行';
  else if (!m) hello.textContent = '还没有模型，点右上角的方块下载一个';
  else if (m.loading) hello.textContent = '正在加载进内存…';
  else if (m.loaded) hello.textContent = '在内存，立刻就能答';
  else hello.textContent = `在硬盘，第一句先加载约 ${secs(m.load_seconds || 15)}`;
  $('#pickCur').innerHTML =
    (m ? dot(m) : '<span class="dot"></span>') +
    `<span class="nm">${m ? esc(m.id) : '选择模型'}</span><span class="car"></span>`;
}

$('#picker').onclick = e => {
  const item = e.target.closest('.it'),
    open = $('.pop');
  open?.remove();
  if (item) return setModel(item.dataset.id);
  if (e.target.closest('.foot')) return pane('mm');
  if (open) return; // 再点一下是收起
  const items = state.models.map(
    x => `
    <div class="it ${x.id === state.model ? 'on' : ''}" data-id="${esc(x.id)}">
      <span class="n">${esc(x.id)}</span><span class="s">${where(x)} · ${gb(x.size)}</span></div>`
  );
  $('#picker').insertAdjacentHTML(
    'beforeend',
    `<div class="pop">${items.join('')}<div class="foot">管理模型</div></div>`
  );
};
