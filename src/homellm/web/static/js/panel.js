/* 右栏的状态面板：内存、模型、服务、上下文、最近调用、设置。每 5 秒 refresh() 一次。
 * 模型"在哪、多久后卸载"这几样显示，模型选择器和模型管理也用，一并放在这里。 */
import { $, B, ago, api, esc, gb, hm, json, kf, post, secs, toast, why } from './util.js';
import { state } from './state.js';
import { renderPicker, setModel } from './picker.js';
import { renderModelList } from './models.js';

let clock = 0; // 服务器时间 − 本机时间（秒），算"已经加载了多久"用
let idleAfter = null; // oMLX 闲置多少秒自动卸载模型；null = 不卸

// ---------- 一个模型的状态显示 ----------
// 在内存的模型离自动卸载还剩几秒；不在内存或不会自动卸载时为 null
function secondsLeft(x) {
  if (!idleAfter || !x.loaded) return null;
  const idle = x.last_access ? Date.now() / 1000 + clock - x.last_access : 0;
  return Math.max(0, idleAfter - idle);
}
export function dot(x) {
  return `<span class="dot ${x.loading ? 'busy' : x.loaded ? 'ok' : ''}"></span>`;
}
export function where(x) {
  return dot(x) + (x.loading ? '加载中' : x.loaded ? '在内存' : '在硬盘');
}

// 一行字：现在在哪、接下来会怎样
export function stateLine(x) {
  if (x.loading) {
    const since = x.loading_since ? '，已经 ' + secs(Date.now() / 1000 + clock - x.loading_since) : '';
    return `${dot(x)}正在加载进内存${since}`;
  }
  if (!x.loaded) return `${dot(x)}在硬盘 · ${gb(x.size)} · 加载约 ${secs(x.load_seconds || 15)}`;
  const left = secondsLeft(x);
  const later = left === null ? '不会自动卸载' : left ? secs(left) + '后卸载' : '马上卸载';
  return `${dot(x)}<b>在内存</b> · ${gb(x.size)} · ${later}`;
}
// 在内存的模型下面一条慢慢变短的线：离自动卸载还剩多少
export function leftBar(x) {
  const left = secondsLeft(x);
  return left === null
    ? ''
    : `<div class="bar left"><i style="width:${(left / idleAfter) * 100}%"></i></div>`;
}
// 加载 / 卸载按钮；label 是没加载时按钮上的字
export function loadButton(x, label) {
  const act = x.loaded ? 'unload' : 'load';
  const text = x.loaded ? '卸载' : x.loading ? '加载中' : label;
  return `<button class="btn" data-act="${act}" ${x.loading ? 'disabled' : ''}>${text}</button>`;
}

// ---------- 卡片 ----------
// 一张"占用"卡片（内存、上下文）：大数字 + 分段条 + 每段一行。
// parts = [[名字, 颜色, 数值]…]，最后自动补一行剩余
function usage(id, total, parts, restName, fmt) {
  const used = parts.reduce((sum, p) => sum + p[2], 0);
  const share = v => (v / total) * 100;
  const pct = v => {
    if (v && share(v) < 0.05) return '<0.1%';
    return (v && share(v) < 1 ? share(v).toFixed(1) : Math.round(share(v))) + '%';
  };
  const bar = parts.map(
    p => `<i style="width:${Math.max(share(p[2]), p[2] ? 0.4 : 0)}%;background:${p[1]}"></i>`
  );
  const rows = [...parts, [restName, 'var(--fill2)', total - used]].map(
    p =>
      `<div class="row"><span><span class="sq" style="background:${p[1]}"></span>${p[0]}</span>` +
      `<span class="v">${fmt(p[2])}</span><span class="pct">${pct(p[2])}</span></div>`
  );
  $(id + 'Sum').textContent = fmt(used) + ' / ' + fmt(total);
  $(id + 'Body').innerHTML =
    `<div class="big"><b>已使用 ${pct(used)}</b><span>${fmt(used)} / ${fmt(total)}</span></div>` +
    `<div class="bar">${bar.join('')}</div>${rows.join('')}`;
}

export async function refresh() {
  let s;
  try {
    s = await json('/api/status');
  } catch (e) {
    $('#svc').innerHTML = '<span class="tag bad">后端离线</span>';
    return;
  }
  const o = s.omlx;
  state.models = s.models;
  state.omlxUp = !!o;
  clock = s.now - Date.now() / 1000;
  idleAfter = s.idle_timeout;
  showMemory(s.memory, o ? o.model_memory || 0 : 0);
  showService(o);
  showModels();
  showCalls(s.calls);
}

function showMemory(memory, inModels) {
  const parts = [
    ['模型', 'var(--blue)', inModels],
    ['其他程序和系统', '#b4b4b4', Math.max(0, memory.used - inModels)]
  ];
  usage('#mem', memory.total, parts, '可用', gb);
}

