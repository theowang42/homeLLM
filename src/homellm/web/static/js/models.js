/* 右栏的模型管理：已安装的模型、在 HuggingFace 上搜索和推荐、下载进度。 */
import { $, api, esc, gb, json, kf, onEnter, post, toast, why } from './util.js';
import { state } from './state.js';
import { leftBar, loadButton, refresh, stateLine } from './panel.js';
import { setModel } from './picker.js';
import { pane } from './layout.js';
import { showMenu } from './menu.js';

export function renderModelList() {
  const { models } = state;
  $('#mSum').textContent = models.length
    ? `${models.length} 个 · ${models.filter(x => x.loaded).length} 个在内存`
    : '';
  const useButton = '<button class="btn" data-act="use">在聊天里用</button>';
  const row = x => `
    <div class="mi" data-id="${esc(x.id)}">
      <div class="top"><div class="name">${esc(x.id)}</div>
        <button class="ib" data-act="more" title="更多">···</button></div>
      <div class="sub">${stateLine(x)}${x.context ? ' · 上下文 ' + kf(x.context) : ''}</div>${leftBar(x)}
      <div class="ops">${loadButton(x, '加载进内存')}${useButton}</div>
    </div>`;
  $('#mList').innerHTML = models.map(row).join('') || '<div class="empty">还没有模型，在下面搜一个下载</div>';
}

// 模型管理页和状态面板里的模型列表共用这一个点击处理
async function onModelClick(e) {
  const button = e.target.closest('button');
  if (!button) return;
  if (button.dataset.repo) {
    // 搜索结果里的"下载"
    const r = await post('/api/models/pull', { repo: button.dataset.repo });
    if (!r.ok) toast(await why(r));
    return pollPull();
  }
  const id = button.closest('[data-id]')?.dataset.id,
    act = button.dataset.act;
  if (!id) return;
  const url = '/api/models/' + encodeURIComponent(id);
  if (act === 'use') {
    setModel(id);
    return pane(null);
  }
  if (act === 'more') {
    e.stopPropagation();
    const r = button.getBoundingClientRect();
    const remove = async () => {
      toast('正在删除 ' + id + '…');
      const r = await api(url, { method: 'DELETE' });
      toast(r.ok ? id + ' 已移到废纸篓' : await why(r));
      refresh();
    };
    return showMenu(r.right, r.bottom + 4, true, [
      ['复制名字', '', () => navigator.clipboard.writeText(id).catch(() => {})],
      null,
      ['删除模型', '', remove, '确认删除（进废纸篓）']
    ]);
  }
  // load / unload
  button.disabled = true;
  button.textContent = act === 'load' ? '加载中' : '…';
  setTimeout(refresh, 500); // 让卡片尽快显示"正在加载"
  const r = await api(`${url}/${act}`, { method: 'POST' });
  if (!r.ok) toast(await why(r));
  refresh();
}
$('#mBody').onclick = $('#models').onclick = onModelClick;

// HuggingFace 搜索结果 / 推荐的一行
function hubRows(list) {
  const installed = new Set(state.models.map(m => m.id));
  return list
    .map(x => {
      const [author, ...rest] = x.id.split('/');
      const size = x.est_gb ? ' · 约 ' + x.est_gb + ' GB' : '';
      const note = x.note ? ` · <span class="warn">${esc(x.note)}</span>` : '';
      const action = installed.has(x.local_id)
        ? '<span class="hint">已安装</span>'
        : `<button class="btn" data-repo="${esc(x.id)}">下载</button>`;
      return (
        `<div class="mr"><div class="n"><span class="au">${esc(author)}</span><b>${esc(rest.join('/'))}</b>` +
        `<div class="d">${kf(x.downloads)} 次下载${size}${note}</div></div>${action}</div>`
      );
    })
    .join('');
}

let recommended = false; // 推荐只拉一次
export async function loadRecommended() {
  if (recommended) return;
  recommended = true;
  $('#mReco').innerHTML = '<div class="empty">正在拉推荐…</div>';
  const list = await json('/api/models/recommend').catch(() => []);
  $('#mReco').innerHTML = list.length
    ? '<div class="msec">推荐 · 按下载量，估算能装进这台机器的</div>' + hubRows(list)
    : '';
}

async function searchHub() {
  const q = $('#mSearch').value.trim();
  if (!q) return;
  $('#mResults').innerHTML = '<div class="empty">搜索中…</div>';
  const r = await api('/api/models/search?q=' + encodeURIComponent(q));
  if (!r.ok) return ($('#mResults').innerHTML = `<div class="empty err">${esc(await why(r))}</div>`);
  $('#mReco').innerHTML = '';
  $('#mResults').innerHTML = hubRows(await r.json()) || '<div class="empty">没搜到，换个词</div>';
}
$('#mSearchBtn').onclick = searchHub;
onEnter('#mSearch', searchHub);

// 下载进度：下载在后端跑，这里每 1.5 秒问一次
let switchedFor = null; // 已经为哪次下载（按开始时间认）切过模型；每次下载完只切一次
export async function pollPull() {
  const p = await json('/api/models/pull'),
    box = $('#pullProg');
  box.hidden = p.state === 'idle';
  if (p.state === 'running') {
    const pct = p.total ? Math.round((p.done / p.total) * 100) : 0;
    box.innerHTML =
      `下载 ${esc(p.id)} · ${gb(p.done)} / ${gb(p.total)} · ${pct}%` +
      `<div class="bar"><i style="width:${pct}%;background:var(--blue)"></i></div>`;
    setTimeout(pollPull, 1500);
  } else if (p.state === 'error') {
    box.innerHTML = `<span class="err">下载失败：${esc(p.error)}</span>`;
  } else if (p.state === 'done') {
    const after = p.loaded ? ' · 已加载进内存，直接聊就行' : p.note ? ' · ' + p.note : '';
    box.textContent = `${p.skipped ? '已经有了' : '下好了'} ${p.id} · ${gb(p.size)}${after}`;
    if (switchedFor !== p.started) {
      switchedFor = p.started;
      await refresh();
      if (state.models.some(m => m.id === p.id)) setModel(p.id);
    }
  }
}