function showService(o) {
  $('#svc').innerHTML = o
    ? `<span class="tag ok">${o.active_requests ? '生成中' : '运行 ' + ago(o.uptime)}</span>`
    : '<span class="tag bad">oMLX 离线</span>';
  $('#ver').textContent = o ? 'oMLX ' + o.version : '—';
  $('#reqs').textContent = o ? o.total_requests : '—';
  $('#avg').textContent = o ? Math.round(o.avg_tps || 0) + ' tok/s' : '—';
}

function showModels() {
  const { models } = state;
  const loaded = models.filter(x => x.loaded);
  const loading = models.find(x => x.loading);
  if (loading) $('#mdlSum').innerHTML = '<span class="tag">加载中</span>';
  else if (loaded.length) $('#mdlSum').innerHTML = `<span class="tag ok">${loaded.length} 个在内存</span>`;
  else $('#mdlSum').textContent = models.length ? '都在硬盘' : '';
  $('#idleNote').textContent = idleAfter ? `${secs(idleAfter)}没人用就自动卸载` : '';
  if (loading) setTimeout(refresh, 1000); // 加载时一秒看一次
  const card = x => `
    <div class="mdl" data-id="${esc(x.id)}">
      <div class="top"><div class="id" title="${esc(x.id)}">${esc(x.id)}</div>${loadButton(x, '加载')}</div>
      <div class="s">${stateLine(x)}</div>${leftBar(x)}
    </div>`;
  $('#models').innerHTML = models.map(card).join('') || '<div class="empty">还没有模型</div>';
  if (B.contains('mm')) renderModelList();
  // 选中的模型没了（被删、还没选过）就换一个：优先在内存的
  if (models.some(x => x.id === state.model)) renderPicker();
  else if (models.length || state.model) setModel((loaded[0] || models[0] || { id: '' }).id);
}

function showCalls(calls) {
  $('#callsSum').textContent = calls.length
    ? Math.round(calls[0].tps) + ' tok/s · ' + hm(calls[0].time)
    : '无';
  const row = c => `
    <div class="call"><span>${hm(c.time)}</span><span class="c" title="${esc(c.model)}">${esc(c.model)}</span>
      <span class="v">${Math.round(c.tps)} tok/s</span></div>`;
  $('#calls').innerHTML = calls.map(row).join('') || '<div class="empty">还没有调用</div>';
}

// 上下文卡片：这个对话占了模型多少上下文。切模型、换对话、发完消息、切联网时重算（300ms 防抖）
let contextTimer;
export function scheduleContext() {
  clearTimeout(contextTimer);
  contextTimer = setTimeout(showContext, 300);
}
async function showContext() {
  if (!state.model) return;
  const q = new URLSearchParams({ model: state.model, web: $('#web').checked });
  if (state.cur) q.set('cid', state.cur);
  const c = await json('/api/context?' + q).catch(() => ({}));
  if (!c.max) {
    $('#ctxSum').textContent = c.error ? '算不出' : '模型加载后显示';
    $('#ctxBody').innerHTML = '';
    return;
  }
  const parts = [
    ['系统提示', '#b4b4b4', c.system],
    ['你的消息', '#8ab8ff', c.user],
    ['模型回复', 'var(--blue)', c.assistant]
  ];
  usage('#ctx', c.max, parts, '剩余', kf);
}

// ---------- 设置 ----------
$('#pwShow').onclick = async e => {
  e.preventDefault();
  const pw = (await json('/api/password')).password;
  $('#pwRow').innerHTML = `<span style="user-select:all;-webkit-user-select:all">${esc(pw)}</span>`;
};

$('#omlxRestart').onclick = async () => {
  const button = $('#omlxRestart'),
    msg = $('#omlxRestartMsg');
  button.disabled = true;
  msg.textContent = '重启中，模型要重新加载…';
  const r = await api('/api/omlx/restart', { method: 'POST' });
  msg.textContent = r.ok ? '已重启' : '失败：' + (await why(r));
  button.disabled = false;
  refresh();
  setTimeout(() => (msg.textContent = ''), 4000);
};

// 局域网开关（只管这个网页；oMLX 的 API 端口不受它控制）。
// 自己正从局域网访问时，关掉等于把自己关在门外，所以要点两次
export async function loadSettings() {
  $('#lanSw').classList.toggle('on', (await json('/api/config')).lan);
}
$('#lanSw').onclick = async () => {
  const sw = $('#lanSw'),
    on = !sw.classList.contains('on');
  const fromLan = !/^(localhost|127\.|100\.|\[)/.test(location.hostname);
  if (!on && fromLan && !sw.dataset.sure) {
    sw.dataset.sure = 1;
    return toast('你现在就是从局域网打开的，关掉后这一页会立刻打不开。确定就再点一次。');
  }
  delete sw.dataset.sure;
  await post('/api/config', { lan: on });
  loadSettings();
};
